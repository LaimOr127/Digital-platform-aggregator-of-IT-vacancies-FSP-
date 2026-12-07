import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.crypto import FieldCipher
from app.core.errors import ForbiddenError, NotFoundError
from app.db.session import Database, set_rls_context
from app.models import (
    Application,
    AuditLog,
    CandidateProfile,
    CompanyMember,
    EmployerCompany,
    User,
    Vacancy,
)
from app.models.enums import (
    ApplicationDirection,
    ApplicationStatus,
    CompanyStatus,
    Grade,
    MemberRole,
    UserRole,
    VacancyStatus,
    WorkFormat,
)
from app.models.recruiter_contacts import ContactChannelKind, ContactVisibility, RecipientKind
from app.schemas.account_experience import PreferencesPatch
from app.services.access import Principal
from app.services.account_experience import AccountExperienceService
from app.services.recruiter_contacts import (
    ContactQuotaExceededError,
    RecruiterContactsService,
    merge_recipients,
)

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_POSTGRES_URL"), reason="requires PostgreSQL"
)
_CIPHER = FieldCipher("ab" * 32)


@dataclass(frozen=True)
class PublishedContact:
    owner: Principal
    recipient_id: uuid.UUID
    vacancy_id: uuid.UUID
    address: str


@asynccontextmanager
async def _contacts(db: Database, actor: Principal) -> AsyncIterator[RecruiterContactsService]:
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor.user_id, actor.role)
        yield RecruiterContactsService(session, actor, _CIPHER)


async def _candidate(db: Database) -> Principal:
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, "system")
        account = User(
            email=f"candidate-{uuid.uuid4()}@example.test",
            password_hash="synthetic",
            role=UserRole.CANDIDATE,
            email_verified=True,
        )
        session.add(account)
        await session.flush()
        session.add(CandidateProfile(user_id=account.id))
        await session.commit()
    return Principal(account.id, UserRole.CANDIDATE)


async def _publish(db: Database, *, company_id: uuid.UUID | None = None) -> PublishedContact:
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, "system")
        if company_id is None:
            company = EmployerCompany(name="Synthetic employer", status=CompanyStatus.APPROVED)
            session.add(company)
            await session.flush()
            company_id = company.id
            role = MemberRole.OWNER
        else:
            role = MemberRole.RECRUITER
        user = User(
            email=f"recruiter-{uuid.uuid4()}@example.test",
            password_hash="synthetic",
            role=UserRole.EMPLOYER,
            email_verified=True,
        )
        session.add(user)
        await session.flush()
        vacancy = Vacancy(
            company_id=company_id,
            created_by=user.id,
            title="Synthetic vacancy",
            grade=Grade.MIDDLE,
            work_format=WorkFormat.REMOTE,
            status=VacancyStatus.ACTIVE,
            salary_min=1,
            salary_max=2,
        )
        session.add_all([vacancy, CompanyMember(company_id=company_id, user_id=user.id, role=role)])
        await session.commit()
    owner = Principal(
        user.id,
        UserRole.EMPLOYER,
        company_id=company_id,
        member_role=role,
        company_status=CompanyStatus.APPROVED,
    )
    async with _contacts(db, owner) as service:
        await service.set_channel(
            RecipientKind.RECRUITER, ContactChannelKind.EMAIL, address=user.email, show_address=True
        )
        recipient = await service.set_consent(
            RecipientKind.RECRUITER, accepting=True, visibility=ContactVisibility.VACANCY
        )
    return PublishedContact(owner, recipient.id, vacancy.id, user.email)


async def _wait_blocked_by(observer, pid: int, blocker: int) -> None:
    async with asyncio.timeout(5):
        while blocker not in await observer.scalar(
            text("SELECT pg_blocking_pids(:pid)"), {"pid": pid}
        ):
            await asyncio.sleep(0.01)


async def test_list_quota_open_and_exclusive_merge_take_locks_in_order(db: Database):
    candidate = await _candidate(db)
    source = await _publish(db)
    target = await _publish(db, company_id=source.owner.company_id)
    loop = asyncio.get_running_loop()
    merge_pid = loop.create_future()
    opening_pid = loop.create_future()

    async def merge():
        async with db.sessionmaker() as session:
            merge_pid.set_result(await session.scalar(text("SELECT pg_backend_pid()")))
            await merge_recipients(session, source.recipient_id, target.recipient_id)

    async def open_contact():
        async with _contacts(db, candidate) as service:
            opening_pid.set_result(await service.session.scalar(text("SELECT pg_backend_pid()")))
            return await service.open_contact(
                source.recipient_id, ContactChannelKind.EMAIL, vacancy_id=source.vacancy_id
            )

    async with (
        asyncio.timeout(12),
        db.sessionmaker() as observer,
        _contacts(db, candidate) as listing,
    ):
        listing_pid = await listing.session.scalar(text("SELECT pg_backend_pid()"))
        assert (await listing.list_recipients(source.vacancy_id))[0].id == source.recipient_id
        merger = asyncio.create_task(merge())
        opener = None
        try:
            await _wait_blocked_by(observer, await merge_pid, listing_pid)
            opener = asyncio.create_task(open_contact())
            await _wait_blocked_by(observer, await opening_pid, listing_pid)
            assert len({listing_pid, merge_pid.result(), opening_pid.result()}) == 3
            assert (await listing.get_quota()).remaining == 10
            await merger
            opened = await opener
            assert (opened.recipient_id, opened.address, opened.quota.remaining) == (
                target.recipient_id,
                target.address,
                9,
            )
        finally:
            for task in (merger, opener):
                if task is not None and not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)


async def _open(
    service: RecruiterContactsService,
    contact: PublishedContact,
    channel: ContactChannelKind = ContactChannelKind.EMAIL,
):
    return await service.open_contact(contact.recipient_id, channel, vacancy_id=contact.vacancy_id)


async def _parallel_open(url: str, candidate: Principal, contacts: list[PublishedContact]):
    # Hold each connection at the start barrier so pool reuse cannot fake concurrency.
    engine = create_async_engine(url, pool_size=len(contacts), max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    pids: set[int] = set()
    all_ready = asyncio.Event()

    async def open_one(contact):
        async with sessions() as session:
            await set_rls_context(session, candidate.user_id, candidate.role)
            service = RecruiterContactsService(session, candidate, _CIPHER)
            pid = await session.scalar(text("SELECT pg_backend_pid()"))
            pids.add(pid)
            if len(pids) == len(contacts):
                all_ready.set()
            await all_ready.wait()
            try:
                return await _open(service, contact)
            except ContactQuotaExceededError as error:
                return error

    try:
        async with asyncio.timeout(15):
            result = await asyncio.gather(*(open_one(contact) for contact in contacts))
        assert len(pids) == len(contacts)
        return result
    finally:
        await engine.dispose()


async def test_twenty_distinct_openings_and_same_recipient_race(db: Database, pg_app_url: str):
    candidate = await _candidate(db)
    repeat_candidate = await _candidate(db)
    contacts = [await _publish(db) for _ in range(20)]
    result = await _parallel_open(pg_app_url, candidate, contacts)
    assert sum(isinstance(opened, ContactQuotaExceededError) for opened in result) == 10
    assert (
        sum(
            opened.first_opening
            for opened in result
            if not isinstance(opened, ContactQuotaExceededError)
        )
        == 10
    )
    same = await _parallel_open(pg_app_url, repeat_candidate, [contacts[0]] * 20)
    assert sum(opened.first_opening for opened in same) == 1
    assert {opened.quota.remaining for opened in same} == {9}

    async with _contacts(db, candidate) as service:
        role = (
            await service.session.execute(
                text(
                    "SELECT current_user, r.rolsuper, r.rolbypassrls, "
                    "r.oid = t.relowner AS owns_table "
                    "FROM pg_roles r CROSS JOIN pg_class t "
                    "WHERE r.rolname = current_user "
                    "AND t.oid = 'recruiter_contact_openings'::regclass"
                )
            )
        ).one()
        assert not (role.rolsuper or role.rolbypassrls or role.owns_table)
        assert (
            await service.session.scalar(text("SELECT count(*) FROM recruiter_contact_openings"))
            == 10
        )
        assert (
            await service.session.scalar(text("SELECT count(*) FROM recruiter_contact_channels"))
            == 0
        )
        assert (
            await service.session.scalar(
                text(
                    "WITH changed AS (UPDATE recruiter_contact_openings "
                    "SET chargeable = false RETURNING 1) "
                    "SELECT count(*) FROM changed"
                )
            )
            == 0
        )


async def test_consent_pause_visibility_blocking_and_owner_scope(db: Database):
    known = await _candidate(db)
    new = await _candidate(db)
    contact = await _publish(db)
    colleague = await _publish(db, company_id=contact.owner.company_id)
    outsider = await _publish(db)
    async with _contacts(db, contact.owner) as owner:
        inbox = await owner.set_channel(
            RecipientKind.COMPANY_INBOX,
            ContactChannelKind.EMAIL,
            address="inbox@example.test",
            show_address=True,
        )
        await owner.set_consent(
            RecipientKind.COMPANY_INBOX, accepting=True, visibility=ContactVisibility.VACANCY
        )
        await owner.set_channel(
            RecipientKind.RECRUITER,
            ContactChannelKind.TELEGRAM,
            address="@ITMatchDemo",
            show_address=True,
            relay_message=True,
            notify=True,
        )
    assert inbox.id != contact.recipient_id
    async with _contacts(db, colleague.owner) as service:
        with pytest.raises(ForbiddenError):
            await service.set_consent(
                RecipientKind.COMPANY_INBOX,
                accepting=False,
                visibility=ContactVisibility.APPLICATION,
            )
    forged = replace(outsider.owner, company_id=contact.owner.company_id)
    async with _contacts(db, forged) as service:
        with pytest.raises(ForbiddenError):
            await service.get_recipient(RecipientKind.COMPANY_INBOX)
    async with _contacts(db, known) as service:
        with pytest.raises(NotFoundError):
            await service.open_contact(
                contact.recipient_id, ContactChannelKind.EMAIL, vacancy_id=outsider.vacancy_id
            )
        with pytest.raises(NotFoundError):
            await service.open_contact(
                contact.recipient_id, ContactChannelKind.EMAIL, vacancy_id=colleague.vacancy_id
            )
        assert (await _open(service, contact)).quota.remaining == 9
        assert (
            await service.open_contact(
                inbox.id, ContactChannelKind.EMAIL, vacancy_id=colleague.vacancy_id
            )
        ).quota.remaining == 8
    async with _contacts(db, contact.owner) as owner:
        await owner.set_consent(
            RecipientKind.RECRUITER, accepting=False, visibility=ContactVisibility.VACANCY
        )
    async with _contacts(db, new) as service:
        assert {row.id for row in await service.list_recipients(contact.vacancy_id)} == {inbox.id}
        with pytest.raises(NotFoundError):
            await _open(service, contact)
    async with _contacts(db, known) as service:
        rows = await service.list_recipients(contact.vacancy_id)
        assert {row.id for row in rows if row.previously_opened} == {inbox.id, contact.recipient_id}
        assert all(row.display_name == "Synthetic employer" for row in rows)
        reopened = await _open(service, contact, ContactChannelKind.TELEGRAM)
        assert (reopened.address, reopened.first_opening, reopened.quota.remaining) == (
            "@itmatchdemo",
            False,
            8,
        )
    async with _contacts(db, contact.owner) as owner:
        changed = await owner.set_channel(
            RecipientKind.RECRUITER,
            ContactChannelKind.TELEGRAM,
            address="@anotherDemo",
            show_address=False,
        )
        telegram = next(
            channel
            for channel in changed.channels
            if channel.channel == ContactChannelKind.TELEGRAM
        )
        assert not (telegram.show_address or telegram.relay_message or telegram.notify)
        await owner.set_consent(
            RecipientKind.RECRUITER, accepting=False, visibility=ContactVisibility.APPLICATION
        )
    async with _contacts(db, known) as service:
        with pytest.raises(NotFoundError):
            await _open(service, contact)
        await _add_application(db, known, contact, direction=ApplicationDirection.RESPONSE)
        with pytest.raises(NotFoundError):
            await _open(service, contact, ContactChannelKind.TELEGRAM)
        assert not (await _open(service, contact)).first_opening
    async with db.sessionmaker.begin() as session:
        await set_rls_context(session, None, "system")
        await session.execute(
            update(Application)
            .where(Application.vacancy_id == contact.vacancy_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    async with _contacts(db, known) as service:
        with pytest.raises(NotFoundError):
            await _open(service, contact)
    async with _contacts(db, contact.owner) as owner:
        await owner.set_consent(
            RecipientKind.RECRUITER, accepting=False, visibility=ContactVisibility.VACANCY
        )
    async with db.sessionmaker.begin() as session:
        await set_rls_context(session, None, "system")
        await session.execute(
            update(User).where(User.id == contact.owner.user_id).values(email_verified=False)
        )
    async with _contacts(db, known) as service:
        with pytest.raises(NotFoundError):
            await _open(service, contact)
    async with db.sessionmaker.begin() as session:
        await set_rls_context(session, None, "system")
        await session.execute(
            update(User).where(User.id == contact.owner.user_id).values(email_verified=True)
        )
        await session.execute(
            update(EmployerCompany)
            .where(EmployerCompany.id == contact.owner.company_id)
            .values(status=CompanyStatus.BLOCKED)
        )
    async with _contacts(db, known) as service:
        with pytest.raises(NotFoundError):
            await _open(service, contact)


async def _add_application(
    db: Database,
    candidate: Principal,
    contact: PublishedContact,
    *,
    direction: ApplicationDirection,
    accepted: bool = False,
):
    async with db.sessionmaker.begin() as session:
        await set_rls_context(session, None, "system")
        profile = await session.scalar(
            select(CandidateProfile.id).where(CandidateProfile.user_id == candidate.user_id)
        )
        application = Application(
            direction=direction,
            vacancy_id=contact.vacancy_id,
            profile_id=profile,
            company_id=contact.owner.company_id,
            created_by=contact.owner.user_id,
            company_name="Synthetic employer",
            title="Synthetic vacancy",
            description="",
            grade=Grade.MIDDLE,
            work_format=WorkFormat.REMOTE,
            salary_min=1,
            salary_max=2,
            status=ApplicationStatus.ACCEPTED if accepted else ApplicationStatus.SENT,
            contact_method=contact.address
            if direction == ApplicationDirection.INVITATION or accepted
            else None,
            responded_at=datetime.now(UTC) if accepted else None,
            expires_at=datetime.now(UTC) + timedelta(days=7),
        )
        session.add(application)
        if accepted:
            await session.flush()
            session.add(
                AuditLog(
                    actor_id=contact.owner.user_id,
                    action="application.accepted",
                    target_type="application",
                    target_id=application.id,
                )
            )


async def test_legacy_pair_and_canonical_merge_preserve_the_earliest_fact(db: Database):
    candidate = await _candidate(db)
    historical = await _publish(db)
    await _add_application(db, candidate, historical, direction=ApplicationDirection.INVITATION)
    async with _contacts(db, historical.owner) as owner:
        await owner.set_consent(
            RecipientKind.RECRUITER, accepting=False, visibility=ContactVisibility.APPLICATION
        )
    async with _contacts(db, candidate) as service:
        assert (await service.list_recipients(historical.vacancy_id))[0].previously_opened
        legacy = await _open(service, historical)
        assert not legacy.first_opening and legacy.quota.remaining == 10

    legacy_response = await _publish(db)
    await _add_application(
        db, candidate, legacy_response, direction=ApplicationDirection.RESPONSE, accepted=True
    )
    async with _contacts(db, candidate) as service:
        accepted = await _open(service, legacy_response)
        assert not accepted.first_opening and accepted.quota.remaining == 10

    source = await _publish(db)
    target = await _publish(db, company_id=source.owner.company_id)
    async with _contacts(db, candidate) as service:
        assert (await _open(service, source)).quota.remaining == 9
        assert (await _open(service, target)).quota.remaining == 8
    async with db.sessionmaker() as session:
        await merge_recipients(session, source.recipient_id, target.recipient_id)
        await merge_recipients(session, source.recipient_id, target.recipient_id)
    async with _contacts(db, candidate) as service:
        assert (await service.get_quota()).remaining == 9
        assert (await service.list_recipients(source.vacancy_id))[0].previously_opened
        unchanged = await _open(service, source)
        assert unchanged.recipient_id == target.recipient_id
        assert not unchanged.first_opening and unchanged.quota.remaining == 9


async def _set_zone(db: Database, actor: Principal, zone: str) -> None:
    async with _contacts(db, actor) as service:
        await AccountExperienceService(service.session, actor).patch_preferences(
            PreferencesPatch(timezone=zone)
        )


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


@pytest.mark.parametrize(
    ("start", "end", "hours"),
    [
        ("2026-03-28T23:00", "2026-03-29T22:00", 23),
        ("2026-10-24T22:00", "2026-10-25T23:00", 25),
    ],
)
async def test_iana_dst_quota_windows_and_repeat_across_midnight(db: Database, start, end, hours):
    candidate = await _candidate(db)
    contact = await _publish(db)
    await _set_zone(db, candidate, "Europe/Berlin")
    current = _at(start)

    async def clock():
        return current

    async with _contacts(db, candidate) as service:
        service._now = clock
        opened = await _open(service, contact)
        assert opened.quota.reset_at - current == timedelta(hours=hours)
        current = _at(end) - timedelta(microseconds=1)
        assert (await service.get_quota()).remaining == 9
        current = _at(end)
        assert (await service.get_quota()).remaining == 10
        assert not (await _open(service, contact)).first_opening
        assert (await service.get_quota()).remaining == 10


async def test_timezone_requests_carry_spend_through_real_trigger_until_berlin_midnight(
    db: Database,
):
    candidate = await _candidate(db)
    contacts = [await _publish(db) for _ in range(7)]
    await _set_zone(db, candidate, "Europe/Moscow")
    current = _at("2026-07-01T20:00")

    async def clock():
        return current

    async with _contacts(db, candidate) as service:
        service._now = clock
        for contact in contacts[:5]:
            quota = (await _open(service, contact)).quota
        assert (quota.remaining, quota.timezone, quota.reset_at) == (
            5,
            "Europe/Moscow",
            _at("2026-07-01T21:00"),
        )
        await _set_zone(db, contacts[0].owner, "America/Los_Angeles")
        await _set_zone(db, candidate, "Asia/Tokyo")
        await _set_zone(db, candidate, "Europe/Berlin")

        owner = create_async_engine(os.environ["TEST_POSTGRES_URL"])
        try:
            async with owner.begin() as connection:
                changes = (
                    await connection.execute(
                        text(
                            "SELECT candidate_id, timezone "
                            "FROM contact_timezone_changes ORDER BY id"
                        )
                    )
                ).all()
                assert changes == [
                    (candidate.user_id, "Asia/Tokyo"),
                    (candidate.user_id, "Europe/Berlin"),
                ]
                for zone, moment in [
                    ("Asia/Tokyo", "2026-07-01T20:15"),
                    ("Europe/Berlin", "2026-07-01T20:30"),
                ]:
                    await connection.execute(
                        text(
                            "UPDATE contact_timezone_changes "
                            "SET changed_at = :at WHERE timezone = :zone"
                        ),
                        {"at": _at(moment), "zone": zone},
                    )
        finally:
            await owner.dispose()

        current = _at("2026-07-01T21:00") - timedelta(microseconds=1)
        old = await service.get_quota()
        assert (old.timezone, old.remaining, old.reset_at) == (
            "Europe/Moscow",
            5,
            _at("2026-07-01T22:00"),
        )
        current = _at("2026-07-01T21:00")
        switch = await service.get_quota()
        assert (switch.timezone, switch.remaining, switch.reset_at) == (
            "Europe/Berlin",
            5,
            _at("2026-07-01T22:00"),
        )
        for contact in contacts[5:]:
            await _open(service, contact)
        current = _at("2026-07-01T22:00") - timedelta(microseconds=1)
        assert (await service.get_quota()).remaining == 3
        current = _at("2026-07-01T22:00")
        assert (await service.get_quota()).remaining == 10
