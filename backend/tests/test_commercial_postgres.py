import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ServiceUnavailableError
from app.db.session import Database, set_rls_context
from app.models.recruiter_contacts import ContactChannelKind
from app.services.access import Principal
from app.services.commercial import (
    UNLIMITED_RECRUITER_CONTACTS,
    BillingEventKind,
    BillingEventStatus,
    BillingScope,
    CheckoutStatus,
    CommercialConfig,
    CommercialService,
    PlanCode,
    SubscriptionStatus,
    TrustedBillingEvent,
    TrustedBillingService,
    TrustedBillingSnapshot,
)
from app.services.recruiter_contacts import ContactQuotaExceededError
from tests.test_recruiter_contacts_postgres import _candidate, _contacts, _publish

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_POSTGRES_URL"), reason="requires PostgreSQL"
)


@pytest.fixture(autouse=True)
def test_billing(monkeypatch):
    monkeypatch.setenv("ITMATCH_B_TEST_BILLING", "1")


@asynccontextmanager
async def _commercial(
    db: Database, actor: Principal, *, config=None
) -> AsyncIterator[CommercialService]:
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor.user_id, actor.role)
        yield CommercialService(session, actor, config=config)


async def _checkout(db: Database, actor: Principal, *, key: str = "fixture-checkout"):
    async with _commercial(db, actor) as service:
        _, plus = await service.get_catalog()
        return await service.create_checkout(price_id=plus.price_id, idempotency_key=key)


async def test_versioned_idempotent_checkout_never_grants_rights(db: Database):
    candidate = await _candidate(db)
    other = await _candidate(db)
    async with _commercial(db, candidate) as service:
        free, plus = await service.get_catalog()
        assert (free.plan, free.price_id, plus.amount_minor, plus.currency) == (
            PlanCode.FREE,
            None,
            100,
            "RUB",
        )
        assert (await service.get_subscription()).checkout_allowed
        with pytest.raises(ConflictError, match="price changed"):
            await service.create_checkout(price_id="unquoted", idempotency_key="bad-price")
        assert await service.session.scalar(text("SELECT count(*) FROM commercial_checkouts")) == 0

    repeated = await asyncio.gather(*(_checkout(db, candidate) for _ in range(6)))
    attempt = repeated[0]
    assert all(checkout == attempt for checkout in repeated)
    assert attempt.status == CheckoutStatus.PENDING and attempt.version == 1
    async with _commercial(
        db, candidate, config=CommercialConfig(version=2, candidate_plus_amount_minor=230)
    ) as service:
        _, updated = await service.get_catalog()
        same = await service.create_checkout(
            price_id=attempt.price_id, idempotency_key="fixture-checkout"
        )
        assert same == attempt
        with pytest.raises(ConflictError, match="idempotency key"):
            await service.create_checkout(
                price_id=updated.price_id, idempotency_key="fixture-checkout"
            )
        new = await service.create_checkout(price_id=updated.price_id, idempotency_key="new-price")
        assert (new.version, new.amount_minor) == (2, 230)
        assert (await service.get_subscription()).plan == PlanCode.FREE
    async with _commercial(db, other) as service:
        with pytest.raises(NotFoundError):
            await service.get_checkout(attempt.id)


async def test_commercial_scope_is_company_for_members_and_user_for_candidate(db: Database):
    candidate = await _candidate(db)
    company = await _publish(db)
    member = await _publish(db, company_id=company.owner.company_id)
    other = await _publish(db)
    checkout = await _checkout(db, company.owner)
    assert (
        checkout.scope == BillingScope.COMPANY_ORG and checkout.scope_id == company.owner.company_id
    )
    async with db.sessionmaker() as session:
        await TrustedBillingService(session).apply_event(
            TrustedBillingEvent(
                "org-message",
                "org-transition",
                checkout.id,
                1,
                BillingEventKind.ACTIVATED,
                datetime.now(UTC) + timedelta(days=30),
            )
        )
    async with _commercial(db, member.owner) as service:
        subscription = await service.get_subscription()
        assert subscription.plan == PlanCode.PLUS and "company_reporting" in subscription.rights
        assert UNLIMITED_RECRUITER_CONTACTS not in subscription.rights
        assert not subscription.checkout_allowed and not subscription.cancel_allowed
        with pytest.raises(ForbiddenError):
            await service.cancel_subscription()
        with pytest.raises(NotFoundError):
            await service.get_checkout(checkout.id)
    async with _commercial(db, other.owner) as service:
        assert (await service.get_subscription()).plan == PlanCode.FREE
        assert (
            await service.session.scalar(text("SELECT count(*) FROM commercial_subscriptions")) == 0
        )
    forged = replace(other.owner, company_id=company.owner.company_id)
    async with _commercial(db, forged) as service:
        with pytest.raises(ForbiddenError):
            await service.get_subscription()
    async with _commercial(db, candidate) as service:
        assert (await service.get_subscription()).plan == PlanCode.FREE


async def test_event_identity_delivery_order_cancellation_and_runtime_rls(
    db: Database, monkeypatch, settings
):
    candidate = await _candidate(db)
    checkout = await _checkout(db, candidate)
    end = datetime.now(UTC) + timedelta(days=30)
    later = TrustedBillingEvent(
        "delivery-4", "transition-4", checkout.id, 4, BillingEventKind.RENEWED, end
    )
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, "system")
        trusted = TrustedBillingService(session)
        assert (await trusted.apply_event(later)).status == BillingEventStatus.APPLIED
        assert await session.scalar(text("SELECT current_setting('app.role', true)")) == "system"
        assert await session.scalar(text("SELECT count(*) FROM commercial_transitions")) == 0
        assert (await trusted.apply_event(later)).status == BillingEventStatus.DUPLICATE
        assert (
            await trusted.apply_event(replace(later, event_id="independent-delivery"))
        ).status == BillingEventStatus.DUPLICATE
        early = replace(
            later,
            event_id="delivery-1",
            transition_id="transition-1",
            sequence=1,
            kind=BillingEventKind.ACTIVATED,
            period_end=end - timedelta(days=1),
        )
        assert (await trusted.apply_event(early)).status == BillingEventStatus.STALE
        with pytest.raises(ConflictError, match="message identity"):
            await trusted.apply_event(replace(later, transition_id="colliding-message", sequence=5))
        with pytest.raises(ConflictError, match="transition identity"):
            await trusted.apply_event(replace(later, transition_id="colliding-sequence"))
        assert await session.scalar(text("SELECT current_setting('app.role', true)")) == "system"
        assert await session.scalar(text("SELECT count(*) FROM commercial_deliveries")) == 0
        assert (await trusted.reconcile(checkout.scope, checkout.scope_id)).period_end == end

    async with _commercial(db, candidate) as service:
        assert (await service.get_checkout(checkout.id)).status == CheckoutStatus.CONFIRMED
        active = await service.get_subscription()
        assert active.cancel_allowed and not active.checkout_allowed
        retry = await service.create_checkout(
            price_id=checkout.price_id, idempotency_key="fixture-checkout"
        )
        assert retry.id == checkout.id and retry.status == CheckoutStatus.CONFIRMED
        with pytest.raises(ConflictError, match="active subscription"):
            await service.create_checkout(price_id=checkout.price_id, idempotency_key="another")
        cancelled = await service.cancel_subscription()
        assert cancelled.plan == PlanCode.PLUS and cancelled.cancel_at_period_end
        assert cancelled.period_end == end and not cancelled.cancel_allowed
        assert await service.cancel_subscription() == cancelled
        with pytest.raises(ForbiddenError, match="server session"):
            await TrustedBillingService(service.session).apply_event(later)
        assert (
            await service.session.scalar(text("SELECT current_setting('app.role', true)"))
            == "candidate"
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            await service.session.execute(
                text(
                    "INSERT INTO commercial_deliveries (id, transition_id) "
                    "VALUES ('forged', 'transition-4')"
                )
            )

    async with _commercial(db, candidate) as service:
        monkeypatch.setattr(settings, "app_env", "prod")
        assert not (await service.get_subscription()).test_billing_enabled
        with pytest.raises(ServiceUnavailableError):
            await service.cancel_subscription()
    async with db.sessionmaker() as session:
        with pytest.raises(ServiceUnavailableError):
            await TrustedBillingService(session).apply_event(later)


async def test_reconcile_repairs_projection_and_applies_missing_downgrade_with_quota(db: Database):
    candidate = await _candidate(db)
    other = await _candidate(db)
    checkout = await _checkout(db, candidate)
    contacts = [await _publish(db) for _ in range(12)]
    end = datetime.now(UTC) + timedelta(days=30)
    async with db.sessionmaker() as session:
        await TrustedBillingService(session).apply_event(
            TrustedBillingEvent(
                "paid",
                "paid-transition",
                checkout.id,
                2,
                BillingEventKind.ACTIVATED,
                end,
            )
        )
    async with _contacts(db, candidate) as service:
        for contact in contacts[:11]:
            opened = await service.open_contact(
                contact.recipient_id, ContactChannelKind.EMAIL, vacancy_id=contact.vacancy_id
            )
            assert opened.first_opening and opened.quota.remaining is None

    owner = create_async_engine(os.environ["TEST_POSTGRES_URL"])
    try:
        async with owner.begin() as connection:
            await connection.execute(text("DELETE FROM commercial_subscriptions"))
    finally:
        await owner.dispose()
    async with _commercial(db, candidate) as service:
        assert (await service.get_subscription()).plan == PlanCode.FREE
    snapshot = TrustedBillingSnapshot(
        "missed-downgrade", checkout.id, 7, BillingEventKind.DOWNGRADED
    )
    async with db.sessionmaker() as session:
        trusted = TrustedBillingService(session)
        assert (await trusted.reconcile(checkout.scope, checkout.scope_id)).plan == PlanCode.PLUS
        with pytest.raises(NotFoundError, match="requested scope"):
            await trusted.reconcile(
                BillingScope.CANDIDATE_ACCOUNT, other.user_id, snapshot=snapshot
            )
        assert (
            await trusted.reconcile(checkout.scope, checkout.scope_id, snapshot=snapshot)
        ).plan == PlanCode.FREE
        late = TrustedBillingEvent(
            "late-paid", "late-paid-transition", checkout.id, 4, BillingEventKind.RENEWED, end
        )
        assert (await trusted.apply_event(late)).status == BillingEventStatus.STALE
        assert (await trusted.reconcile(checkout.scope, checkout.scope_id)).plan == PlanCode.FREE

    async with _contacts(db, candidate) as service:
        quota = await service.get_quota()
        assert quota.limit == 10 and quota.remaining == 0
        with pytest.raises(ContactQuotaExceededError):
            await service.open_contact(
                contacts[-1].recipient_id,
                ContactChannelKind.EMAIL,
                vacancy_id=contacts[-1].vacancy_id,
            )
        opened = await service.open_contact(
            contacts[0].recipient_id, ContactChannelKind.EMAIL, vacancy_id=contacts[0].vacancy_id
        )
        assert not opened.first_opening and opened.quota.remaining == 0


async def test_expired_paid_rights_and_explicit_local_enablement(db: Database, monkeypatch):
    candidate = await _candidate(db)
    checkout = await _checkout(db, candidate)
    async with db.sessionmaker() as session:
        await TrustedBillingService(session).apply_event(
            TrustedBillingEvent(
                "expired",
                "expired-transition",
                checkout.id,
                1,
                BillingEventKind.ACTIVATED,
                datetime.now(UTC) - timedelta(days=1),
            )
        )
    async with _commercial(db, candidate) as service:
        expired = await service.get_subscription()
        assert expired.status == SubscriptionStatus.EXPIRED and expired.plan == PlanCode.FREE
        assert expired.checkout_allowed and not expired.cancel_allowed
        monkeypatch.delenv("ITMATCH_B_TEST_BILLING")
        assert not (await service.get_subscription()).checkout_allowed
        with pytest.raises(ServiceUnavailableError):
            await service.create_checkout(
                price_id=checkout.price_id, idempotency_key="new-disabled"
            )
