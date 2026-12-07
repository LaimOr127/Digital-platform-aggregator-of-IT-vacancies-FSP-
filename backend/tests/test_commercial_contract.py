"""Тестовый checkout и подписка наблюдаются пользователем через отдельные операции."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update

from app.api.v1 import commercial, recruiter_contacts
from app.core.errors import ERROR_RESPONSES, ConflictError, ForbiddenError
from app.core.ratelimit import RateLimiter
from app.db.session import set_rls_context
from app.models import CompanyMember, EmployerCompany
from app.models.commercial import BillingEventKind, BillingScope
from app.models.enums import CompanyStatus, MemberRole
from app.services import commercial as billing
from app.services.commercial import (
    TrustedBillingEvent,
    TrustedBillingService,
    TrustedBillingSnapshot,
)
from app.services.recruiter_contacts import RecruiterContactsService
from tests.helpers import bearer, company_id, register_candidate, register_employer
from tests.test_recruiter_contacts_contract import (
    MANAGE,
    QUOTA,
    configure_contact,
    exhaust_contact_rate,
    publish,
)

BASE = "/api/v1/account/commercial"


@pytest.fixture(autouse=True)
def mount_commercial_routes(app):
    if BASE + "/catalog" not in app.openapi()["paths"]:
        app.include_router(commercial.router, prefix="/api/v1", responses=ERROR_RESPONSES)
        app.openapi_schema = None


def test_commercial_openapi_has_no_public_grant_or_reconcile(app):
    spec = app.openapi()
    commercial_ops = {
        (method, path.removeprefix(BASE)): operation
        for path, item in spec["paths"].items()
        if path.startswith(BASE)
        for method, operation in item.items()
    }
    assert {key: op["operationId"] for key, op in commercial_ops.items()} == {
        ("get", "/catalog"): "getCommercialCatalog",
        ("get", "/subscription"): "getCommercialSubscription",
        ("get", "/rights"): "getCommercialRights",
        ("post", "/checkout"): "createTestCheckout",
        ("get", "/checkout/{checkout_id}"): "getTestCheckout",
        ("post", "/subscription/cancel"): "cancelTestSubscription",
    }
    assert all(op["security"] == [{"HTTPBearer": []}] for op in commercial_ops.values())
    headers = commercial_ops["post", "/checkout"]["parameters"]
    assert any(
        p["name"] == "Idempotency-Key" and p["in"] == "header" and p["required"] for p in headers
    )
    checkout = spec["components"]["schemas"]["CheckoutIn"]
    assert set(checkout["properties"]) == {"price_id"}
    assert checkout["additionalProperties"] is False
    schemas = spec["components"]["schemas"]
    assert {"checkout_allowed", "cancel_allowed", "test_billing_enabled", "rights"} <= set(
        schemas["SubscriptionOut"]["required"]
    )
    assert set(schemas["CommercialRightsOut"]["required"]) == {
        "scope",
        "scope_id",
        "plan",
        "version",
        "rights",
    }
    assert set(schemas["CheckoutStatus"]["enum"]) == {"pending", "confirmed"}
    assert set(schemas["SubscriptionStatus"]["enum"]) == {"free", "active", "expired"}
    assert "503" in commercial_ops["post", "/checkout"]["responses"]
    assert "503" in commercial_ops["post", "/subscription/cancel"]["responses"]


async def test_pending_checkout_never_grants_rights(client, monkeypatch):
    monkeypatch.setenv("ITMATCH_B_TEST_BILLING", "1")
    candidate = bearer(await register_candidate(client))
    stranger = bearer(await register_candidate(client))
    before = (await client.get(BASE + "/subscription", headers=candidate)).json()
    rights = (await client.get(BASE + "/rights", headers=candidate)).json()
    assert before["status"] == "free" and before["rights"] == rights["rights"]
    assert before["checkout_allowed"] and before["test_billing_enabled"]
    assert not before["cancel_allowed"]

    catalog = (await client.get(BASE + "/catalog", headers=candidate)).json()
    assert catalog["purchase_mode"] == "test"
    assert catalog["candidate_contact_policy"] == {
        "owner_permission_required": True,
        "list_per_minute": 60,
        "reveal_per_minute": 30,
    }
    price = next(plan for plan in catalog["plans"] if plan["amount_minor"] > 0)
    assert price["amount_minor"] == 100 and price["currency"] == "RUB"
    payload = {"price_id": price["price_id"]}
    key = {**candidate, "Idempotency-Key": str(uuid4())}
    first = await client.post(BASE + "/checkout", json=payload, headers=key)
    assert first.status_code == 200, first.text
    attempt = first.json()
    assert attempt["status"] == "pending"
    retry = await client.post(BASE + "/checkout", json=payload, headers=key)
    assert retry.status_code == 200 and retry.json() == attempt
    read = BASE + f"/checkout/{attempt['id']}"
    assert (await client.get(read, headers=candidate)).json() == attempt
    for headers, status in (({}, 401), (stranger, 404)):
        assert (await client.get(read, headers=headers)).status_code == status
    conflict = await client.post(
        BASE + "/checkout", json={"price_id": "other-version"}, headers=key
    )
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "conflict"
    assert (await client.get(BASE + "/rights", headers=candidate)).json() == rights
    assert (await client.get(BASE + "/subscription", headers=candidate)).json() == before
    extra = await client.post(BASE + "/checkout", json={**payload, "confirmed": True}, headers=key)
    assert extra.status_code == 422
    invalid = await client.post(
        BASE + "/checkout", json=payload, headers={**candidate, "Idempotency-Key": "bad key"}
    )
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "bad_request"
    monkeypatch.setenv("ITMATCH_B_PRICE_VERSION", "2")
    replay = await client.post(BASE + "/checkout", json=payload, headers=key)
    assert replay.json() == attempt
    stale = await client.post(
        BASE + "/checkout", json=payload, headers={**candidate, "Idempotency-Key": str(uuid4())}
    )
    assert stale.status_code == 409


async def test_company_scope_isolation_and_disabled_mode(client, db, settings, monkeypatch):
    monkeypatch.setenv("ITMATCH_B_TEST_BILLING", "1")
    company = bearer(await register_employer(client))
    other_company = bearer(await register_employer(client))
    catalog = (await client.get(BASE + "/catalog", headers=company)).json()
    price = next(plan for plan in catalog["plans"] if plan["amount_minor"] > 0)
    checkout_headers = {**company, "Idempotency-Key": str(uuid4())}
    attempt = await client.post(
        BASE + "/checkout",
        json={"price_id": price["price_id"]},
        headers=checkout_headers,
    )
    assert attempt.status_code == 200, attempt.text
    assert (
        attempt.json()["scope_id"]
        == (await client.get(BASE + "/subscription", headers=company)).json()["scope_id"]
    )
    read = BASE + f"/checkout/{attempt.json()['id']}"
    assert (await client.get(read, headers=other_company)).status_code == 404
    monkeypatch.delenv("ITMATCH_B_TEST_BILLING", raising=False)
    disabled = await client.post(
        BASE + "/checkout",
        json={"price_id": price["price_id"]},
        headers={**company, "Idempotency-Key": str(uuid4())},
    )
    assert disabled.status_code == 503 and disabled.json()["error"]["code"] == "service_unavailable"
    subscription = (await client.get(BASE + "/subscription", headers=company)).json()
    assert not subscription["test_billing_enabled"] and not subscription["checkout_allowed"]
    monkeypatch.setenv("ITMATCH_B_TEST_BILLING", "1")
    with monkeypatch.context() as production:
        production.setattr(settings, "app_env", "prod")
        for headers in (checkout_headers, {**company, "Idempotency-Key": str(uuid4())}):
            disabled = await client.post(
                BASE + "/checkout", json={"price_id": price["price_id"]}, headers=headers
            )
            assert disabled.status_code == 503
            assert disabled.json()["error"]["code"] == "service_unavailable"
    assert (await client.get(read, headers=company)).json() == attempt.json()
    async with db.sessionmaker() as session:
        await session.execute(
            update(CompanyMember)
            .where(CompanyMember.company_id == UUID(subscription["scope_id"]))
            .values(role=MemberRole.RECRUITER)
        )
        await session.commit()
    readonly = (await client.get(BASE + "/subscription", headers=company)).json()
    assert readonly["test_billing_enabled"] and not readonly["checkout_allowed"]
    denied = await client.post(
        BASE + "/checkout",
        json={"price_id": price["price_id"]},
        headers={**company, "Idempotency-Key": str(uuid4())},
    )
    assert denied.status_code == 403
    assert (await client.post(BASE + "/subscription/cancel", headers=company)).status_code == 403


async def test_trusted_confirmation_cancel_expiry_and_reconcile(app, client, db, monkeypatch):
    monkeypatch.setenv("ITMATCH_B_TEST_BILLING", "1")
    if QUOTA not in app.openapi()["paths"]:
        app.include_router(recruiter_contacts.router, prefix="/api/v1", responses=ERROR_RESPONSES)
        app.openapi_schema = None
    candidate = bearer(await register_candidate(client))
    employer = await register_employer(client)
    recipient = await configure_contact(client, employer, "test-billing@example.org")
    reveal = f"{await publish(client, employer)}/{recipient}/reveal"
    plans = (await client.get(BASE + "/catalog", headers=candidate)).json()["plans"]
    plus = next(plan for plan in plans if plan["plan"] == "plus")
    checkout_headers = {**candidate, "Idempotency-Key": str(uuid4())}
    checkout = (
        await client.post(
            BASE + "/checkout",
            json={"price_id": plus["price_id"]},
            headers=checkout_headers,
        )
    ).json()
    start = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    end = start + timedelta(hours=2)
    instant = start

    class BillingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    async def contact_now(_self):
        return instant

    monkeypatch.setattr(billing, "datetime", BillingClock)
    monkeypatch.setattr(RecruiterContactsService, "_now", contact_now)
    event = TrustedBillingEvent(
        event_id="msg-2",
        transition_id="charge-2",
        checkout_id=UUID(checkout["id"]),
        sequence=2,
        kind=BillingEventKind.ACTIVATED,
        period_end=end,
    )
    scope_id = UUID(checkout["scope_id"])
    scope = BillingScope.CANDIDATE_ACCOUNT
    async with db.sessionmaker() as session:
        await set_rls_context(session, scope_id, "candidate")
        with pytest.raises(ForbiddenError):
            await TrustedBillingService(session).apply_event(event)
    async with db.sessionmaker() as session:
        trusted = TrustedBillingService(session)
        assert (await trusted.apply_event(event)).status == "applied"
        assert (await trusted.apply_event(event)).status == "duplicate"
        assert (
            await trusted.apply_event(replace(event, event_id="redelivery"))
        ).status == "duplicate"
        stale = replace(
            event,
            transition_id="earlier",
            event_id="msg-1",
            sequence=1,
            kind=BillingEventKind.DOWNGRADED,
            period_end=None,
        )
        assert (await trusted.apply_event(stale)).status == "stale"
        with pytest.raises(ConflictError):
            await trusted.apply_event(replace(event, period_end=end + timedelta(days=1)))
        with pytest.raises(ConflictError):
            await trusted.apply_event(replace(event, transition_id="incompatible", sequence=4))
    active = (await client.get(BASE + "/subscription", headers=candidate)).json()
    assert active["status"] == "active" and active["cancel_allowed"]
    assert not active["checkout_allowed"]
    replay = await client.post(
        BASE + "/checkout", json={"price_id": plus["price_id"]}, headers=checkout_headers
    )
    assert replay.status_code == 200 and replay.json()["id"] == checkout["id"]
    assert replay.json()["price_id"] == plus["price_id"] and replay.json()["status"] == "confirmed"
    assert (await client.get(BASE + "/rights", headers=candidate)).json()["rights"] == plus[
        "rights"
    ]
    assert (await client.get(BASE + "/checkout/" + checkout["id"], headers=candidate)).json()[
        "status"
    ] == "confirmed"
    opened = await client.post(reveal, json={"channel": "email"}, headers=candidate)
    assert opened.status_code == 200
    quota = opened.json()["quota"]
    assert quota["unlimited"] and quota["remaining"] is None and quota["limit"] is None
    with monkeypatch.context() as limited:
        limiter = RateLimiter(clock=lambda: 0.0)
        limited.setattr(app.state, "rate_limiter", limiter)
        await exhaust_contact_rate(limiter, "reveal", scope_id, 30)
        denied = await client.post(reveal, json={"channel": "email"}, headers=candidate)
        assert denied.status_code == 429 and denied.json()["error"]["code"] == "rate_limited"
        assert (
            "quota" not in denied.json()["error"] and "test-billing@example.org" not in denied.text
        )
    restricted = await client.put(
        MANAGE + "/consent",
        headers=bearer(employer),
        json={"accepting": True, "visibility": "application"},
    )
    assert restricted.status_code == 200
    denied = await client.post(reveal, json={"channel": "email"}, headers=candidate)
    assert denied.status_code == 404 and "test-billing@example.org" not in denied.text
    allowed = await client.put(
        MANAGE + "/consent",
        headers=bearer(employer),
        json={"accepting": True, "visibility": "vacancy"},
    )
    assert allowed.status_code == 200
    company = UUID(await company_id(client, employer))
    async with db.sessionmaker() as session:
        await session.execute(
            update(EmployerCompany)
            .where(EmployerCompany.id == company)
            .values(status=CompanyStatus.BLOCKED)
        )
        await session.commit()
    blocked = await client.post(reveal, json={"channel": "email"}, headers=candidate)
    assert blocked.status_code == 404 and "test-billing@example.org" not in blocked.text
    cancel = (await client.post(BASE + "/subscription/cancel", headers=candidate)).json()
    assert cancel["cancel_at_period_end"] and not cancel["cancel_allowed"]
    assert cancel["rights"] == active["rights"] and cancel["period_end"] == active["period_end"]

    instant = end
    out = (await client.get(BASE + "/subscription", headers=candidate)).json()
    assert out["status"] == "expired" and out["plan"] == "free"
    assert (await client.get(QUOTA, headers=candidate)).json()["remaining"] == 9

    snapshot = TrustedBillingSnapshot(
        "missing-downgrade", event.checkout_id, 3, BillingEventKind.DOWNGRADED
    )
    async with db.sessionmaker() as session:
        service = TrustedBillingService(session)
        await service.reconcile(scope, scope_id, snapshot=snapshot)
        await service.reconcile(scope, scope_id, snapshot=snapshot)
    restored = (await client.get(BASE + "/rights", headers=candidate)).json()
    assert restored["plan"] == "free"
    assert (await client.get(BASE + "/subscription", headers=candidate)).json()["status"] == "free"
    quota = (await client.get(QUOTA, headers=candidate)).json()
    assert not quota["unlimited"] and quota["remaining"] == 9
