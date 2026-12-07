"""Run on the disposable PostgreSQL cluster behind TEST_POSTGRES_URL."""

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.crypto import FieldCipher, outbox_payload_context, profile_field_context
from app.core.errors import ForbiddenError, NotFoundError
from app.db.session import SYSTEM_ROLE, Database, set_rls_context
from app.models import (
    Application,
    AuditLog,
    CandidateProfile,
    CompanyMember,
    EmployerCompany,
    OutboxMessage,
    User,
    Vacancy,
)
from app.models.auto_response import (
    AutoResponseIntent,
    AutoResponseSettings,
    AutoResponseVacancyFacts,
)
from app.models.enums import CompanyStatus, MemberRole, UserRole
from app.repositories.candidates import CandidateProfileRepository
from app.schemas.applications import InvitationIn, ResponseIn
from app.schemas.employer import VacancyCreateIn
from app.services.access import Principal
from app.services.applications.candidate import (
    CandidateApplicationService,
    OpenApplicationPairError,
)
from app.services.applications.common import read_contacts
from app.services.applications.employer import EmployerApplicationService
from app.services.auto_responses import (
    AutoResponseClaim,
    AutoResponseRules,
    AutoResponseService,
    ProcessOutcome,
    StaleAutoResponsePreview,
    StaleAutoResponseProfile,
)
from app.services.auto_responses import (
    AutoResponseReason as Reason,
)
from app.services.employer import EmployerService
from app.services.outbox import PAYLOAD_VERSION
from tests.dbsetup import APP_ROLE
from tests.flows import verified_candidate
from tests.helpers import bearer
from tests.test_applications import BOARD
from tests.test_recruiter_contacts_postgres import _wait_blocked_by

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_POSTGRES_URL"), reason="requires PostgreSQL"
)
LEASE = timedelta(seconds=10)


@dataclass
class Clock:
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def cipher(settings) -> FieldCipher:
    return FieldCipher(settings.field_encryption_key.get_secret_value())


@asynccontextmanager
async def _service(
    db: Database, cipher: FieldCipher, clock: Clock, actor: Principal | None = None
) -> AsyncIterator[AutoResponseService]:
    async with db.sessionmaker() as session:
        await set_rls_context(
            session, actor.user_id if actor else None, actor.role if actor else SYSTEM_ROLE
        )
        async def test_entitlement(_session, _actor_id):
            return True

        yield AutoResponseService(
            session, cipher, clock=clock, lease=LEASE, entitled=test_entitlement
        )


async def _candidate(db, cipher, *, contacts=True) -> Principal:
    actor = Principal(uuid.uuid4(), UserRole.CANDIDATE)
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        session.add(
            User(
                id=actor.user_id,
                email=f"{actor.user_id}@example.test",
                password_hash="synthetic",
                role=actor.role,
                email_verified=True,
                consent_at=datetime.now(UTC),
            )
        )
        await session.flush()
        session.add(
            CandidateProfile(
                user_id=actor.user_id,
                full_name_enc=cipher.encrypt(
                    "Synthetic test candidate", profile_field_context("full_name", actor.user_id)
                ),
                contacts_enc=cipher.encrypt(
                    json.dumps({"email": "contact@example.test"} if contacts else {}),
                    profile_field_context("contacts", actor.user_id),
                ),
            )
        )
        await session.commit()
    return actor


async def _employer(db) -> Principal:
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        user = User(
            email=f"{uuid.uuid4()}@example.test",
            password_hash="synthetic",
            role=UserRole.EMPLOYER,
            email_verified=True,
        )
        company = EmployerCompany(name="Synthetic employer", status=CompanyStatus.APPROVED)
        session.add_all([user, company])
        await session.flush()
        session.add(CompanyMember(company_id=company.id, user_id=user.id, role=MemberRole.OWNER))
        await session.commit()
        return Principal(
            user.id,
            UserRole.EMPLOYER,
            company_id=company.id,
            member_role=MemberRole.OWNER,
            company_status=CompanyStatus.APPROVED,
        )


async def _vacancy(db, employer=None, **overrides) -> uuid.UUID:
    employer = employer or await _employer(db)
    data = {
        "title": "Synthetic native vacancy",
        "grade": "middle",
        "specialization": "backend",
        "work_format": "remote",
        "salary_min": 100_000,
        "salary_max": 150_000,
    }
    async with db.sessionmaker() as session:
        await set_rls_context(session, employer.user_id, employer.role)
        service = EmployerService(session, employer)
        vacancy = await service.create_vacancy(VacancyCreateIn(**(data | overrides)))
        await service.publish_vacancy(vacancy.id)
        assert vacancy.is_itmatch_native
        return vacancy.id


def _rules(limit=1, duration=60, **filters) -> AutoResponseRules:
    return AutoResponseRules(budget_limit=limit, budget_window_seconds=duration, **filters)


async def _preview(db, cipher, clock, actor, rules, *, version=1):
    async with _service(db, cipher, clock, actor) as service:
        preview = await service.preview(actor.user_id, rules, version)
        await service.session.commit()
        return preview


async def _enable(db, cipher, clock, actor, preview_id) -> int:
    async with _service(db, cipher, clock, actor) as service:
        result = await service.enable(actor.user_id, preview_id)
        await service.session.commit()
        return result.enqueued


async def _claim(db, cipher, clock) -> list[AutoResponseClaim]:
    async with _service(db, cipher, clock) as service:
        claims = await service.claim_due(limit=20)
        await service.session.commit()
        return claims


async def _process(db, cipher, clock, claim, *, rollback=False) -> ProcessOutcome:
    async with _service(db, cipher, clock) as service:
        result = await service.process_claim(claim.job_id, claim.claim_token)
        if rollback:
            await service.session.flush()
            await service.session.rollback()
        else:
            await service.session.commit()
        return result


async def _stats(db, cipher, clock) -> tuple[int, int, int, int]:
    async with _service(db, cipher, clock) as service:
        session = service.session
        count = await session.scalar(select(func.count()).select_from(Application))
        outbox = await session.scalar(
            select(func.count())
            .select_from(OutboxMessage)
            .where(OutboxMessage.kind == "response_received")
        )
        pending = await session.scalar(
            select(func.count())
            .select_from(AutoResponseIntent)
            .where(AutoResponseIntent.state == "pending")
        )
        spent = await session.scalar(
            select(func.count())
            .select_from(AutoResponseIntent)
            .where(AutoResponseIntent.state == "sent")
        )
        return count, outbox, pending, spent


async def _journal(db, cipher, clock, actor) -> list[Reason]:
    async with _service(db, cipher, clock, actor) as service:
        result = await service.journal(actor.user_id, size=100)
        return [item.reason for item in result.items]


async def test_native_publication_preview_and_two_of_five(db, cipher):
    clock = Clock()
    actor = await _candidate(db, cipher)
    vacancies = {await _vacancy(db) for _ in range(5)}
    preview = await _preview(
        db, cipher, clock, actor, _rules(2, specializations=["backend"], grades=["middle"])
    )
    assert {item.vacancy_id for item in preview.items if item.reason is None} == vacancies
    assert preview.data_categories == ("name", "contacts")
    assert (preview.spent, preview.reserved, preview.budget_limit) == (0, 0, 2)
    assert await _stats(db, cipher, clock) == (0, 0, 0, 0)
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 2
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 0
    assert await _stats(db, cipher, clock) == (0, 0, 2, 0)
    first, second = await asyncio.gather(*(_claim(db, cipher, clock) for _ in range(2)))
    assert len(first + second) == 2 and len({claim.job_id for claim in first + second}) == 2
    assert await asyncio.gather(
        *(_process(db, cipher, clock, claim) for claim in first + second)
    ) == [ProcessOutcome.SENT, ProcessOutcome.SENT]
    assert await _stats(db, cipher, clock) == (2, 2, 0, 2)
    reasons = await _journal(db, cipher, clock, actor)
    assert reasons.count(Reason.BUDGET_EXHAUSTED) == 3
    assert reasons.count(Reason.SENT) == 2
    async with _service(db, cipher, clock, actor) as service:
        all_items = (await service.journal(actor.user_id, size=100)).items
        first_page = await service.journal(actor.user_id, size=3)
        second_page = await service.journal(actor.user_id, first_page.next_cursor, 100)
        assert first_page.items + second_page.items == all_items
    async with _service(db, cipher, clock) as service:
        apps = (await service.session.scalars(select(Application))).all()
        assert all(app.is_itmatch_native and app.message == "" for app in apps)
        assert all(
            read_contacts(cipher, app)
            == ("Synthetic test candidate", {"email": "contact@example.test"})
            for app in apps
        )
        notices = (await service.session.scalars(select(OutboxMessage))).all()
        assert all(
            json.loads(cipher.decrypt(notice.payload_enc, outbox_payload_context(notice.id)))
            == {
                "company": "Synthetic employer",
                "title": "Synthetic native vacancy",
                "_delivery_version": PAYLOAD_VERSION,
            }
            for notice in notices
        )
        audit = await service.session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "application.responded")
        )
        assert audit == 2


@pytest.mark.parametrize("same_vacancy", [True, False])
@pytest.mark.parametrize("manual_first", [True, False])
async def test_manual_auto_race_one_open_pair(db, cipher, same_vacancy, manual_first):
    clock = Clock()
    actor = await _candidate(db, cipher)
    employer = await _employer(db)
    vacancy = await _vacancy(db, employer)
    manual_vacancy = vacancy if same_vacancy else await _vacancy(db, employer)
    exclusions = [] if same_vacancy else [manual_vacancy]
    preview = await _preview(db, cipher, clock, actor, _rules(excluded_vacancy_ids=exclusions))
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 1
    (claim,) = await _claim(db, cipher, clock)

    async with (
        asyncio.timeout(12),
        _service(db, cipher, clock, actor) as manual,
        _service(db, cipher, clock) as auto,
        db.sessionmaker() as observer,
    ):
        mp = await manual.session.scalar(text("SELECT pg_backend_pid()"))
        ap = await auto.session.scalar(text("SELECT pg_backend_pid()"))
        assert mp != ap
        writer = CandidateApplicationService(manual.session, actor, cipher)
        if manual_first:
            await CandidateProfileRepository(manual.session, actor.user_id).own_or_404(
                for_update=True
            )
            task = asyncio.create_task(auto.process_claim(claim.job_id, claim.claim_token))
            try:
                await _wait_blocked_by(observer, ap, mp)
                result = await writer.respond(manual_vacancy, ResponseIn(message=" synthetic "))
                assert result.message == "synthetic"
                assert await task == ProcessOutcome.SKIPPED
                await auto.session.commit()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        else:
            assert await auto.process_claim(claim.job_id, claim.claim_token) == ProcessOutcome.SENT
            task = asyncio.create_task(writer.respond(manual_vacancy, ResponseIn()))
            try:
                await _wait_blocked_by(observer, mp, ap)
                await auto.session.commit()
                with pytest.raises(OpenApplicationPairError):
                    await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
    assert await _stats(db, cipher, clock) == (1, 1, 0, int(not manual_first))
    if manual_first:
        assert Reason.OPEN_COMPANY_PAIR in await _journal(db, cipher, clock, actor)


@pytest.mark.parametrize("send_first", [True, False])
async def test_pause_linearizes_after_claim(db, cipher, send_first):
    clock = Clock()
    actor = await _candidate(db, cipher)
    await _vacancy(db)
    preview = await _preview(db, cipher, clock, actor, _rules())
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 1
    (claim,) = await _claim(db, cipher, clock)
    async with (
        asyncio.timeout(12),
        _service(db, cipher, clock, actor) as pause,
        _service(db, cipher, clock) as send,
        db.sessionmaker() as observer,
    ):
        ppid = await pause.session.scalar(text("SELECT pg_backend_pid()"))
        spid = await send.session.scalar(text("SELECT pg_backend_pid()"))
        if send_first:
            assert await send.process_claim(claim.job_id, claim.claim_token) == ProcessOutcome.SENT
            task = asyncio.create_task(pause.pause(actor.user_id))
            try:
                await _wait_blocked_by(observer, ppid, spid)
                await send.session.commit()
                await task
                await pause.session.commit()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        else:
            await pause.pause(actor.user_id)
            task = asyncio.create_task(send.process_claim(claim.job_id, claim.claim_token))
            try:
                await _wait_blocked_by(observer, spid, ppid)
                await pause.session.commit()
                assert await task == ProcessOutcome.SKIPPED
                await send.session.commit()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
    with pytest.raises(StaleAutoResponsePreview):
        await _enable(db, cipher, clock, actor, preview.preview_id)
    assert await _stats(db, cipher, clock) == (int(send_first), int(send_first), 0, int(send_first))


async def test_employer_invitation_can_take_foreign_key_locks_before_auto_write(db, cipher):
    clock = Clock()
    actor = await _candidate(db, cipher)
    employer = await _employer(db)
    vacancy = await _vacancy(db, employer)
    preview = await _preview(db, cipher, clock, actor, _rules())
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 1
    (claim,) = await _claim(db, cipher, clock)
    async with (
        asyncio.timeout(12),
        _service(db, cipher, clock) as auto,
        _service(db, cipher, clock, employer) as employer_session,
    ):
        assert await auto.repo.lock_user(actor.user_id)
        profile = await auto.repo.lock_profile(actor.user_id)
        assert profile is not None
        assert await auto.repo.lock_settings(profile.id)
        assert await auto.repo.lock_vacancy(vacancy)
        await EmployerApplicationService(employer_session.session, employer, cipher).invite(
            InvitationIn(
                anon_id=profile.anon_id,
                vacancy_id=vacancy,
                title="Synthetic invitation",
                description="Synthetic invitation for concurrency testing",
                grade="middle",
                work_format="remote",
                salary_min=100_000,
                salary_max=150_000,
                contact_method="example.test",
            )
        )
        assert await auto.process_claim(claim.job_id, claim.claim_token) == ProcessOutcome.SKIPPED
        await auto.session.commit()
    assert Reason.OPEN_COMPANY_PAIR in await _journal(db, cipher, clock, actor)
    assert await _stats(db, cipher, clock) == (1, 0, 0, 0)


@pytest.mark.parametrize(
    "change, expected",
    [
        ("profile", Reason.STALE_PROFILE),
        ("consent", Reason.CONSENT_REVOKED),
        ("blocked", Reason.CONSENT_REVOKED),
        ("closed", Reason.VACANCY_UNAVAILABLE),
        ("foreign", Reason.UNSUPPORTED_ORIGIN),
        ("questions", Reason.MANUAL_REQUIRED_QUESTIONS),
        ("excluded", Reason.SUPERSEDED),
        ("contacts", Reason.CONTACTS_REQUIRED),
    ],
)
async def test_final_recheck_releases_reservation(db, cipher, change, expected):
    clock = Clock()
    actor = await _candidate(db, cipher, contacts=change != "contacts")
    employer = await _employer(db)
    vacancy = await _vacancy(db, employer)
    preview = await _preview(db, cipher, clock, actor, _rules())
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 1
    (claim,) = await _claim(db, cipher, clock)
    if change == "closed":
        async with db.sessionmaker() as session:
            await set_rls_context(session, employer.user_id, employer.role)
            await EmployerService(session, employer).close_vacancy(vacancy)
    elif change == "excluded":
        replacement = await _preview(
            db, cipher, clock, actor, _rules(excluded_company_ids=[employer.company_id])
        )
        assert await _enable(db, cipher, clock, actor, replacement.preview_id) == 0
    else:
        async with _service(db, cipher, clock) as service:
            session = service.session
            if change == "profile":
                await session.execute(
                    update(CandidateProfile)
                    .where(CandidateProfile.user_id == actor.user_id)
                    .values(version=2)
                )
            elif change in {"consent", "blocked"}:
                values = {"consent_at": None} if change == "consent" else {"is_active": False}
                await session.execute(update(User).where(User.id == actor.user_id).values(**values))
            elif change == "foreign":
                await session.execute(
                    update(Vacancy).where(Vacancy.id == vacancy).values(is_itmatch_native=False)
                )
            elif change == "questions":
                session.add(
                    AutoResponseVacancyFacts(vacancy_id=vacancy, has_required_questions=True)
                )
            await session.commit()
    assert await _process(db, cipher, clock, claim) == ProcessOutcome.SKIPPED
    assert expected in await _journal(db, cipher, clock, actor)
    assert await _stats(db, cipher, clock) == (0, 0, 0, 0)
    if change == "closed":
        await _vacancy(db)
        replacement = await _preview(db, cipher, clock, actor, _rules())
        assert await _enable(db, cipher, clock, actor, replacement.preview_id) == 1


async def test_rollback_after_writer_then_takeover_and_repeat_after_commit(db, cipher):
    clock = Clock()
    actor = await _candidate(db, cipher)
    await _vacancy(db)
    preview = await _preview(db, cipher, clock, actor, _rules())
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 1
    (claim,) = await _claim(db, cipher, clock)
    assert await _process(db, cipher, clock, claim, rollback=True) == ProcessOutcome.SENT
    assert await _stats(db, cipher, clock) == (0, 0, 1, 0)
    assert not await _claim(db, cipher, clock)
    clock.now += LEASE
    assert await _process(db, cipher, clock, claim) == ProcessOutcome.LEASE_LOST
    (taken,) = await _claim(db, cipher, clock)
    assert taken.job_id == claim.job_id and taken.claim_token != claim.claim_token
    assert await _process(db, cipher, clock, claim) == ProcessOutcome.LEASE_LOST
    assert await _process(db, cipher, clock, taken) == ProcessOutcome.SENT
    assert await _process(db, cipher, clock, taken) == ProcessOutcome.SENT
    assert not await _claim(db, cipher, clock)
    assert await _stats(db, cipher, clock) == (1, 1, 0, 1)
    assert (await _journal(db, cipher, clock, actor)).count(Reason.SENT) == 1


async def test_manual_http_and_preview_exclude_unproven_origin(db, cipher, client):
    clock = Clock()
    auth = await verified_candidate(client)
    async with _service(db, cipher, clock) as service:
        profile = await service.session.scalar(
            select(CandidateProfile).where(CandidateProfile.anon_id == uuid.UUID(auth["anon_id"]))
        )
        actor = Principal(profile.user_id, UserRole.CANDIDATE)
    native = await _vacancy(db)
    unproven = await _vacancy(db)
    async with _service(db, cipher, clock) as service:
        await service.session.execute(
            update(Vacancy).where(Vacancy.id == unproven).values(is_itmatch_native=False)
        )
        await service.session.commit()
    manual = await client.post(
        f"{BOARD}/{unproven}/respond", headers=bearer(auth["token"]), json={"message": "manual"}
    )
    assert manual.status_code == 201, manual.text
    assert manual.json()["message"] == "manual"
    preview = await _preview(db, cipher, clock, actor, _rules(), version=profile.version)
    assert [item.vacancy_id for item in preview.items] == [native]
    assert (preview.spent, preview.reserved) == (0, 0)
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 1
    (claim,) = await _claim(db, cipher, clock)
    assert await _process(db, cipher, clock, claim) == ProcessOutcome.SENT
    assert await _stats(db, cipher, clock) == (2, 2, 0, 1)


async def test_manual_only_known_questions_and_unknown_language(db, cipher):
    clock = Clock()
    actor = await _candidate(db, cipher)
    employer = await _employer(db)
    unknown = await _vacancy(db, title="English words do not prove a language")
    questions = await _vacancy(db, employer)
    eligible = await _vacancy(db, employer)
    closed = await _vacancy(db, employer)
    async with _service(db, cipher, clock) as service:
        service.session.add_all(
            [
                AutoResponseVacancyFacts(
                    vacancy_id=questions, has_required_questions=True, language="en"
                ),
                AutoResponseVacancyFacts(
                    vacancy_id=eligible, has_required_questions=False, language="en"
                ),
                AutoResponseVacancyFacts(
                    vacancy_id=closed, has_required_questions=False, language="en"
                ),
            ]
        )
        await service.session.commit()
    async with _service(db, cipher, clock, employer) as service:
        assert not (await service.session.scalars(select(AutoResponseVacancyFacts))).all()
        await EmployerService(service.session, employer).close_vacancy(closed)
    async with _service(db, cipher, clock, actor) as service:
        assert set(await service.session.scalars(select(AutoResponseVacancyFacts.vacancy_id))) == {
            questions,
            eligible,
        }
    preview = await _preview(db, cipher, clock, actor, _rules(5, languages=["en"]))
    assert {item.vacancy_id: item.reason for item in preview.items} == {
        unknown: Reason.MANUAL_LANGUAGE_UNKNOWN,
        questions: Reason.MANUAL_REQUIRED_QUESTIONS,
        eligible: None,
    }
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 1
    (claim,) = await _claim(db, cipher, clock)
    assert await _process(db, cipher, clock, claim) == ProcessOutcome.SENT
    assert await _stats(db, cipher, clock) == (1, 1, 0, 1)


async def test_preview_expiry_replacement_profile_change_and_rls(db, cipher):
    clock = Clock()
    actor = await _candidate(db, cipher)
    other = await _candidate(db, cipher)
    employer = await _employer(db)
    vacancy = await _vacancy(db, employer)
    first = await _preview(db, cipher, clock, actor, _rules())
    second = await _preview(db, cipher, clock, actor, _rules(2, excluded_vacancy_ids=[vacancy]))
    with pytest.raises(StaleAutoResponsePreview):
        await _enable(db, cipher, clock, actor, first.preview_id)
    with pytest.raises(NotFoundError):
        await _enable(db, cipher, clock, other, second.preview_id)
    with pytest.raises(ForbiddenError):
        await _enable(db, cipher, clock, employer, second.preview_id)
    async with _service(db, cipher, clock, other) as service:
        assert await service.session.scalar(text("SELECT current_user")) == APP_ROLE
        assert await service.session.scalar(
            text(
                "SELECT NOT rolsuper AND NOT rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            )
        )
        assert (
            await service.session.scalar(
                text("SELECT count(*) FROM auto_response_previews WHERE id = :id"),
                {"id": second.preview_id},
            )
            == 0
        )
        with pytest.raises(ForbiddenError):
            await service.claim_due(limit=1)
        with pytest.raises(ForbiddenError):
            await service.journal(actor.user_id)
        service.session.add(
            AutoResponseVacancyFacts(vacancy_id=vacancy, has_required_questions=False)
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            await service.session.flush()
    clock.now = second.expires_at
    with pytest.raises(StaleAutoResponsePreview):
        await _enable(db, cipher, clock, actor, second.preview_id)
    third = await _preview(db, cipher, clock, actor, _rules())
    async with _service(db, cipher, clock, actor) as service:
        profile = await CandidateProfileRepository(service.session, actor.user_id).own_or_404(
            for_update=True
        )
        profile.version += 1
        await service.session.commit()
    with pytest.raises(StaleAutoResponseProfile):
        await _enable(db, cipher, clock, actor, third.preview_id)
    assert await _stats(db, cipher, clock) == (0, 0, 0, 0)


async def test_rollover_and_duration_change_keep_spend(db, cipher):
    clock = Clock()
    actor = await _candidate(db, cipher)
    await _vacancy(db)
    await _vacancy(db)
    preview = await _preview(db, cipher, clock, actor, _rules(2))
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 2
    first, second = await _claim(db, cipher, clock)
    assert await _process(db, cipher, clock, first) == ProcessOutcome.SENT
    clock.now += timedelta(seconds=59)
    (recovered,) = await _claim(db, cipher, clock)
    assert recovered.job_id == second.job_id
    clock.now += timedelta(seconds=1)
    assert await _process(db, cipher, clock, recovered) == ProcessOutcome.SENT
    async with _service(db, cipher, clock, actor) as service:
        await service.pause(actor.user_id)
        await service.session.commit()
    await _vacancy(db)
    changed = await _preview(db, cipher, clock, actor, _rules(1, duration=20))
    assert changed.window_start == preview.window_end
    assert changed.window_end == changed.window_start + timedelta(seconds=60)
    assert changed.spent == 1
    assert await _enable(db, cipher, clock, actor, changed.preview_id) == 0
    clock.now = changed.window_end
    next_window = await _preview(db, cipher, clock, actor, _rules(1, duration=20))
    assert next_window.window_start == changed.window_end
    assert next_window.window_end == changed.window_end + timedelta(seconds=20)
    assert next_window.spent == 0
    assert await _enable(db, cipher, clock, actor, next_window.preview_id) == 1
    async with _service(db, cipher, clock) as service:
        assert (
            await service.session.scalar(select(func.count()).select_from(AutoResponseSettings))
            == 1
        )
    assert await _stats(db, cipher, clock) == (2, 2, 1, 2)


@pytest.mark.parametrize("rollover_first", [True, False])
async def test_rollover_races_with_new_reservation(db, cipher, rollover_first):
    clock = Clock()
    actor = await _candidate(db, cipher)
    old = await _vacancy(db)
    preview = await _preview(db, cipher, clock, actor, _rules())
    assert await _enable(db, cipher, clock, actor, preview.preview_id) == 1
    await _vacancy(db)
    replacement = await _preview(db, cipher, clock, actor, _rules(excluded_vacancy_ids=[old]))
    clock.now = preview.window_end - timedelta(seconds=1)
    (claim,) = await _claim(db, cipher, clock)
    clock.now = preview.window_end

    async with (
        asyncio.timeout(12),
        _service(db, cipher, clock, actor) as enable,
        _service(db, cipher, clock) as process,
        db.sessionmaker() as observer,
    ):
        enable_pid = await enable.session.scalar(text("SELECT pg_backend_pid()"))
        worker_pid = await process.session.scalar(text("SELECT pg_backend_pid()"))
        if rollover_first:
            result = await process.process_claim(claim.job_id, claim.claim_token)
            assert result == ProcessOutcome.SENT
            task = asyncio.create_task(enable.enable(actor.user_id, replacement.preview_id))
            try:
                await _wait_blocked_by(observer, enable_pid, worker_pid)
                await process.session.commit()
                assert (await task).enqueued == 0
                await enable.session.commit()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        else:
            assert (await enable.enable(actor.user_id, replacement.preview_id)).enqueued == 1
            task = asyncio.create_task(process.process_claim(claim.job_id, claim.claim_token))
            try:
                await _wait_blocked_by(observer, worker_pid, enable_pid)
                await enable.session.commit()
                assert await task == ProcessOutcome.SKIPPED
                await process.session.commit()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    if rollover_first:
        assert Reason.BUDGET_EXHAUSTED in await _journal(db, cipher, clock, actor)
    else:
        (new_claim,) = await _claim(db, cipher, clock)
        assert new_claim.job_id != claim.job_id
        assert await _process(db, cipher, clock, new_claim) == ProcessOutcome.SENT
    assert await _stats(db, cipher, clock) == (1, 1, 0, 1)
