"""Account preferences and onboarding progress derived from existing records."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import Exists

from app.core.errors import ForbiddenError, NotFoundError, UnauthorizedError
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
from app.models.account_experience import (
    DEFAULT_CURRENCY,
    DEFAULT_TIMEZONE,
    AccountLocale,
    AccountOnboardingEvent,
)
from app.models.enums import ApplicationDirection, ApplicationStatus, UserRole
from app.repositories.vacancies import PublishedVacancyRepository
from app.services.access import Action, Principal, policy

if TYPE_CHECKING:
    from app.schemas.account_experience import (
        OnboardingEventIn,
        OnboardingOut,
        OnboardingPatch,
        OnboardingStepId,
        PreferencesInitializePatch,
        PreferencesOut,
        PreferencesPatch,
    )


@dataclass(frozen=True)
class RecipientPreferences:
    locale: AccountLocale | None = None
    timezone: str = DEFAULT_TIMEZONE


async def read_recipient_preferences(
    session: AsyncSession, recipient_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, RecipientPreferences]:
    """Read authorized recipients in the caller's outbox transaction and RLS scope."""
    preferences = dict.fromkeys(recipient_ids, RecipientPreferences())
    if preferences:
        rows = await session.execute(
            select(
                AccountPreferences.user_id, AccountPreferences.locale, AccountPreferences.timezone
            ).where(AccountPreferences.user_id.in_(preferences))
        )
        for user_id, locale, timezone in rows:
            preferences[user_id] = RecipientPreferences(locale, timezone or DEFAULT_TIMEZONE)
    return preferences


_RESPONSES = select(Application.id).where(Application.direction == ApplicationDirection.RESPONSE)
_ANSWERED = (
    Application.responded_at.is_not(None),
    Application.status.in_((ApplicationStatus.ACCEPTED, ApplicationStatus.DECLINED)),
)


class AccountExperienceService:
    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        self.session = session
        self.principal = principal

    async def get_preferences(self) -> PreferencesOut:
        from app.schemas.account_experience import PreferencesOut

        row = (
            await self.session.execute(
                select(
                    AccountPreferences.locale,
                    AccountPreferences.country,
                    AccountPreferences.currency,
                    AccountPreferences.timezone,
                ).where(AccountPreferences.user_id == self.principal.user_id)
            )
        ).one_or_none()
        if row is None:
            return PreferencesOut(
                locale=None, country=None, currency=DEFAULT_CURRENCY, timezone=DEFAULT_TIMEZONE
            )
        return PreferencesOut(
            locale=row.locale,
            country=row.country,
            currency=row.currency,
            timezone=row.timezone or DEFAULT_TIMEZONE,
        )

    async def patch_preferences(
        self, data: PreferencesPatch | PreferencesInitializePatch
    ) -> PreferencesOut:
        from app.schemas.account_experience import PreferencesInitializePatch

        initialize = isinstance(data, PreferencesInitializePatch)
        changes = (data.initialize if initialize else data).model_dump(exclude_unset=True)
        if not changes:
            return await self.get_preferences()

        if "locale" in changes:
            changes["locale_selected"] = True
        insert = (
            pg_insert if self.session.get_bind().dialect.name == "postgresql" else sqlite_insert
        )
        statement = insert(AccountPreferences).values(user_id=self.principal.user_id, **changes)

        update = changes
        condition = None
        if initialize:
            unselected = {
                "locale": ~AccountPreferences.locale_selected,
                "locale_selected": ~AccountPreferences.locale_selected,
                "timezone": AccountPreferences.timezone.is_(None),
            }
            update = {
                key: case(
                    (unselected[key], statement.excluded[key]),
                    else_=getattr(AccountPreferences, key),
                )
                for key in changes
            }
            condition = or_(*(unselected[key] for key in changes))

        try:
            # PostgreSQL waits on the conflicting row before evaluating the update.
            await self.session.execute(
                statement.on_conflict_do_update(
                    index_elements=[AccountPreferences.user_id], set_=update, where=condition
                )
            )
            preferences = await self.get_preferences()
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return preferences

    def _onboarding_role(self) -> Literal["candidate", "employer"]:
        if self.principal.role == UserRole.CANDIDATE:
            return "candidate"
        policy.ensure(self.principal, Action.COMPANY_READ_OWN)
        return "employer"

    async def get_onboarding(self) -> OnboardingOut:
        from app.schemas.account_experience import OnboardingOut, OnboardingStep

        role = self._onboarding_role()
        user_id = self.principal.user_id
        section = "vacancies" if role == "candidate" else "applications"
        state = select(AccountOnboarding.skipped).where(
            AccountOnboarding.user_id == user_id, AccountOnboarding.role == role
        )
        opened = select(SectionView.user_id).where(
            SectionView.user_id == user_id, SectionView.section == section
        )
        skipped, seen = (
            await self.session.execute(select(state.scalar_subquery(), opened.exists()))
        ).one()
        steps = await (
            self._candidate_steps(seen) if role == "candidate" else self._employer_steps(seen)
        )
        status = (
            "completed" if all(done for _, done in steps) else "skipped" if skipped else "active"
        )
        return OnboardingOut(
            role=role,
            status=status,
            steps=[OnboardingStep(id=step, completed=done) for step, done in steps],
        )

    async def patch_onboarding(self, data: OnboardingPatch) -> OnboardingOut:
        role = self._onboarding_role()
        skipped = data.action == "skip"
        insert = (
            pg_insert if self.session.get_bind().dialect.name == "postgresql" else sqlite_insert
        )
        statement = insert(AccountOnboarding).values(
            user_id=self.principal.user_id, role=role, skipped=skipped
        )
        try:
            await self.session.execute(
                statement.on_conflict_do_update(
                    index_elements=[AccountOnboarding.user_id, AccountOnboarding.role],
                    set_={"skipped": skipped},
                    where=AccountOnboarding.skipped != skipped,
                )
            )
            progress = await self.get_onboarding()
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return progress

    async def record_onboarding_event(self, data: OnboardingEventIn) -> OnboardingOut:
        copy_link = data.action == "vacancy_link_copied"
        policy.ensure(
            self.principal, Action.COMPANY_READ_OWN if copy_link else Action.PROFILE_MANAGE_OWN
        )
        user_id = self.principal.user_id
        company_id = self.principal.company_id if copy_link else None
        try:
            # Keep authorization and the source valid until the confirmation commits.
            account = select(User.role).where(User.id == user_id, User.is_active)
            current_role = await self.session.scalar(account.with_for_update(read=True))
            if current_role is None:
                raise UnauthorizedError("authentication required")
            if current_role != self.principal.role:
                raise ForbiddenError("access denied")
            if copy_link:
                await self._require_published_vacancy(data.source_id, company_id)
            else:
                await self._require_answered_application(data.source_id)

            insert = (
                pg_insert if self.session.get_bind().dialect.name == "postgresql" else sqlite_insert
            )
            statement = insert(AccountOnboardingEvent).values(
                user_id=user_id, action=data.action, company_id=company_id
            )
            await self.session.execute(statement.on_conflict_do_nothing())
            progress = await self.get_onboarding()
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return progress

    def _membership(self, company_id: uuid.UUID | None) -> Select[tuple[uuid.UUID]]:
        return select(CompanyMember.id).where(
            CompanyMember.user_id == self.principal.user_id, CompanyMember.company_id == company_id
        )

    async def _require_published_vacancy(
        self, source_id: uuid.UUID, company_id: uuid.UUID | None
    ) -> None:
        company = select(EmployerCompany.id).where(EmployerCompany.id == company_id)
        await self.session.scalar(company.with_for_update(read=True))
        membership = self._membership(company_id).with_for_update(read=True)
        if await self.session.scalar(membership) is None:
            raise ForbiddenError("access denied")

        own_vacancy = (Vacancy.id == source_id, Vacancy.company_id == company_id)
        source = select(Vacancy.id).where(*own_vacancy).with_for_update(read=True)
        board = PublishedVacancyRepository(self.session)
        if await self.session.scalar(source) is None or await board.first(*own_vacancy) is None:
            raise NotFoundError("published vacancy not found")

    async def _require_answered_application(self, source_id: uuid.UUID) -> None:
        profile = select(CandidateProfile.id).where(
            CandidateProfile.user_id == self.principal.user_id
        )
        profile_id = await self.session.scalar(profile.with_for_update(read=True))
        source = _RESPONSES.where(
            Application.id == source_id, Application.profile_id == profile_id, *_ANSWERED
        ).with_for_update(read=True)
        if profile_id is None or await self.session.scalar(source) is None:
            raise NotFoundError("answered application not found")

    def _event_exists(self, action: str, company_id: uuid.UUID | None = None) -> Exists:
        event = select(AccountOnboardingEvent.id).where(
            AccountOnboardingEvent.user_id == self.principal.user_id,
            AccountOnboardingEvent.action == action,
            AccountOnboardingEvent.company_id == company_id,
        )
        return event.exists()

    async def _candidate_steps(self, seen: bool) -> list[tuple[OnboardingStepId, bool]]:
        profile = select(CandidateProfile.id).where(
            CandidateProfile.user_id == self.principal.user_id
        )
        title = profile.with_only_columns(CandidateProfile.title).where(
            CandidateProfile.grade.is_not(None)
        )
        responses = _RESPONSES.where(Application.profile_id == profile.scalar_subquery())
        title_value, sent, answered, answer_opened = (
            await self.session.execute(
                select(
                    title.scalar_subquery(),
                    responses.exists(),
                    responses.where(*_ANSWERED).exists(),
                    self._event_exists("application_answer_opened"),
                )
            )
        ).one()
        return [
            ("profile_filled", bool(title_value and title_value.strip())),
            ("vacancies_opened", seen),
            ("application_sent", sent),
            ("application_answered", answered),
            ("application_answer_opened", answer_opened),
        ]

    async def _employer_steps(self, seen: bool) -> list[tuple[OnboardingStepId, bool]]:
        user_id, company_id = self.principal.user_id, self.principal.company_id
        vacancies = select(Vacancy.id).where(
            Vacancy.company_id == company_id, Vacancy.created_by == user_id
        )
        publications = select(Vacancy.id).where(
            Vacancy.company_id == company_id, Vacancy.published_by == user_id
        )
        responses = _RESPONSES.where(Application.company_id == company_id)
        interviews = select(Interview.id).where(
            Interview.company_id == company_id,
            Interview.created_by == user_id,
            func.json_array_length(Interview.slots) > 0,
        )
        created, published, link_copied, received, answered, proposed = (
            await self.session.execute(
                select(
                    vacancies.exists(),
                    publications.exists(),
                    self._membership(company_id).exists()
                    & self._event_exists("vacancy_link_copied", company_id),
                    responses.exists(),
                    responses.where(*_ANSWERED).exists(),
                    interviews.exists(),
                )
            )
        ).one()
        return [
            ("vacancy_created", created),
            ("vacancy_published", published),
            ("vacancy_link_copied", link_copied),
            ("application_received", received),
            ("applications_opened", seen),
            ("application_answered", answered),
            ("interview_proposed", proposed),
        ]
