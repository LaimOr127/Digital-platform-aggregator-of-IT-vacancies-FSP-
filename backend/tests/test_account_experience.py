import asyncio
import json
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import pytest
from httpx import AsyncClient
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import String, func, insert, select, table, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.errors import ForbiddenError, NotFoundError
from app.db.session import SYSTEM_ROLE, Database, set_rls_context
from app.models import (
    AccountOnboarding,
    AccountPreferences,
    Application,
    CandidateProfile,
    CompanyMember,
    EmployerCompany,
    Interview,
    SectionView,
    User,
    Vacancy,
)
from app.models.account_experience import AccountOnboardingEvent
from app.models.enums import (
    ApplicationDirection,
    ApplicationStatus,
    CompanyStatus,
    Grade,
    InterviewFormat,
    MemberRole,
    UserRole,
    VacancyStatus,
    WorkFormat,
)
from app.schemas.account_experience import (
    OnboardingOut,
    OnboardingPatch,
    PreferencesInitialize,
    PreferencesInitializePatch,
    PreferencesPatch,
)
from app.services.access import Principal
from app.services.account_experience import (
    AccountExperienceService,
    RecipientPreferences,
    read_recipient_preferences,
)
from app.services.updates import SeenMarks
from tests.conftest import POSTGRES_URL
from tests.helpers import bearer, create_vacancy


@asynccontextmanager
async def _session(db: Database, principal: Principal):
    async with db.sessionmaker() as session:
        await set_rls_context(session, principal.user_id, principal.role)
        yield session


async def _user(session: AsyncSession, label: str, role: UserRole) -> Principal:
    user = User(email=f"{label}@example.test", password_hash="synthetic", role=role)
    session.add(user)
    await session.flush()
    return Principal(user_id=user.id, role=role)


@dataclass(frozen=True)
class World:
    candidate: Principal
    other_candidate: Principal
    employer: Principal
    colleague: Principal
    other_employer: Principal
    vacancy_id: uuid.UUID
    response_id: uuid.UUID
    invitation_id: uuid.UUID


async def _seed_world(db: Database, *, legacy_profiles: bool = False) -> World:
    now = datetime.now(UTC)
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        candidate = await _user(session, "candidate", UserRole.CANDIDATE)
        other_candidate = await _user(session, "other-candidate", UserRole.CANDIDATE)
        employer = await _user(session, "employer", UserRole.EMPLOYER)
        colleague = await _user(session, "colleague", UserRole.EMPLOYER)
        other_employer = await _user(session, "other-employer", UserRole.EMPLOYER)
        company = EmployerCompany(name="Synthetic A", status=CompanyStatus.APPROVED)
        other_company = EmployerCompany(name="Synthetic B", status=CompanyStatus.APPROVED)
        profile = CandidateProfile(
            id=uuid.uuid4(), user_id=candidate.user_id, title=" Developer ", grade=Grade.MIDDLE
        )
        other_profile = CandidateProfile(
            id=uuid.uuid4(), user_id=other_candidate.user_id, title=" \t\n", grade=Grade.MIDDLE
        )
        if legacy_profiles:
            # Profiles before 0030 have no version or import provenance columns.
            await session.execute(
                text("""
                    INSERT INTO candidate_profiles
                        (id, user_id, anon_id, title, grade, verification_tier, is_hidden)
                    VALUES (:id, :user_id, :anon_id, :title, 'middle', 'self_declared', false)
                """),
                [
                    dict(id=p.id, user_id=p.user_id, anon_id=uuid.uuid4(), title=p.title)
                    for p in (profile, other_profile)
                ],
            )
        else:
            session.add_all([profile, other_profile])
        session.add_all([company, other_company])
        await session.flush()
        employer = Principal(employer.user_id, employer.role, company_id=company.id)
        colleague = Principal(colleague.user_id, colleague.role, company_id=company.id)
        other_employer = Principal(
            other_employer.user_id, other_employer.role, company_id=other_company.id
        )
        session.add_all(
            CompanyMember(company_id=actor.company_id, user_id=actor.user_id, role=MemberRole.OWNER)
            for actor in (employer, colleague, other_employer)
        )
        vacancy_id = uuid.uuid4()
        # Core omits newer nullable columns when the migration test seeds an older schema.
        await session.execute(
            insert(Vacancy.__table__).values(
                id=vacancy_id,
                company_id=company.id,
                created_by=employer.user_id,
                title="Developer",
                grade=Grade.MIDDLE,
                work_format=WorkFormat.REMOTE,
                salary_min=100,
                salary_max=200,
                status=VacancyStatus.CLOSED,
                expires_at=now,
            )
        )
        response = Application(
            direction=ApplicationDirection.RESPONSE,
            company_id=company.id,
            profile_id=profile.id,
            vacancy_id=vacancy_id,
            created_by=candidate.user_id,
            status=ApplicationStatus.ACCEPTED,
            responded_at=now,
            company_name=company.name,
            title="Developer",
            grade=Grade.MIDDLE,
            work_format=WorkFormat.REMOTE,
            salary_min=100,
            salary_max=200,
            expires_at=now,
        )
        invitation = Application(
            direction=ApplicationDirection.INVITATION,
            company_id=other_company.id,
            profile_id=other_profile.id,
            created_by=other_employer.user_id,
            status=ApplicationStatus.ACCEPTED,
            responded_at=now,
            company_name=other_company.name,
            title="Synthetic invitation",
            grade=Grade.MIDDLE,
            work_format=WorkFormat.REMOTE,
            salary_min=100,
            salary_max=200,
            expires_at=now,
        )
        session.add_all([response, invitation])
        await session.flush()
        for actor, target, application, slots in (
            (employer, profile, response, [now.isoformat()]),
            (other_employer, other_profile, invitation, []),
        ):
            session.add(
                Interview(
                    company_id=actor.company_id,
                    profile_id=target.id,
                    created_by=actor.user_id,
                    vacancy_id=application.vacancy_id,
                    application_id=application.id,
                    company_name=application.company_name,
                    vacancy_title=application.title,
                    slots=slots,
                    format=InterviewFormat.ONLINE,
                    location="Synthetic room",
                    interviewer="Synthetic interviewer",
                    expires_at=now,
                )
            )
        await session.commit()
    return World(
        candidate,
        other_candidate,
        employer,
        colleague,
        other_employer,
        vacancy_id,
        response.id,
        invitation.id,
    )


def _done(progress: OnboardingOut) -> set[str]:
    return {step.id for step in progress.steps if step.completed}


async def test_preferences_initialize_and_manual_patch(db: Database):
    async with db.sessionmaker() as setup:
        account = await _user(setup, "prefs", UserRole.CANDIDATE)
        await setup.commit()
    async with _session(db, account) as session:
        service = AccountExperienceService(session, account)
        default = await service.get_preferences()
        assert default.model_dump() == {
            "locale": None,
            "country": None,
            "currency": "RUB",
            "timezone": "UTC",
        }
        assert await service.patch_preferences(PreferencesPatch()) == default
        assert (
            await service.patch_preferences(
                PreferencesInitializePatch(initialize=PreferencesInitialize())
            )
            == default
        )
        assert await session.get(AccountPreferences, account.user_id) is None

        await service.patch_preferences(PreferencesPatch(country="US", currency="JPY"))
        await service.patch_preferences(
            PreferencesInitializePatch(initialize=PreferencesInitialize(timezone="UTC"))
        )
        prefs = await service.patch_preferences(
            PreferencesInitializePatch(
                initialize=PreferencesInitialize(locale="ru", timezone="Asia/Tokyo")
            )
        )
        assert prefs.model_dump() == {
            "locale": "ru",
            "country": "US",
            "currency": "JPY",
            "timezone": "UTC",
        }
        await service.patch_preferences(
            PreferencesPatch(locale=None, country=None, timezone="Europe/Paris")
        )
        prefs = await service.patch_preferences(
            PreferencesInitializePatch(
                initialize=PreferencesInitialize(locale="en", timezone="UTC")
            )
        )
        assert prefs.model_dump() == {
            "locale": None,
            "country": None,
            "currency": "JPY",
            "timezone": "Europe/Paris",
        }


async def test_onboarding_domain_records_and_idempotent_ui_mark(db: Database):
    world = await _seed_world(db)
    async with _session(db, world.candidate) as session:
        service = AccountExperienceService(session, world.candidate)
        progress = await service.get_onboarding()
        assert progress.status == "active"
        assert _done(progress) == {"profile_filled", "application_sent", "application_answered"}
        assert await session.get(AccountOnboarding, (world.candidate.user_id, "candidate")) is None
        first_skip = await service.patch_onboarding(OnboardingPatch(action="skip"))
        assert first_skip.status == "skipped"
        assert await service.patch_onboarding(OnboardingPatch(action="skip")) == first_skip
        assert await service.patch_onboarding(OnboardingPatch(action="resume")) == progress
        assert await service.patch_onboarding(OnboardingPatch(action="resume")) == progress

        marks = SeenMarks(session, world.candidate.user_id)
        await marks.mark("applications")
        assert await service.get_onboarding() == progress
        await marks.mark("vacancies")
        historical = await service.get_onboarding()
        await marks.mark("vacancies")
        assert await service.get_onboarding() == historical
        assert historical.status == "active"
        assert _done(historical) == _done(progress) | {"vacancies_opened"}
        assert historical.steps[-1].id == "application_answer_opened"
        assert not historical.steps[-1].completed
        marks_count = (
            select(func.count()).select_from(SectionView).where(SectionView.section == "vacancies")
        )
        assert await session.scalar(marks_count) == 1
        assert await service.patch_onboarding(OnboardingPatch(action="skip")) == (
            historical.model_copy(update={"status": "skipped"})
        )
        completed = await _record_onboarding(
            service, "application_answer_opened", world.response_id
        )
        assert completed.status == "completed"
        assert _done(completed) == _done(historical) | {"application_answer_opened"}
        assert (
            await _record_onboarding(service, "application_answer_opened", world.response_id)
            == completed
        )
        assert await service.patch_onboarding(OnboardingPatch(action="skip")) == completed

    async with _session(db, world.other_candidate) as session:
        assert (
            _done(await AccountExperienceService(session, world.other_candidate).get_onboarding())
            == set()
        )
    async with _session(db, world.employer) as session:
        service = AccountExperienceService(session, world.employer)
        await session.execute(
            update(Vacancy)
            .where(Vacancy.created_by == world.employer.user_id)
            .values(published_by=world.employer.user_id)
        )
        await SeenMarks(session, world.employer.user_id).mark("applications")
        historical = await service.get_onboarding()
        assert historical.status == "active"
        assert "vacancy_link_copied" not in _done(historical)
        with pytest.raises(NotFoundError):
            await _record_onboarding(service, "vacancy_link_copied", world.vacancy_id)
        await session.execute(
            update(Vacancy)
            .where(Vacancy.id == world.vacancy_id)
            .values(status=VacancyStatus.ACTIVE, expires_at=datetime.now(UTC) + timedelta(days=1))
        )
        await session.commit()
        completed = await _record_onboarding(service, "vacancy_link_copied", world.vacancy_id)
        assert completed.status == "completed"
        assert _done(completed) == _done(historical) | {"vacancy_link_copied"}
    async with _session(db, world.colleague) as session:
        service = AccountExperienceService(session, world.colleague)
        assert _done(await service.get_onboarding()) == {
            "application_received",
            "application_answered",
        }
    async with _session(db, world.other_employer) as session:
        assert (
            _done(await AccountExperienceService(session, world.other_employer).get_onboarding())
            == set()
        )

    with pytest.raises(ValidationError):
        OnboardingPatch.model_validate(
            {"action": "skip", "steps": [{"id": "vacancy_published", "completed": True}]}
        )
    with pytest.raises(ValidationError):
        OnboardingPatch.model_validate({"action": "application_sent"})


async def _record_onboarding(
    service: AccountExperienceService, action: str, source_id: uuid.UUID
) -> OnboardingOut:
    from app.schemas.account_experience import OnboardingEventIn

    event = TypeAdapter(OnboardingEventIn).validate_python(
        {"action": action, "source_id": source_id}
    )
    return await service.record_onboarding_event(event)


async def test_answer_confirmation_requires_an_answer_to_the_candidates_own_response(db: Database):
    world = await _seed_world(db)
    async with _session(db, world.other_candidate) as session:
        service = AccountExperienceService(session, world.other_candidate)
        for source_id in (world.invitation_id, world.response_id, uuid.uuid4()):
            with pytest.raises(NotFoundError):
                await _record_onboarding(service, "application_answer_opened", source_id)

    async with _session(db, world.candidate) as session:
        service = AccountExperienceService(session, world.candidate)
        response = update(Application).where(Application.id == world.response_id)
        for status, responded_at in (
            (ApplicationStatus.ACCEPTED, None),
            (ApplicationStatus.VIEWED, datetime.now(UTC)),
        ):
            await session.execute(response.values(status=status, responded_at=responded_at))
            await session.commit()
            with pytest.raises(NotFoundError):
                await _record_onboarding(service, "application_answer_opened", world.response_id)
        assert await session.scalar(select(func.count()).select_from(AccountOnboardingEvent)) == 0

        await session.execute(
            response.values(status=ApplicationStatus.DECLINED, responded_at=datetime.now(UTC))
        )
        await session.commit()
        assert "application_answer_opened" in _done(
            await _record_onboarding(service, "application_answer_opened", world.response_id)
        )


async def test_copy_confirmation_requires_a_public_vacancy_and_current_membership(db: Database):
    world = await _seed_world(db)
    future = datetime.now(UTC) + timedelta(days=1)
    async with _session(db, world.employer) as session:
        service = AccountExperienceService(session, world.employer)
        vacancy = update(Vacancy).where(Vacancy.id == world.vacancy_id)
        for status, expiration in (
            (VacancyStatus.DRAFT, future),
            (VacancyStatus.BLOCKED, future),
            (VacancyStatus.ACTIVE, datetime.now(UTC) - timedelta(days=1)),
        ):
            await session.execute(vacancy.values(status=status, expires_at=expiration))
            await session.commit()
            with pytest.raises(NotFoundError):
                await _record_onboarding(service, "vacancy_link_copied", world.vacancy_id)
        await session.execute(vacancy.values(status=VacancyStatus.ACTIVE, expires_at=future))
        company = update(EmployerCompany).where(EmployerCompany.id == world.employer.company_id)
        await session.execute(company.values(status=CompanyStatus.BLOCKED))
        await session.commit()
        with pytest.raises(NotFoundError):
            await _record_onboarding(service, "vacancy_link_copied", world.vacancy_id)
        await session.execute(company.values(status=CompanyStatus.APPROVED))
        await session.commit()

    async with _session(db, world.other_employer) as session:
        service = AccountExperienceService(session, world.other_employer)
        with pytest.raises(NotFoundError):
            await _record_onboarding(service, "vacancy_link_copied", world.vacancy_id)
        with pytest.raises(ForbiddenError):
            await _record_onboarding(service, "application_answer_opened", world.response_id)

    async with _session(db, world.colleague) as session:
        service = AccountExperienceService(session, world.colleague)
        copied = await _record_onboarding(service, "vacancy_link_copied", world.vacancy_id)
        assert "vacancy_link_copied" in _done(copied)
        assert await _record_onboarding(service, "vacancy_link_copied", world.vacancy_id) == copied
    async with _session(db, world.employer) as session:
        service = AccountExperienceService(session, world.employer)
        assert "vacancy_link_copied" not in _done(await service.get_onboarding())

    new_company_id = world.other_employer.company_id
    async with _session(db, world.colleague) as session:
        await session.execute(
            update(CompanyMember)
            .where(CompanyMember.user_id == world.colleague.user_id)
            .values(company_id=new_company_id)
        )
        await session.commit()
        with pytest.raises(ForbiddenError):
            await _record_onboarding(
                AccountExperienceService(session, world.colleague),
                "vacancy_link_copied",
                world.vacancy_id,
            )
    moved = Principal(world.colleague.user_id, UserRole.EMPLOYER, company_id=new_company_id)
    async with _session(db, moved) as session:
        assert "vacancy_link_copied" not in _done(
            await AccountExperienceService(session, moved).get_onboarding()
        )


async def _publish_onboarding_vacancy(db: Database, world: World) -> None:
    async with _session(db, world.employer) as session:
        await session.execute(
            update(Vacancy)
            .where(Vacancy.id == world.vacancy_id)
            .values(status=VacancyStatus.ACTIVE, expires_at=datetime.now(UTC) + timedelta(days=1))
        )
        await session.commit()


async def _wait_for_db_lock(observer: AsyncSession, waiting_pid: int, blocking_pid: int) -> None:
    async with asyncio.timeout(5):
        while blocking_pid not in await observer.scalar(
            text("SELECT pg_blocking_pids(:pid)"), {"pid": waiting_pid}
        ):
            await asyncio.sleep(0.01)


@pytest.mark.skipif(not POSTGRES_URL, reason="requires concurrent PostgreSQL writers")
@pytest.mark.parametrize("action", ["vacancy_link_copied", "application_answer_opened"])
async def test_concurrent_onboarding_confirmations_keep_one_fact(
    db: Database, monkeypatch: pytest.MonkeyPatch, action: str
):
    world = await _seed_world(db)
    if action == "vacancy_link_copied":
        await _publish_onboarding_vacancy(db, world)
        actor, source_id = world.employer, world.vacancy_id
    else:
        actor, source_id = world.candidate, world.response_id

    async with (
        _session(db, actor) as first,
        _session(db, actor) as second,
        _session(db, actor) as observer,
    ):
        first_pid = await first.scalar(text("SELECT pg_backend_pid()"))
        second_pid = await second.scalar(text("SELECT pg_backend_pid()"))
        first_ready, release = asyncio.Event(), asyncio.Event()
        original_commit = first.commit

        async def commit_when_released() -> None:
            first_ready.set()
            await release.wait()
            await original_commit()

        monkeypatch.setattr(first, "commit", commit_when_released)
        async with asyncio.TaskGroup() as tasks:
            initial = tasks.create_task(
                _record_onboarding(AccountExperienceService(first, actor), action, source_id)
            )
            try:
                await asyncio.wait_for(first_ready.wait(), timeout=5)
                repeated = tasks.create_task(
                    _record_onboarding(AccountExperienceService(second, actor), action, source_id)
                )
                await _wait_for_db_lock(observer, second_pid, first_pid)
            finally:
                release.set()

        assert initial.result() == repeated.result()
        assert action in _done(initial.result())
        assert await observer.scalar(select(func.count()).select_from(AccountOnboardingEvent)) == 1


@pytest.mark.skipif(not POSTGRES_URL, reason="requires PostgreSQL row locks")
@pytest.mark.parametrize("action", ["vacancy_link_copied", "application_answer_opened"])
async def test_onboarding_confirmation_uses_source_after_waiting_for_concurrent_edit(
    db: Database, action: str
):
    world = await _seed_world(db)
    if action == "vacancy_link_copied":
        await _publish_onboarding_vacancy(db, world)
        actor, source_id = world.employer, world.vacancy_id
        invalidate = (
            update(Vacancy).where(Vacancy.id == source_id).values(status=VacancyStatus.CLOSED)
        )
    else:
        actor, source_id = world.candidate, world.response_id
        invalidate = (
            update(Application).where(Application.id == source_id).values(responded_at=None)
        )

    async with (
        _session(db, actor) as writer,
        _session(db, actor) as recorder,
        _session(db, actor) as observer,
    ):
        writer_pid = await writer.scalar(text("SELECT pg_backend_pid()"))
        recorder_pid = await recorder.scalar(text("SELECT pg_backend_pid()"))
        await writer.execute(invalidate)

        async def record() -> None:
            with pytest.raises(NotFoundError):
                await _record_onboarding(
                    AccountExperienceService(recorder, actor), action, source_id
                )

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(record())
            try:
                await _wait_for_db_lock(observer, recorder_pid, writer_pid)
            finally:
                await writer.commit()
        assert await observer.scalar(select(func.count()).select_from(AccountOnboardingEvent)) == 0


@pytest.mark.skipif(not POSTGRES_URL, reason="requires PostgreSQL row locks")
async def test_onboarding_holds_validated_vacancy_until_confirmation_commits(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    world = await _seed_world(db)
    await _publish_onboarding_vacancy(db, world)
    actor = world.employer
    async with (
        _session(db, actor) as recorder,
        _session(db, actor) as writer,
        _session(db, actor) as observer,
    ):
        recorder_pid = await recorder.scalar(text("SELECT pg_backend_pid()"))
        writer_pid = await writer.scalar(text("SELECT pg_backend_pid()"))
        source_checked, release = asyncio.Event(), asyncio.Event()
        original_execute = recorder.execute

        async def hold_before_insert(statement, *args, **kwargs):
            if statement.is_insert:
                source_checked.set()
                await release.wait()
            return await original_execute(statement, *args, **kwargs)

        async def close_vacancy() -> None:
            await writer.execute(
                update(Vacancy)
                .where(Vacancy.id == world.vacancy_id)
                .values(status=VacancyStatus.CLOSED)
            )
            await writer.commit()

        monkeypatch.setattr(recorder, "execute", hold_before_insert)
        async with asyncio.TaskGroup() as tasks:
            confirmed = tasks.create_task(
                _record_onboarding(
                    AccountExperienceService(recorder, actor),
                    "vacancy_link_copied",
                    world.vacancy_id,
                )
            )
            try:
                await asyncio.wait_for(source_checked.wait(), timeout=5)
                tasks.create_task(close_vacancy())
                await _wait_for_db_lock(observer, writer_pid, recorder_pid)
                assert await observer.scalar(select(AccountOnboardingEvent.id)) is None
            finally:
                release.set()

        assert "vacancy_link_copied" in _done(confirmed.result())
        assert await observer.scalar(
            select(Vacancy.status).where(Vacancy.id == world.vacancy_id)
        ) == (VacancyStatus.CLOSED)


@pytest.mark.skipif(not POSTGRES_URL, reason="requires PostgreSQL RLS")
async def test_onboarding_event_rls_limits_account_role_and_current_company(db: Database):
    world = await _seed_world(db)
    await _publish_onboarding_vacancy(db, world)
    for actor, action, source_id in (
        (world.candidate, "application_answer_opened", world.response_id),
        (world.employer, "vacancy_link_copied", world.vacancy_id),
    ):
        async with _session(db, actor) as session:
            assert (
                await session.scalar(
                    text(
                        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
                    )
                )
                is False
            )
            await _record_onboarding(AccountExperienceService(session, actor), action, source_id)
            assert list(await session.scalars(select(AccountOnboardingEvent.action))) == [action]

    wrong_role = Principal(world.employer.user_id, UserRole.CANDIDATE)
    admin_context = Principal(world.employer.user_id, UserRole.ADMIN, is_superadmin=True)
    for restricted in (
        world.other_candidate,
        world.colleague,
        world.other_employer,
        wrong_role,
        admin_context,
    ):
        async with _session(db, restricted) as session:
            assert list(await session.scalars(select(AccountOnboardingEvent.id))) == []

    async with _session(db, world.employer) as session:
        copy = insert(AccountOnboardingEvent).values(action="vacancy_link_copied")
        for user_id, company_id in (
            (world.colleague.user_id, world.employer.company_id),
            (world.employer.user_id, world.other_employer.company_id),
        ):
            with pytest.raises(DBAPIError) as denied:
                await session.execute(copy.values(user_id=user_id, company_id=company_id))
            assert denied.value.orig.sqlstate == "42501"
            await session.rollback()
        await session.execute(
            update(CompanyMember)
            .where(CompanyMember.user_id == world.employer.user_id)
            .values(company_id=world.other_employer.company_id)
        )
        await session.commit()
        assert list(await session.scalars(select(AccountOnboardingEvent.id))) == []

    async with _session(db, wrong_role) as session:
        with pytest.raises(DBAPIError) as denied:
            await session.execute(
                copy.values(
                    user_id=world.employer.user_id, company_id=world.other_employer.company_id
                )
            )
        assert denied.value.orig.sqlstate == "42501"


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.EMPLOYER])
async def test_onboarding_requires_candidate_or_employer_member(db: Database, role: UserRole):
    async with db.sessionmaker() as setup:
        account = await _user(setup, "no-onboarding", role)
        await setup.commit()
    async with _session(db, account) as session:
        service = AccountExperienceService(session, account)
        with pytest.raises(ForbiddenError):
            await service.get_onboarding()
        with pytest.raises(ForbiddenError):
            await service.patch_onboarding(OnboardingPatch(action="resume"))
        for action in ("vacancy_link_copied", "application_answer_opened"):
            with pytest.raises(ForbiddenError):
                await _record_onboarding(service, action, uuid.uuid4())
        assert (await service.patch_preferences(PreferencesPatch(currency="EUR"))).currency == "EUR"


async def test_onboarding_state_is_per_role(db: Database):
    async with db.sessionmaker() as setup:
        await set_rls_context(setup, None, SYSTEM_ROLE)
        candidate = await _user(setup, "role-change", UserRole.CANDIDATE)
        company = EmployerCompany(name="Synthetic role change")
        setup.add(company)
        await setup.commit()

    async with _session(db, candidate) as session:
        service = AccountExperienceService(session, candidate)
        await service.patch_preferences(PreferencesPatch(currency="EUR"))
        await service.patch_onboarding(OnboardingPatch(action="skip"))

    async with db.sessionmaker() as setup:
        await set_rls_context(setup, None, SYSTEM_ROLE)
        await setup.execute(
            update(User).where(User.id == candidate.user_id).values(role=UserRole.EMPLOYER)
        )
        setup.add(
            CompanyMember(company_id=company.id, user_id=candidate.user_id, role=MemberRole.OWNER)
        )
        await setup.commit()

    employer = Principal(candidate.user_id, UserRole.EMPLOYER, company_id=company.id)
    async with _session(db, employer) as session:
        service = AccountExperienceService(session, employer)
        assert (await service.get_preferences()).currency == "EUR"
        assert (await service.get_onboarding()).status == "active"
        if db.engine.dialect.name == "postgresql":
            assert await session.get(AccountOnboarding, (employer.user_id, "candidate")) is None


@pytest.mark.skipif(not POSTGRES_URL, reason="requires PostgreSQL RLS")
async def test_recipient_reader_and_account_rls(db: Database):
    async with db.sessionmaker() as setup:
        owner = await _user(setup, "prefs-owner", UserRole.CANDIDATE)
        intruder = await _user(setup, "prefs-intruder", UserRole.CANDIDATE)
        admin = await _user(setup, "prefs-admin", UserRole.ADMIN)
        await setup.commit()

    async with _session(db, owner) as session:
        service = AccountExperienceService(session, owner)
        await service.patch_preferences(PreferencesPatch(locale="en", timezone="Asia/Tokyo"))
        await service.patch_onboarding(OnboardingPatch(action="skip"))
        assert await session.get(AccountPreferences, owner.user_id) is not None

    for actor in (intruder, admin):
        async with _session(db, actor) as session:
            assert await session.get(AccountOnboarding, (owner.user_id, "candidate")) is None
            assert await session.get(AccountPreferences, owner.user_id) is None
            assert await read_recipient_preferences(session, [owner.user_id]) == {
                owner.user_id: RecipientPreferences()
            }
            changed = await session.execute(
                update(AccountPreferences)
                .where(AccountPreferences.user_id == owner.user_id)
                .values(timezone="UTC")
                .returning(AccountPreferences.user_id)
            )
            assert changed.first() is None

    async with db.sessionmaker() as worker:
        assert await read_recipient_preferences(worker, []) == {}
        assert not worker.in_transaction()
        assert await worker.get(AccountPreferences, owner.user_id) is None
        await set_rls_context(worker, None, SYSTEM_ROLE)
        transaction = worker.get_transaction()
        missing = uuid.uuid4()
        assert await read_recipient_preferences(
            worker, [owner.user_id, intruder.user_id, missing]
        ) == {
            owner.user_id: RecipientPreferences("en", "Asia/Tokyo"),
            intruder.user_id: RecipientPreferences(),
            missing: RecipientPreferences(),
        }
        assert worker.get_transaction() is transaction
        assert await worker.scalar(text("SELECT current_setting('app.role')")) == SYSTEM_ROLE
        assert await worker.get(AccountOnboarding, (owner.user_id, "candidate")) is None
        changed = await worker.execute(
            update(AccountPreferences).values(timezone="UTC").returning(AccountPreferences.user_id)
        )
        assert changed.first() is None
        worker.add(AccountPreferences(user_id=intruder.user_id))
        with pytest.raises(DBAPIError) as error:
            await worker.flush()
        assert error.value.orig.sqlstate == "42501"
        await worker.rollback()


class ConcurrentPatch(NamedTuple):
    first: PreferencesPatch | PreferencesInitializePatch
    second: PreferencesPatch | PreferencesInitializePatch
    locale: str | None
    timezone: str


_INITIAL = PreferencesInitializePatch(
    initialize=PreferencesInitialize(locale="en", timezone="Asia/Tokyo")
)
_MANUAL = PreferencesPatch(locale=None, timezone="Europe/Paris")


@pytest.mark.skipif(not POSTGRES_URL, reason="requires concurrent PostgreSQL writers")
@pytest.mark.parametrize(
    "case",
    [
        ConcurrentPatch(
            PreferencesPatch(locale="en"),
            PreferencesPatch(timezone="Asia/Tokyo"),
            "en",
            "Asia/Tokyo",
        ),
        ConcurrentPatch(_MANUAL, _INITIAL, None, "Europe/Paris"),
        ConcurrentPatch(_INITIAL, _MANUAL, None, "Europe/Paris"),
        ConcurrentPatch(
            PreferencesInitializePatch(initialize=PreferencesInitialize(locale="ru")),
            _INITIAL,
            "ru",
            "Asia/Tokyo",
        ),
    ],
    ids=[
        "manual-disjoint-first-write",
        "manual-before-initialize",
        "initialize-before-manual",
        "initialize-per-field",
    ],
)
async def test_concurrent_preference_patches(
    db: Database, monkeypatch: pytest.MonkeyPatch, case: ConcurrentPatch
):
    async with db.sessionmaker() as setup:
        account = await _user(setup, "concurrent-patches", UserRole.CANDIDATE)
        await setup.commit()

    if not (isinstance(case.first, PreferencesPatch) and isinstance(case.second, PreferencesPatch)):
        async with _session(db, account) as setup:
            await AccountExperienceService(setup, account).patch_preferences(
                PreferencesPatch(country="JP", currency="EUR")
            )
        country, currency = "JP", "EUR"
    else:
        country, currency = None, "RUB"

    async with (
        _session(db, account) as first,
        _session(db, account) as second,
        _session(db, account) as observer,
    ):
        first_pid = await first.scalar(text("SELECT pg_backend_pid()"))
        second_pid = await second.scalar(text("SELECT pg_backend_pid()"))
        first_ready, release = asyncio.Event(), asyncio.Event()
        original_commit = first.commit

        async def commit_when_released() -> None:
            first_ready.set()
            await release.wait()
            await original_commit()

        monkeypatch.setattr(first, "commit", commit_when_released)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(
                AccountExperienceService(first, account).patch_preferences(case.first)
            )
            try:
                await asyncio.wait_for(first_ready.wait(), timeout=5)
                tasks.create_task(
                    AccountExperienceService(second, account).patch_preferences(case.second)
                )
                async with asyncio.timeout(5):
                    while first_pid not in await observer.scalar(
                        text("SELECT pg_blocking_pids(:pid)"), {"pid": second_pid}
                    ):
                        await asyncio.sleep(0.01)
            finally:
                release.set()

        final = await AccountExperienceService(observer, account).get_preferences()
        assert final.model_dump() == {
            "locale": case.locale,
            "timezone": case.timezone,
            "country": country,
            "currency": currency,
        }


async def _migrate(db: Database, operation: str, revision: str) -> None:
    assert POSTGRES_URL is not None
    await db.engine.dispose()
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", operation, revision],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "DATABASE_URL_OVERRIDE": POSTGRES_URL},
        check=True,
    )


@pytest.mark.skipif(not POSTGRES_URL, reason="requires PostgreSQL migrations")
async def test_onboarding_event_migration_round_trip_preserves_history(db: Database):
    assert POSTGRES_URL
    owner = create_async_engine(POSTGRES_URL)
    history_tables = (
        User.__table__,
        CandidateProfile.__table__,
        EmployerCompany.__table__,
        CompanyMember.__table__,
        Vacancy.__table__,
        Application.__table__,
        Interview.__table__,
        SectionView.__table__,
        AccountPreferences.__table__,
        AccountOnboarding.__table__,
        table("profile_import_batches"),
        table("external_identities"),
    )

    async def historical_rows() -> dict[str, list[str]]:
        async with owner.connect() as connection:
            snapshot = {}
            for history in history_tables:
                rows = await connection.scalars(
                    select(func.to_jsonb(history.table_valued()).cast(String))
                )
                snapshot[history.name] = sorted(rows)
            return snapshot

    try:
        await _migrate(db, "downgrade", "0031")
        world = await _seed_world(db)
        await _publish_onboarding_vacancy(db, world)
        async with owner.begin() as connection:
            linked_user = {"user_id": world.candidate.user_id}
            await connection.execute(
                text("""
                INSERT INTO external_identities (id, user_id, provider, issuer, subject, linked_at)
                VALUES (:id, :user_id, 'synthetic', 'https://issuer.example.test', 'subject', now())
            """),
                {"id": uuid.uuid4(), **linked_user},
            )
            await connection.execute(
                text("""
                INSERT INTO profile_import_batches (id, profile_id)
                SELECT :id, id FROM candidate_profiles WHERE user_id = :user_id
            """),
                {"id": uuid.uuid4(), **linked_user},
            )
        async with _session(db, world.employer) as session:
            await session.execute(
                update(Vacancy)
                .where(Vacancy.id == world.vacancy_id)
                .values(published_by=world.employer.user_id)
            )
            await SeenMarks(session, world.employer.user_id).mark("applications")
        async with _session(db, world.candidate) as session:
            await SeenMarks(session, world.candidate.user_id).mark("vacancies")
            session.add(
                AccountOnboarding(user_id=world.candidate.user_id, role="candidate", skipped=True)
            )
            await AccountExperienceService(session, world.candidate).patch_preferences(
                PreferencesPatch(locale="en")
            )
        before = await historical_rows()
        assert all(before.values())

        await _migrate(db, "upgrade", "0032")
        assert await historical_rows() == before
        async with owner.connect() as connection:
            assert list(await connection.scalars(select(AccountOnboardingEvent.id))) == []

        for actor, action, source_id, status in (
            (world.candidate, "application_answer_opened", world.response_id, "skipped"),
            (world.employer, "vacancy_link_copied", world.vacancy_id, "active"),
        ):
            async with _session(db, actor) as session:
                service = AccountExperienceService(session, actor)
                historical = await service.get_onboarding()
                assert historical.status == status
                assert {step.id for step in historical.steps if not step.completed} == {action}
                assert (await _record_onboarding(service, action, source_id)).status == "completed"
        assert await historical_rows() == before
        async with owner.connect() as connection:
            event = AccountOnboardingEvent.__table__
            rows = [
                json.loads(row)
                for row in await connection.scalars(
                    select(func.to_jsonb(event.table_valued()).cast(String))
                )
            ]
            assert len(rows) == 2
            assert all(set(row) == {"id", "user_id", "action", "company_id"} for row in rows)
            assert {(row["user_id"], row["action"], row["company_id"]) for row in rows} == {
                (str(world.candidate.user_id), "application_answer_opened", None),
                (
                    str(world.employer.user_id),
                    "vacancy_link_copied",
                    str(world.employer.company_id),
                ),
            }

        await _migrate(db, "downgrade", "0031")
        assert await historical_rows() == before
        async with owner.connect() as connection:
            assert (
                await connection.scalar(text("SELECT to_regclass('account_onboarding_events')"))
                is None
            )
        await _migrate(db, "upgrade", "0032")
        assert await historical_rows() == before
        async with owner.connect() as connection:
            assert list(await connection.scalars(select(AccountOnboardingEvent.id))) == []
    finally:
        await _migrate(db, "upgrade", "head")
        await owner.dispose()


@pytest.mark.skipif(not POSTGRES_URL, reason="requires PostgreSQL migrations")
async def test_account_experience_migration_round_trip_preserves_previous_rows(db: Database):
    assert POSTGRES_URL is not None
    owner = create_async_engine(POSTGRES_URL)

    async def historical_rows() -> dict[str, list[str]]:
        async with owner.connect() as connection:
            snapshot = {}
            for model in (
                User,
                CandidateProfile,
                EmployerCompany,
                CompanyMember,
                Vacancy,
                Application,
                Interview,
                SectionView,
            ):
                table = model.__table__
                rows = await connection.scalars(
                    select(func.to_jsonb(table.table_valued()).cast(String))
                )
                snapshot[table.name] = sorted(rows)
            return snapshot

    try:
        await _migrate(db, "downgrade", "0025")
        world = await _seed_world(db, legacy_profiles=True)
        async with _session(db, world.candidate) as session:
            await SeenMarks(session, world.candidate.user_id).mark("vacancies")
        before = await historical_rows()
        assert all(before.values())

        await _migrate(db, "upgrade", "0026")
        assert await historical_rows() == before
        async with _session(db, world.candidate) as session:
            service = AccountExperienceService(session, world.candidate)
            session.add(
                AccountOnboarding(user_id=world.candidate.user_id, role="candidate", skipped=True)
            )
            await service.patch_preferences(PreferencesPatch(locale="en"))
        async with owner.connect() as connection:
            for model in (AccountPreferences, AccountOnboarding):
                assert await connection.scalar(select(func.count()).select_from(model)) == 1

        await _migrate(db, "downgrade", "0025")
        async with owner.connect() as connection:
            assert (
                await connection.scalar(text("SELECT to_regclass('account_preferences')")) is None
            )
            assert await connection.scalar(text("SELECT to_regclass('account_onboarding')")) is None
        assert await historical_rows() == before

        await _migrate(db, "upgrade", "0026")
        assert await historical_rows() == before
        async with owner.connect() as connection:
            for model in (AccountPreferences, AccountOnboarding):
                assert await connection.scalar(select(func.count()).select_from(model)) == 0
    finally:
        await _migrate(db, "upgrade", "head")
        await owner.dispose()


@pytest.mark.skipif(not POSTGRES_URL, reason="requires PostgreSQL migrations")
async def test_vacancy_publisher_round_trip_preserves_vacancies_and_unknown_history(
    db: Database, client: AsyncClient, app
):
    assert POSTGRES_URL is not None
    owner = create_async_engine(POSTGRES_URL)
    vacancies = Vacancy.__table__

    async def vacancy_snapshot() -> list[str]:
        async with owner.connect() as connection:
            row = func.to_jsonb(vacancies.table_valued()).op("-")("published_by")
            row = row.op("-")("first_publication_pending")
            return sorted(await connection.scalars(select(row.cast(String))))

    async def published_actors() -> list[uuid.UUID | None]:
        async with owner.connect() as connection:
            return list(await connection.scalars(select(Vacancy.published_by)))

    try:
        await _migrate(db, "downgrade", "0026")
        world = await _seed_world(db, legacy_profiles=True)
        async with owner.begin() as connection:
            historical_id = await connection.scalar(
                update(vacancies)
                .values(status=VacancyStatus.ACTIVE, expires_at=None)
                .returning(vacancies.c.id)
            )
        assert historical_id is not None
        historical = await vacancy_snapshot()

        await _migrate(db, "upgrade", "0026a")
        assert await vacancy_snapshot() == historical
        assert await published_actors() == [None]
        await _migrate(db, "upgrade", "head")
        tokens = app.state.tokens
        creator = tokens.issue_access(world.employer.user_id, world.employer.role)
        publisher = tokens.issue_access(world.colleague.user_id, world.colleague.role)
        path = "/api/v1/employer/vacancies"
        renewed = await client.post(f"{path}/{historical_id}/publish", headers=bearer(publisher))
        assert renewed.status_code == 200, renewed.text
        assert renewed.json()["expires_at"] is not None
        assert await published_actors() == [None]

        draft = await create_vacancy(client, creator)
        first = await client.post(f"{path}/{draft['id']}/publish", headers=bearer(publisher))
        assert first.status_code == 200, first.text
        assert set(await published_actors()) == {None, world.colleague.user_id}
        both = await vacancy_snapshot()

        await _migrate(db, "downgrade", "0026")
        async with owner.connect() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'vacancies' "
                        "AND column_name = 'published_by'"
                    )
                )
                == 0
            )
        assert await vacancy_snapshot() == both

        await _migrate(db, "upgrade", "0026a")
        assert await vacancy_snapshot() == both
        assert await published_actors() == [None, None]
    finally:
        await _migrate(db, "upgrade", "head")
        await owner.dispose()


@pytest.mark.skipif(not POSTGRES_URL, reason="requires PostgreSQL migrations")
async def test_first_publication_pending_round_trip_from_0028(
    db: Database, client: AsyncClient, app
):
    assert POSTGRES_URL is not None
    owner = create_async_engine(POSTGRES_URL)
    vacancies = Vacancy.__table__

    async def snapshot() -> list[str]:
        async with owner.connect() as connection:
            row = func.to_jsonb(vacancies.table_valued()).op("-")("first_publication_pending")
            return sorted(await connection.scalars(select(row.cast(String))))

    try:
        await _migrate(db, "downgrade", "0028")
        world = await _seed_world(db, legacy_profiles=True)
        confirmed_id = uuid.uuid4()
        async with owner.begin() as connection:
            await connection.execute(
                update(vacancies).values(status=VacancyStatus.ACTIVE, expires_at=None)
            )
            for vacancy_id, title, status, actor in (
                (
                    confirmed_id,
                    "Previously attributed",
                    VacancyStatus.ACTIVE,
                    world.colleague.user_id,
                ),
                (uuid.uuid4(), "Legacy draft", VacancyStatus.DRAFT, None),
            ):
                await connection.execute(
                    insert(vacancies).values(
                        id=vacancy_id,
                        title=title,
                        company_id=world.employer.company_id,
                        created_by=world.employer.user_id,
                        published_by=actor,
                        grade=Grade.MIDDLE,
                        work_format=WorkFormat.REMOTE,
                        salary_min=100,
                        salary_max=200,
                        status=status,
                    )
                )
        before = await snapshot()
        assert len(before) == 3

        await _migrate(db, "upgrade", "0029")
        assert await snapshot() == before
        async with owner.connect() as connection:
            legacy_pending = await connection.scalars(select(Vacancy.first_publication_pending))
            assert list(legacy_pending) == [False, False, False]
            assert (
                await connection.scalar(
                    select(Vacancy.published_by).where(Vacancy.id == confirmed_id)
                )
                == world.colleague.user_id
            )

        token = app.state.tokens.issue_access(world.employer.user_id, world.employer.role)
        draft_id = uuid.UUID((await create_vacancy(client, token))["id"])
        with_draft = await snapshot()
        async with owner.connect() as connection:
            assert (
                await connection.scalar(
                    select(Vacancy.first_publication_pending).where(Vacancy.id == draft_id)
                )
                is True
            )

        await _migrate(db, "downgrade", "0028")
        assert await snapshot() == with_draft
        async with owner.connect() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'vacancies' "
                        "AND column_name = 'first_publication_pending'"
                    )
                )
                == 0
            )

        await _migrate(db, "upgrade", "0029")
        assert await snapshot() == with_draft
        async with owner.connect() as connection:
            pending = await connection.scalars(select(Vacancy.first_publication_pending))
            assert list(pending) == [False, False, False, False]
    finally:
        await _migrate(db, "upgrade", "head")
        await owner.dispose()
