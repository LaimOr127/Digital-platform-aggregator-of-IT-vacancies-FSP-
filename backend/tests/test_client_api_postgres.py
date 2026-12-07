"""Client API domain and writer scenarios under the restricted PostgreSQL app role."""

import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.session import set_rls_context
from app.models import Application, AuditLog, CandidateProfile, CompanyMember, User, Vacancy
from app.models.client_api import ClientApiScope
from app.models.enums import ApplicationDirection, MemberRole, UserRole
from app.services import client_api
from app.services.access import Principal
from app.services.client_api import (
    ClientApiEntitlementEvent,
    ClientApiForbidden,
    ClientApiNotFound,
    ClientApiPolicy,
    ClientApiQuotaExceeded,
    ClientApiService,
    ClientApiUnavailable,
    InvalidApiKey,
    TrustedClientApiBilling,
    _context,
)
from app.services.commercial import BillingEventKind, TrustedBillingEvent, TrustedBillingService
from app.services.recruiter_contacts import _lock_candidate
from tests.dbsetup import APP_ROLE
from tests.flows import approved_employer, verified_candidate
from tests.helpers import bearer, create_vacancy
from tests.test_applications import BOARD, invite, mine, theirs
from tests.test_commercial_postgres import _checkout
from tests.test_recruiter_contacts_postgres import _candidate, _publish, _wait_blocked_by


async def test_paid_http_uses_configured_service(client, app, db, monkeypatch):
    monkeypatch.setattr(app.state.settings, "client_api_daily_limit", 1)
    candidate = await verified_candidate(client)
    token = candidate["token"]
    actor = Principal(app.state.tokens.decode_access(token).user_id, UserRole.CANDIDATE)
    keys = "/api/v1/account/client-api/keys"
    request = {"headers": bearer(token), "json": {"scopes": ["candidate.profile"]}}
    assert (await client.post(keys, **request)).status_code == 403

    await _grant(db, await _plus(db, actor))
    issued = await client.post(keys, **request)
    assert issued.status_code == 201
    assert issued.headers["Cache-Control"] == "no-store"
    headers = {"X-API-Key": issued.json()["secret"]}
    profile = "/api/v1/client-api/candidate/profile"
    assert (await client.get(profile, headers=headers)).status_code == 200
    quota = await client.get(profile, headers=headers)
    assert quota.status_code == 429
    assert quota.json()["error"]["resets_at"]

URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="requires disposable local PostgreSQL")
PROFILE = ClientApiScope.CANDIDATE_PROFILE
CANDIDATE_APPLICATIONS = ClientApiScope.CANDIDATE_APPLICATIONS
VACANCIES = ClientApiScope.COMPANY_VACANCIES
COMPANY_APPLICATIONS = ClientApiScope.COMPANY_APPLICATIONS
OWNER = frozenset({MemberRole.OWNER})
POLICY = ClientApiPolicy(20, timedelta(days=30), OWNER, OWNER)


@pytest.fixture(autouse=True)
def enable_test_billing(monkeypatch):
    monkeypatch.setenv("ITMATCH_B_TEST_BILLING", "1")


@asynccontextmanager
async def service(db, principal=None, *, policy=POLICY):
    async with db.sessionmaker() as session:
        if principal is not None:
            await set_rls_context(session, principal.user_id, principal.role)
        yield ClientApiService(session, policy=policy)


async def _owner_sql(statement, **params):
    engine = create_async_engine(URL, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(statement), params)
            return result.all() if result.returns_rows else []
    finally:
        await engine.dispose()


async def _bill(db, checkout, sequence, kind, end):
    async with db.sessionmaker() as session:
        return await TrustedBillingService(session).apply_event(
            TrustedBillingEvent(
                str(uuid.uuid4()), str(uuid.uuid4()), checkout.id, sequence, kind, end
            )
        )


async def _plus(db, actor):
    checkout = await _checkout(db, actor)
    await _bill(db, checkout, 1, BillingEventKind.ACTIVATED, datetime.now(UTC) + timedelta(days=35))
    return checkout


async def _grant(db, checkout, *, version=1, days=30):
    event = ClientApiEntitlementEvent(
        checkout.scope,
        checkout.scope_id,
        version,
        datetime.now(UTC) + timedelta(days=days) if days is not None else None,
    )
    async with db.sessionmaker() as session:
        assert await TrustedClientApiBilling(session).apply_event(event)
    return event


async def _issue(db, actor, *scopes, policy=POLICY):
    async with service(db, actor, policy=policy) as api:
        return await api.issue(actor, owner_id=actor.company_id or actor.user_id, scopes=scopes)


async def _read(db, issued, scope, *, policy=POLICY, **kwargs):
    async with service(db, policy=policy) as api:
        return await api.read(issued.secret, scope=scope, **kwargs)


async def _usage():
    return await _owner_sql("SELECT used FROM client_api_daily_usage ORDER BY used")


async def test_paid_right_secret_lifetime_and_owner_management(db, monkeypatch, settings):
    actor, another = await _candidate(db), await _candidate(db)
    with pytest.raises(ClientApiForbidden):
        await _issue(db, actor, PROFILE)
    checkout = await _plus(db, actor)
    other_checkout = await _plus(db, another)
    with pytest.raises(ClientApiForbidden):
        await _issue(db, actor, PROFILE)

    event = ClientApiEntitlementEvent(
        checkout.scope, checkout.scope_id, 1, datetime.now(UTC) + timedelta(days=1)
    )
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor.user_id, actor.role)
        with pytest.raises(ClientApiForbidden):
            await TrustedClientApiBilling(session).apply_event(event)
    monkeypatch.setattr(settings, "app_env", "prod")
    async with db.sessionmaker() as session:
        with pytest.raises(ClientApiUnavailable):
            await TrustedClientApiBilling(session).apply_event(event)
    monkeypatch.setattr(settings, "app_env", "test")
    event = await _grant(db, checkout, version=2)
    async with db.sessionmaker() as session:
        trusted = TrustedClientApiBilling(session)
        assert not await trusted.apply_event(event)
        assert not await trusted.apply_event(replace(event, version=1, valid_until=None))
        with pytest.raises(ClientApiForbidden):
            await trusted.apply_event(replace(event, valid_until=None))
    await _grant(db, other_checkout)
    rival_key = await _issue(db, another, PROFILE)
    issued = await _issue(db, actor, PROFILE)
    assert issued.secret not in repr(issued)
    (persisted,) = await _owner_sql(
        "SELECT secret_hash FROM client_api_keys WHERE id = :id", id=issued.key.id
    )
    assert persisted.secret_hash == sha256(issued.secret.encode("ascii")).hexdigest()
    with pytest.raises(ClientApiForbidden):
        await _issue(db, actor, VACANCIES)
    async with service(db, actor) as api:
        assert await api.list_keys(actor, owner_id=actor.user_id) == (issued.key,)
        with pytest.raises(ClientApiForbidden):
            await api.list_keys(actor, owner_id=another.user_id)
        for key_id in (rival_key.key.id, uuid.uuid4()):
            with pytest.raises(ClientApiNotFound, match="client API key is unavailable"):
                await api.revoke(actor, owner_id=actor.user_id, key_id=key_id)
        for invalid in ("unknown", issued.secret[:-1], rival_key.key.id.hex + issued.secret[32:]):
            with pytest.raises(InvalidApiKey, match="invalid client API key"):
                await api.read(invalid, scope=PROFILE)
    with pytest.raises(ClientApiForbidden):
        await _read(db, issued, CANDIDATE_APPLICATIONS)
    with pytest.raises(ClientApiForbidden):
        await _read(db, issued, 16)
    assert await _usage() == []

    request_id = uuid.uuid4()
    result = await _read(db, issued, PROFILE, request_id=request_id)
    assert result.total == 1 and result.remaining == POLICY.daily_limit - 1
    assert set(result.items[0]) == {"id", "version", "search_status"}
    other_profile = (
        await _owner_sql(
            "SELECT id FROM candidate_profiles WHERE user_id = :id", id=another.user_id
        )
    )[0].id
    with pytest.raises(ClientApiNotFound):
        await _read(db, issued, PROFILE, resource_id=other_profile)
    async with db.sessionmaker() as session:
        (audit,) = await session.scalars(
            select(AuditLog).where(AuditLog.action == "client_api.read")
        )
        assert audit.target_id == issued.key.id and audit.actor_id == actor.user_id
        assert audit.meta == {"scope": PROFILE.name, "request_id": str(request_id)}
    assert await _usage() == [(1,)]


async def test_d_and_b_downgrade_deny_reads_but_allow_idempotent_revocation(db):
    actor = await _candidate(db)
    checkout = await _plus(db, actor)
    await _grant(db, checkout)
    issued = await _issue(db, actor, PROFILE)
    await _grant(db, checkout, version=2, days=None)
    with pytest.raises(ClientApiForbidden):
        await _read(db, issued, PROFILE)
    await _grant(db, checkout, version=3)
    with pytest.raises(ClientApiForbidden):
        await _read(db, issued, PROFILE)
    current = await _issue(db, actor, PROFILE)

    await _bill(db, checkout, 2, BillingEventKind.DOWNGRADED, None)
    with pytest.raises(ClientApiForbidden):
        await _read(db, current, PROFILE)
    await _bill(db, checkout, 3, BillingEventKind.RENEWED, datetime.now(UTC) + timedelta(days=35))
    with pytest.raises(ClientApiForbidden):
        await _read(db, current, PROFILE)
    async with service(db, actor) as api:
        assert {key.id for key in await api.list_keys(actor, owner_id=actor.user_id)} == {
            current.key.id,
            issued.key.id,
        }
        await api.revoke(actor, owner_id=actor.user_id, key_id=current.key.id)
        (revoked,) = [
            key
            for key in await api.list_keys(actor, owner_id=actor.user_id)
            if key.id == current.key.id
        ]
        assert revoked.revoked_at is not None
        await api.revoke(actor, owner_id=actor.user_id, key_id=current.key.id)
        assert revoked in await api.list_keys(actor, owner_id=actor.user_id)
    with pytest.raises(InvalidApiKey):
        await _read(db, current, PROFILE)
    assert await _usage() == []
    assert await _owner_sql(
        "SELECT count(*) FROM audit_log WHERE action = 'client_api.key_revoked'"
    ) == [(1,)]


@pytest.mark.parametrize(
    ("expiry_sql", "error"),
    [
        (
            "UPDATE client_api_keys SET created_at = now() - interval '2 days', "
            "expires_at = now() - interval '1 day'",
            InvalidApiKey,
        ),
        ("UPDATE client_api_entitlements SET valid_until = now()", ClientApiForbidden),
        ("UPDATE commercial_subscriptions SET period_end = now()", ClientApiForbidden),
    ],
)
async def test_expired_key_or_entitlement_does_not_consume_quota(db, expiry_sql, error):
    actor = await _candidate(db)
    await _grant(db, await _plus(db, actor))
    issued = await _issue(db, actor, PROFILE)
    await _owner_sql(expiry_sql)
    with pytest.raises(error):
        await _read(db, issued, PROFILE)
    assert await _usage() == []


async def test_key_expiry_is_rechecked_after_waiting_for_the_commercial_lock(db):
    actor = await _candidate(db)
    await _grant(db, await _plus(db, actor))
    key = await _issue(db, actor, PROFILE)
    async with (
        asyncio.timeout(15),
        db.sessionmaker() as blocker,
        service(db) as reader,
        db.sessionmaker() as observer,
    ):
        await _lock_candidate(blocker, actor.user_id)
        blocker_pid = await blocker.scalar(text("SELECT pg_backend_pid()"))
        reader_pid = await reader.session.scalar(text("SELECT pg_backend_pid()"))
        pending = asyncio.create_task(reader.read(key.secret, scope=PROFILE))
        try:
            await _wait_blocked_by(observer, reader_pid, blocker_pid)
            await _owner_sql(
                "UPDATE client_api_keys SET created_at = now() - interval '1 day', "
                "expires_at = clock_timestamp() WHERE id = :id",
                id=key.key.id,
            )
        finally:
            await blocker.rollback()
            (outcome,) = await asyncio.gather(pending, return_exceptions=True)
    assert isinstance(outcome, InvalidApiKey)
    assert await _usage() == []


async def test_current_actor_company_membership_and_role(db):
    own = (await _publish(db)).owner
    rival = (await _publish(db)).owner
    member = (await _publish(db, company_id=own.company_id)).owner
    await _grant(db, await _plus(db, own))
    await _grant(db, await _plus(db, rival))
    issued = await _issue(db, own, VACANCIES)
    spare = await _issue(db, own, VACANCIES)
    async with service(db, member) as api:
        with pytest.raises(ClientApiForbidden):
            await api.list_keys(member, owner_id=own.company_id)
    async with service(db, rival) as api:
        with pytest.raises(ClientApiNotFound):
            await api.revoke(rival, owner_id=rival.company_id, key_id=issued.key.id)
        with pytest.raises(ClientApiForbidden):
            await api.list_keys(replace(rival, company_id=own.company_id), owner_id=own.company_id)
    async with service(db, Principal(rival.user_id, UserRole.ADMIN, is_superadmin=True)) as api:
        with pytest.raises(ClientApiForbidden):
            await api.list_keys(
                Principal(rival.user_id, UserRole.ADMIN, True), owner_id=own.company_id
            )
    await _owner_sql(
        "UPDATE employer_companies SET status = 'blocked' WHERE id = :id", id=own.company_id
    )
    with pytest.raises(ClientApiForbidden):
        await _read(db, issued, VACANCIES)
    async with service(db, own) as api:
        assert set(await api.list_keys(own, owner_id=own.company_id)) == {issued.key, spare.key}
        await api.revoke(own, owner_id=own.company_id, key_id=spare.key.id)
        assert any(
            key.id == spare.key.id and key.revoked_at is not None
            for key in await api.list_keys(own, owner_id=own.company_id)
        )
    await _owner_sql(
        "UPDATE employer_companies SET status = 'approved' WHERE id = :id", id=own.company_id
    )

    async with db.sessionmaker() as session:
        await session.execute(
            update(CompanyMember)
            .where(CompanyMember.user_id == own.user_id)
            .values(role=MemberRole.RECRUITER)
        )
        await session.commit()
    with pytest.raises(ClientApiForbidden):
        await _read(db, issued, VACANCIES)
    async with service(db, own) as api:
        with pytest.raises(ClientApiForbidden):
            await api.revoke(own, owner_id=own.company_id, key_id=issued.key.id)

    async with db.sessionmaker() as session:
        await session.execute(delete(CompanyMember).where(CompanyMember.user_id == own.user_id))
        await session.commit()
    with pytest.raises(ClientApiForbidden):
        await _read(db, issued, VACANCIES)
    async with db.sessionmaker() as session:
        session.add(
            CompanyMember(user_id=own.user_id, company_id=own.company_id, role=MemberRole.OWNER)
        )
        await session.commit()
    with pytest.raises(ClientApiForbidden):
        await _read(db, issued, VACANCIES)
    replacement = await _issue(db, own, VACANCIES)
    assert await _usage() == []
    empty = await _read(db, replacement, VACANCIES)
    assert empty.total == 0 and empty.items == () and await _usage() == [(1,)]
    async with db.sessionmaker() as session:
        await session.execute(update(User).where(User.id == own.user_id).values(is_active=False))
        await session.commit()
    with pytest.raises(ClientApiForbidden):
        await _read(db, replacement, VACANCIES)


async def test_native_writers_and_paid_rls_projections(client, db, app):
    company = await approved_employer(client, db, app)
    rival = await approved_employer(client, db, app, name="Synthetic rival")
    actor, another = await verified_candidate(client), await verified_candidate(client, "FSP-2")
    own_vacancy = uuid.UUID(company["vacancy"]["id"])
    unknown_vacancy = uuid.UUID(rival["vacancy"]["id"])
    unmarked = await create_vacancy(client, company["token"], title="Synthetic historic vacancy")
    await _owner_sql(
        "UPDATE vacancies SET is_itmatch_native = false WHERE id IN (:first, :second)",
        first=unknown_vacancy,
        second=uuid.UUID(unmarked["id"]),
    )
    timeline = []
    for vacancy in (own_vacancy, unknown_vacancy):
        response = await client.post(
            f"{BOARD}/{vacancy}/respond",
            json={"message": "synthetic private application text", "is_itmatch_native": False},
            headers=bearer(actor["token"]),
        )
        assert response.status_code == 201, response.text
        timeline.append(uuid.UUID(response.json()["id"]))
    invitation = await invite(
        client, another, company, vacancy_id=str(own_vacancy), is_itmatch_native=False
    )
    invitation_id = uuid.UUID(invitation["id"])
    unknown_invitation = await invite(client, another, rival, vacancy_id=None)
    await _owner_sql(
        "UPDATE applications SET is_itmatch_native = false WHERE id = :id",
        id=uuid.UUID(unknown_invitation["id"]),
    )

    async with db.sessionmaker() as session:
        await set_rls_context(session, None, "system")
        profile = (
            await session.execute(
                select(CandidateProfile.id, CandidateProfile.user_id).where(
                    CandidateProfile.anon_id == uuid.UUID(actor["anon_id"])
                )
            )
        ).one()
        member = (
            await session.execute(
                select(CompanyMember.user_id, CompanyMember.company_id)
                .join(Vacancy, CompanyMember.company_id == Vacancy.company_id)
                .where(Vacancy.id == own_vacancy)
            )
        ).one()
        assert await session.scalar(
            select(Vacancy.is_itmatch_native).where(Vacancy.id == own_vacancy)
        )
        assert list(
            await session.scalars(
                select(Application.is_itmatch_native).where(
                    Application.id.in_([*timeline, invitation_id])
                )
            )
        ) == [True, True, True]
    candidate = Principal(profile.user_id, UserRole.CANDIDATE)
    employer = Principal(member.user_id, UserRole.EMPLOYER, company_id=member.company_id)
    await _grant(db, await _plus(db, candidate))
    await _grant(db, await _plus(db, employer))
    candidate_key = await _issue(db, candidate, PROFILE, CANDIDATE_APPLICATIONS)
    employer_key = await _issue(db, employer, VACANCIES, COMPANY_APPLICATIONS)
    assert await _usage() == []
    assert {uuid.UUID(item["id"]) for item in await mine(client, actor["token"])} == set(timeline)
    assert uuid.UUID(unknown_invitation["id"]) in {
        uuid.UUID(item["id"]) for item in await theirs(client, rival["token"])
    }
    assert await _usage() == []

    history = await _read(db, candidate_key, CANDIDATE_APPLICATIONS)
    assert history.total == 2
    assert {item["id"]: item["vacancy_id"] for item in history.items} == {
        timeline[0]: own_vacancy,
        timeline[1]: None,
    }
    for item in history.items:
        assert set(item) == {"id", "direction", "status", "created_at", "updated_at", "vacancy_id"}
        assert item["direction"] == ApplicationDirection.RESPONSE
    vacancies = await _read(db, employer_key, VACANCIES, limit=1)
    assert vacancies.total == 1 and vacancies.items[0]["id"] == own_vacancy
    assert set(vacancies.items[0]) == {"id", "title", "status", "created_at", "updated_at"}
    beyond = await _read(db, employer_key, VACANCIES, limit=1, offset=1)
    assert beyond.total == 1 and beyond.items == ()
    applications = await _read(db, employer_key, COMPANY_APPLICATIONS)
    assert applications.total == 2
    assert {item["id"]: item["direction"] for item in applications.items} == {
        timeline[0]: ApplicationDirection.RESPONSE,
        invitation_id: ApplicationDirection.INVITATION,
    }
    with pytest.raises(ClientApiNotFound):
        await _read(db, employer_key, VACANCIES, resource_id=uuid.UUID(unmarked["id"]))
    with pytest.raises(ClientApiNotFound):
        await _read(db, employer_key, COMPANY_APPLICATIONS, resource_id=timeline[1])
    with pytest.raises(ClientApiNotFound):
        await _read(db, candidate_key, CANDIDATE_APPLICATIONS, resource_id=invitation_id)
    assert await _usage() == [(1,), (3,)]

    async with db.sessionmaker() as session:
        role = (
            await session.execute(
                text(
                    "SELECT current_user, rolsuper, rolbypassrls, "
                    "row_security_active('client_api_keys') FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            )
        ).one()
        assert role == (APP_ROLE, False, False, True)
        (customer,) = await _owner_sql(
            "SELECT id, subject_id FROM client_api_keys WHERE id = :id", id=candidate_key.key.id
        )
        (organization,) = await _owner_sql(
            "SELECT id, subject_id FROM client_api_keys WHERE id = :id", id=employer_key.key.id
        )
        await set_rls_context(session, candidate.user_id, candidate.role)
        await _context(session, subject_id=organization.subject_id)
        assert await session.scalar(text("SELECT count(*) FROM client_api_keys")) == 0
        assert await session.scalar(text("SELECT count(*) FROM client_api_entitlements")) == 0
        await _context(
            session, subject_id=customer.subject_id, owner_id=candidate.user_id, operation=PROFILE
        )
        assert list(await session.scalars(select(CandidateProfile.id))) == [profile.id]
        assert list(await session.scalars(select(Vacancy.id))) == []
        await set_rls_context(session, employer.user_id, employer.role)
        await _context(
            session,
            subject_id=organization.subject_id,
            owner_id=employer.company_id,
            operation=VACANCIES,
        )
        assert list(await session.scalars(select(Vacancy.id))) == [own_vacancy]
        assert list(await session.scalars(select(Application.id))) == []
        await _context(session, subject_id=customer.subject_id)
        assert await session.scalar(text("SELECT count(*) FROM client_api_keys")) == 0
        await set_rls_context(session, None, "client_api_lookup")
        await _context(session, key_id=employer_key.key.id)
        assert list(await session.scalars(text("SELECT id FROM client_api_keys"))) == [
            employer_key.key.id
        ]
        with pytest.raises(DBAPIError):
            await session.execute(text("UPDATE client_api_keys SET scopes = 8"))


async def test_last_slot_is_atomic_across_keys_and_connections(db):
    owner = (await _publish(db)).owner
    await _grant(db, await _plus(db, owner))
    one, two = await _issue(db, owner, VACANCIES), await _issue(db, owner, VACANCIES)
    policy = replace(POLICY, daily_limit=1)
    async with db.sessionmaker() as first, db.sessionmaker() as second:
        assert await first.scalar(text("SELECT pg_backend_pid()")) != await second.scalar(
            text("SELECT pg_backend_pid()")
        )
        results = await asyncio.gather(
            ClientApiService(first, policy=policy).read(one.secret, scope=VACANCIES),
            ClientApiService(second, policy=policy).read(two.secret, scope=VACANCIES),
            return_exceptions=True,
        )
    (denied,) = [value for value in results if isinstance(value, ClientApiQuotaExceeded)]
    (admitted,) = [value for value in results if not isinstance(value, BaseException)]
    assert (
        admitted.remaining == 0 and admitted.total == 0 and admitted.resets_at == denied.resets_at
    )
    assert admitted.resets_at.tzinfo == UTC and admitted.resets_at.hour == 0
    assert await _usage() == [(1,)]


async def test_concurrent_retry_charges_and_audits_once_at_last_slot(db):
    actor = await _candidate(db)
    await _grant(db, await _plus(db, actor))
    issued = await _issue(db, actor, PROFILE, CANDIDATE_APPLICATIONS)
    request_id = uuid.uuid4()
    policy = replace(POLICY, daily_limit=1)
    async with db.sessionmaker() as first, db.sessionmaker() as second:
        assert await first.scalar(text("SELECT pg_backend_pid()")) != await second.scalar(
            text("SELECT pg_backend_pid()")
        )
        first_result, retry_result = await asyncio.gather(
            ClientApiService(first, policy=policy).read(
                issued.secret, scope=PROFILE, request_id=request_id
            ),
            ClientApiService(second, policy=policy).read(
                issued.secret, scope=PROFILE, request_id=request_id
            ),
        )
    assert first_result == retry_result and first_result.remaining == 0
    with pytest.raises(ClientApiQuotaExceeded):
        await _read(db, issued, PROFILE, policy=policy, request_id=uuid.uuid4())
    for parameters in (
        {"offset": 1},
        {"limit": 1},
        {"resource_id": uuid.uuid4()},
    ):
        with pytest.raises(ClientApiForbidden, match="request identity was reused"):
            await _read(db, issued, PROFILE, policy=policy, request_id=request_id, **parameters)
    with pytest.raises(ClientApiForbidden, match="request identity was reused"):
        await _read(db, issued, CANDIDATE_APPLICATIONS, policy=policy, request_id=request_id)
    assert await _usage() == [(1,)]
    assert await _owner_sql("SELECT count(*) FROM audit_log WHERE action = 'client_api.read'") == [
        (1,)
    ]
    assert await _owner_sql("SELECT count(*) FROM client_api_read_receipts") == [(1,)]


async def test_retry_can_cross_utc_midnight_and_still_reads_current_projection(db, monkeypatch):
    actor = await _candidate(db)
    await _grant(db, await _plus(db, actor))
    issued = await _issue(db, actor, PROFILE)
    other_key = await _issue(db, actor, PROFILE)
    request_id = uuid.uuid4()
    policy = replace(POLICY, daily_limit=1)
    (profile,) = await _owner_sql(
        "SELECT id, version FROM candidate_profiles WHERE user_id = :id", id=actor.user_id
    )
    first = await _read(
        db, issued, PROFILE, resource_id=profile.id, policy=policy, request_id=request_id
    )
    await _owner_sql(
        "UPDATE candidate_profiles SET version = version + 1 WHERE id = :id", id=profile.id
    )

    async def just_past_midnight(_session):
        return first.resets_at + timedelta(seconds=1)

    monkeypatch.setattr(client_api, "_database_time", just_past_midnight)
    retry = await _read(
        db, issued, PROFILE, resource_id=profile.id, policy=policy, request_id=request_id
    )
    assert retry.items[0]["version"] == first.items[0]["version"] + 1
    assert retry.remaining == first.remaining == 0
    assert retry.resets_at == first.resets_at
    assert await _usage() == [(1,)]

    separate = await _read(
        db, other_key, PROFILE, resource_id=profile.id, policy=policy, request_id=request_id
    )
    assert separate.resets_at == first.resets_at + timedelta(days=1)
    assert await _usage() == [(1,), (1,)]
    assert await _owner_sql("SELECT count(*) FROM audit_log WHERE action = 'client_api.read'") == [
        (2,)
    ]

    (key_scope,) = await _owner_sql(
        "SELECT subject_id FROM client_api_keys WHERE id = :id", id=issued.key.id
    )
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor.user_id, actor.role)
        await _context(
            session,
            key_id=issued.key.id,
            subject_id=key_scope.subject_id,
            owner_id=actor.user_id,
            operation=PROFILE,
        )
        assert await session.scalar(text("SELECT count(*) FROM client_api_read_receipts")) == 1
        assert (
            await session.scalar(
                text("SELECT count(*) FROM client_api_read_receipts WHERE key_id = :other"),
                {"other": other_key.key.id},
            )
            == 0
        )
        result = await session.execute(
            text("UPDATE client_api_read_receipts SET remaining = 99 RETURNING request_id")
        )
        assert not result.all()
        result = await session.execute(
            text("DELETE FROM client_api_read_receipts RETURNING key_id")
        )
        assert not result.all()
    await _owner_sql("DELETE FROM candidate_profiles WHERE id = :id", id=profile.id)
    with pytest.raises(ClientApiNotFound):
        await _read(
            db, issued, PROFILE, resource_id=profile.id, policy=policy, request_id=request_id
        )
    assert await _usage() == [(1,), (1,)]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("revoke", InvalidApiKey),
        ("downgrade", ClientApiForbidden),
        ("membership", ClientApiForbidden),
    ],
)
async def test_retry_reauthorizes_after_key_or_entitlement_changes(db, change, error):
    actor = (await _publish(db)).owner
    checkout = await _plus(db, actor)
    await _grant(db, checkout)
    issued = await _issue(db, actor, VACANCIES)
    request_id = uuid.uuid4()
    await _read(db, issued, VACANCIES, request_id=request_id)
    if change == "revoke":
        async with service(db, actor) as api:
            await api.revoke(actor, owner_id=actor.company_id, key_id=issued.key.id)
        assert await _owner_sql("SELECT count(*) FROM client_api_read_receipts") == [(0,)]
    elif change == "downgrade":
        await _grant(db, checkout, version=2, days=None)
    else:
        await _owner_sql("DELETE FROM company_members WHERE user_id = :id", id=actor.user_id)
    with pytest.raises(error):
        await _read(db, issued, VACANCIES, request_id=request_id)
    assert await _usage() == [(1,)]
    assert await _owner_sql("SELECT count(*) FROM audit_log WHERE action = 'client_api.read'") == [
        (1,)
    ]


async def test_key_management_cleans_only_own_expired_receipts(db):
    actor, other = await _candidate(db), await _candidate(db)
    await _grant(db, await _plus(db, actor))
    await _grant(db, await _plus(db, other))
    issued, other_key = await _issue(db, actor, PROFILE), await _issue(db, other, PROFILE)
    request_id = uuid.uuid4()
    await _read(db, issued, PROFILE, request_id=request_id)
    await _read(db, other_key, PROFILE, request_id=request_id)
    await _owner_sql(
        "UPDATE client_api_keys SET created_at = now() - interval '1 day', expires_at = now()"
    )
    await _owner_sql("UPDATE client_api_read_receipts SET expires_at = now()")
    with pytest.raises(InvalidApiKey):
        await _read(db, issued, PROFILE, request_id=request_id)
    assert await _owner_sql("SELECT count(*) FROM client_api_read_receipts") == [(2,)]
    async with service(db, actor) as api:
        (visible_key,) = await api.list_keys(actor, owner_id=actor.user_id)
        assert visible_key.id == issued.key.id
    assert await _owner_sql("SELECT key_id FROM client_api_read_receipts") == [(other_key.key.id,)]


@pytest.mark.parametrize("read_first", [False, True])
async def test_revoke_and_read_serialize(db, monkeypatch, read_first):
    actor = await _candidate(db)
    await _grant(db, await _plus(db, actor))
    key = await _issue(db, actor, PROFILE)

    async with (
        asyncio.timeout(15),
        service(db) as reader,
        service(db, actor) as revoker,
        db.sessionmaker() as observer,
    ):
        reader_pid = await reader.session.scalar(text("SELECT pg_backend_pid()"))
        revoker_pid = await revoker.session.scalar(text("SELECT pg_backend_pid()"))
        entered, release = asyncio.Event(), asyncio.Event()
        holder = reader if read_first else revoker
        record = holder.audit.record

        async def delayed_record(*args):
            entered.set()
            await release.wait()
            await record(*args)

        monkeypatch.setattr(holder.audit, "record", delayed_record)
        read = reader.read(key.secret, scope=PROFILE)
        revoke = revoker.revoke(actor, owner_id=actor.user_id, key_id=key.key.id)
        first = asyncio.create_task(read if read_first else revoke)
        second = None
        try:
            await entered.wait()
            second = asyncio.create_task(revoke if read_first else read)
            blocker, blocked = (
                (reader_pid, revoker_pid) if read_first else (revoker_pid, reader_pid)
            )
            await _wait_blocked_by(observer, blocked, blocker)
        finally:
            release.set()
            if second is None:
                (revoke if read_first else read).close()
            outcomes = await asyncio.gather(
                *([first, second] if second is not None else [first]), return_exceptions=True
            )
    if read_first:
        assert outcomes[0].total == 1 and outcomes[1] is None
        assert await _usage() == [(1,)]
    else:
        assert outcomes[0] is None and isinstance(outcomes[1], InvalidApiKey)
        assert await _usage() == []
    with pytest.raises(InvalidApiKey):
        await _read(db, key, PROFILE)


async def test_audit_database_failure_rolls_back_charge_and_returns_generic_error(db):
    actor = await _candidate(db)
    await _grant(db, await _plus(db, actor))
    key = await _issue(db, actor, PROFILE)
    policy = replace(POLICY, daily_limit=1)
    await _owner_sql(
        "CREATE FUNCTION fail_client_api_audit() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN RAISE EXCEPTION 'synthetic audit failure'; END $$"
    )
    await _owner_sql(
        "CREATE TRIGGER fail_client_api_audit BEFORE INSERT ON audit_log FOR EACH ROW "
        "WHEN (new.action = 'client_api.read') EXECUTE FUNCTION fail_client_api_audit()"
    )
    request_id = uuid.uuid4()
    try:
        with pytest.raises(ClientApiUnavailable, match=r"^client API data unavailable$"):
            await _read(db, key, PROFILE, policy=policy, request_id=request_id)
        assert await _usage() == []
        assert await _owner_sql("SELECT count(*) FROM client_api_read_receipts") == [(0,)]
    finally:
        await _owner_sql("DROP TRIGGER fail_client_api_audit ON audit_log")
        await _owner_sql("DROP FUNCTION fail_client_api_audit()")
    recovered = await _read(db, key, PROFILE, policy=policy, request_id=request_id)
    assert recovered.remaining == 0 and await _usage() == [(1,)]
    assert await _owner_sql("SELECT request_id FROM client_api_read_receipts") == [(request_id,)]
    assert await _owner_sql(
        "SELECT count(*) FROM audit_log WHERE action = 'client_api.read' "
        "AND meta::jsonb ->> 'request_id' = :request_id",
        request_id=str(request_id),
    ) == [(1,)]
