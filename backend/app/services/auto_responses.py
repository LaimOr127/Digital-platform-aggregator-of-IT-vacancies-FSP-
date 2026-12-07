"""Внутренние автоотклики. Границы транзакций принадлежат HTTP и worker."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import FieldCipher
from app.core.errors import ForbiddenError, InvalidStateError, NotFoundError
from app.core.timeutil import as_aware
from app.db.session import RLS_KEY, SYSTEM_ROLE
from app.models import CandidateProfile, EmployerCompany, User, Vacancy
from app.models.auto_response import (
    AutoResponseEvent,
    AutoResponseIntent,
    AutoResponsePreview,
    AutoResponseSettings,
    AutoResponseVacancyFacts,
)
from app.models.enums import CompanyStatus, Grade, Specialization, UserRole, VacancyStatus
from app.repositories.applications import CandidateApplicationRepository
from app.repositories.auto_responses import (
    PENDING,
    SENT,
    SKIPPED,
    AutoResponseJournal,
    AutoResponseRepository,
)
from app.repositories.base import Page
from app.repositories.candidates import CandidateProfileRepository
from app.services.access import Action, Principal, policy
from app.services.applications.candidate import OpenApplicationPairError, write_candidate_response
from app.services.applications.common import ContactsRequiredError
from app.services.commercial import candidate_plus_active
from app.services.recruiter_contacts import _lock_candidate

PREVIEW_TTL = timedelta(minutes=10)
PREVIEW_SIZE = 50
DATA_CATEGORIES = ("name", "contacts")


class AutoResponseReason(StrEnum):
    UNSUPPORTED_ORIGIN = "unsupported_origin"
    VACANCY_UNAVAILABLE = "vacancy_unavailable"
    EXCLUDED = "excluded"
    FILTER_MISMATCH = "filter_mismatch"
    MANUAL_LANGUAGE_UNKNOWN = "manual_language_unknown"
    MANUAL_REQUIRED_QUESTIONS = "manual_required_questions"
    CONTACTS_REQUIRED = "contacts_required"
    OPEN_COMPANY_PAIR = "open_company_pair"
    STALE_PROFILE = "stale_profile"
    CONSENT_REVOKED = "consent_revoked"
    PLAN_INACTIVE = "plan_inactive"
    BUDGET_EXHAUSTED = "budget_exhausted"
    SUPERSEDED = "superseded"
    PAUSED = "paused"
    QUEUED = "queued"
    ENABLED = "enabled"
    SENT = "sent"


class ProcessOutcome(StrEnum):
    SENT = "sent"
    SKIPPED = "skipped"
    LEASE_LOST = "lease_lost"


class StaleAutoResponseProfile(InvalidStateError):
    code = "stale_profile"


class StaleAutoResponsePreview(InvalidStateError):
    code = "stale_preview"


class AutoResponseRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    specializations: tuple[Specialization, ...] = Field(default=(), max_length=30)
    grades: tuple[Grade, ...] = Field(default=(), max_length=10)
    cities: tuple[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)], ...
    ] = Field(default=(), max_length=50)
    salary_min: int | None = Field(default=None, gt=0, le=10_000_000)
    salary_max: int | None = Field(default=None, gt=0, le=10_000_000)
    languages: tuple[
        Annotated[str, StringConstraints(pattern=r"^[a-z]{2,8}(-[a-z0-9]{1,8})*$", max_length=35)],
        ...,
    ] = Field(default=(), max_length=20)
    excluded_company_ids: tuple[uuid.UUID, ...] = Field(default=(), max_length=100)
    excluded_vacancy_ids: tuple[uuid.UUID, ...] = Field(default=(), max_length=100)
    budget_limit: int = Field(gt=0, le=2_147_483_647)
    budget_window_seconds: int = Field(gt=0, le=2_147_483_647)

    @model_validator(mode="after")
    def validate_salary_range(self) -> "AutoResponseRules":
        if self.salary_min and self.salary_max and self.salary_min > self.salary_max:
            raise ValueError("salary_min must not exceed salary_max")
        return self


@dataclass(frozen=True)
class PreviewItem:
    vacancy_id: uuid.UUID
    reason: AutoResponseReason | None
    title: str


@dataclass(frozen=True)
class PreviewResult:
    preview_id: uuid.UUID
    expires_at: datetime
    items: list[PreviewItem]
    truncated: bool
    data_categories: tuple[str, ...]
    budget_limit: int
    budget_window_seconds: int
    window_start: datetime
    window_end: datetime
    spent: int
    reserved: int


@dataclass(frozen=True)
class EnableResult:
    preview_id: uuid.UUID
    enqueued: int


@dataclass(frozen=True)
class JournalItem:
    id: uuid.UUID
    created_at: datetime
    preview_id: uuid.UUID | None
    vacancy_id: uuid.UUID | None
    application_id: uuid.UUID | None
    reason: AutoResponseReason


JournalPage = Page[JournalItem]


@dataclass(frozen=True)
class AutoResponseClaim:
    job_id: uuid.UUID
    claim_token: uuid.UUID


def _available(
    vacancy: Vacancy, company: EmployerCompany, now: datetime
) -> AutoResponseReason | None:
    if not vacancy.is_itmatch_native:
        return AutoResponseReason.UNSUPPORTED_ORIGIN
    if (
        vacancy.status != VacancyStatus.ACTIVE
        or company.status != CompanyStatus.APPROVED
        or (vacancy.expires_at is not None and as_aware(vacancy.expires_at) <= now)
    ):
        return AutoResponseReason.VACANCY_UNAVAILABLE
    return None


def _match(
    vacancy: Vacancy, facts: AutoResponseVacancyFacts | None, rules: AutoResponseRules
) -> AutoResponseReason | None:
    if vacancy.id in rules.excluded_vacancy_ids or vacancy.company_id in rules.excluded_company_ids:
        return AutoResponseReason.EXCLUDED
    if (
        (rules.specializations and vacancy.specialization not in rules.specializations)
        or (rules.grades and vacancy.grade not in rules.grades)
        or (rules.cities and vacancy.city not in rules.cities)
        or (rules.salary_min is not None and vacancy.salary_max < rules.salary_min)
        or (rules.salary_max is not None and vacancy.salary_min > rules.salary_max)
    ):
        return AutoResponseReason.FILTER_MISMATCH
    # The existing native publisher has no questionnaire; a future producer records one atomically.
    if facts is not None and facts.has_required_questions:
        return AutoResponseReason.MANUAL_REQUIRED_QUESTIONS
    if rules.languages:
        if facts is None or facts.language is None:
            return AutoResponseReason.MANUAL_LANGUAGE_UNKNOWN
        if facts.language not in rules.languages:
            return AutoResponseReason.FILTER_MISMATCH
    return None


def _window(
    settings: AutoResponseSettings | None, rules: AutoResponseRules, now: datetime
) -> tuple[datetime, datetime]:
    duration = timedelta(seconds=rules.budget_window_seconds)
    if settings is None or settings.window_start is None or settings.window_end is None:
        return now, now + duration
    start, end = as_aware(settings.window_start), as_aware(settings.window_end)
    if now < end:
        return start, end
    start = end + ((now - end) // duration) * duration
    return start, start + duration


class AutoResponseService:
    def __init__(
        self,
        session: AsyncSession,
        cipher: FieldCipher,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        lease: timedelta = timedelta(minutes=2),
        entitled: Callable[[AsyncSession, uuid.UUID], Awaitable[bool]] = candidate_plus_active,
    ) -> None:
        if lease <= timedelta(0):
            raise ValueError("lease must be positive")
        self.session = session
        self.cipher = cipher
        self.clock = clock
        self.lease = lease
        self.entitled = entitled
        self.repo = AutoResponseRepository(session)

    async def preview(
        self, actor_id: uuid.UUID, rules: AutoResponseRules, expected_profile_version: int
    ) -> PreviewResult:
        user, profile, settings = await self._lock_actor(actor_id)
        if not await self.entitled(self.session, actor_id):
            raise ForbiddenError("Auto responses require an active Plus subscription")
        consent = self._consent(user)
        if consent is None:
            raise ForbiddenError("auto response consent required")
        if profile.version != expected_profile_version:
            raise StaleAutoResponseProfile()

        now = self._now()
        query = self.repo.preview_vacancies(now)
        if rules.specializations:
            query = query.where(Vacancy.specialization.in_(rules.specializations))
        if rules.grades:
            query = query.where(Vacancy.grade.in_(rules.grades))
        if rules.cities:
            query = query.where(Vacancy.city.in_(rules.cities))
        if rules.salary_min is not None:
            query = query.where(Vacancy.salary_max >= rules.salary_min)
        if rules.salary_max is not None:
            query = query.where(Vacancy.salary_min <= rules.salary_max)
        rows = (await self.session.execute(query.limit(PREVIEW_SIZE + 1))).all()
        preview_rows = rows[:PREVIEW_SIZE]
        applications = CandidateApplicationRepository(self.session, profile.id)
        open_pairs = await applications.open_by_companies(
            list({vacancy.company_id for vacancy, _ in preview_rows}), now
        )
        items = [
            PreviewItem(
                vacancy.id,
                _match(vacancy, facts, rules)
                or (
                    AutoResponseReason.OPEN_COMPANY_PAIR
                    if vacancy.company_id in open_pairs
                    else None
                ),
                vacancy.title,
            )
            for vacancy, facts in preview_rows
        ]
        preview_id = uuid.uuid4()
        expires_at = now + PREVIEW_TTL
        self.session.add(
            AutoResponsePreview(
                id=preview_id,
                profile_id=profile.id,
                profile_version=profile.version,
                consent_at=consent,
                rules=rules.model_dump(mode="json"),
                items=[
                    {"vacancy_id": str(item.vacancy_id), "reason": item.reason} for item in items
                ],
                data_categories=list(DATA_CATEGORIES),
                expires_at=expires_at,
            )
        )
        if settings is None:
            settings = AutoResponseSettings(profile_id=profile.id)
            self.session.add(settings)
        settings.pending_preview_id = preview_id
        start, end = _window(settings, rules, now)
        spent, reserved = await self.repo.usage(profile.id, start)
        return PreviewResult(
            preview_id,
            expires_at,
            items,
            len(rows) > PREVIEW_SIZE,
            DATA_CATEGORIES,
            rules.budget_limit,
            rules.budget_window_seconds,
            start,
            end,
            spent,
            reserved,
        )

    async def enable(self, actor_id: uuid.UUID, preview_id: uuid.UUID) -> EnableResult:
        user, profile, settings = await self._lock_actor(actor_id)
        if not await self.entitled(self.session, actor_id):
            raise ForbiddenError("Auto responses require an active Plus subscription")
        preview = await self.session.scalar(
            select(AutoResponsePreview).where(
                AutoResponsePreview.id == preview_id, AutoResponsePreview.profile_id == profile.id
            )
        )
        if preview is None or settings is None:
            raise NotFoundError("auto response preview not found")
        now = self._now()
        if self._consent(user) != as_aware(preview.consent_at):
            raise ForbiddenError("auto response consent required")
        if profile.version != preview.profile_version:
            raise StaleAutoResponseProfile()
        if settings.active_preview_id == preview_id:
            return EnableResult(preview_id, 0)
        if (
            settings.pending_preview_id != preview_id
            or as_aware(preview.expires_at) <= now
            or tuple(preview.data_categories) != DATA_CATEGORIES
        ):
            raise StaleAutoResponsePreview()

        rules = AutoResponseRules.model_validate(preview.rules)
        await self._cancel_pending(profile.id, AutoResponseReason.SUPERSEDED, now)
        settings.active_preview_id = preview_id
        settings.pending_preview_id = None
        start, end = _window(settings, rules, now)
        settings.window_start, settings.window_end = start, end
        spent, reserved = await self.repo.usage(profile.id, start)
        enqueued = 0
        for item in preview.items:
            vacancy_id = uuid.UUID(item["vacancy_id"])
            if item["reason"] is not None:
                reason = AutoResponseReason(item["reason"])
            elif spent + reserved + enqueued >= rules.budget_limit:
                reason = AutoResponseReason.BUDGET_EXHAUSTED
            else:
                self.session.add(
                    AutoResponseIntent(
                        profile_id=profile.id,
                        preview_id=preview_id,
                        vacancy_id=vacancy_id,
                        state=PENDING,
                        window_start=start,
                        next_attempt_at=now,
                    )
                )
                enqueued += 1
                reason = AutoResponseReason.QUEUED
            self._event(profile.id, reason, now, preview_id=preview_id, vacancy_id=vacancy_id)
        self._event(profile.id, AutoResponseReason.ENABLED, now, preview_id=preview_id)
        return EnableResult(preview_id, enqueued)

    async def pause(self, actor_id: uuid.UUID) -> None:
        _, profile, settings = await self._lock_actor(actor_id)
        if settings is None or (
            settings.active_preview_id is None and settings.pending_preview_id is None
        ):
            return
        preview_id = settings.active_preview_id or settings.pending_preview_id
        settings.active_preview_id = None
        settings.pending_preview_id = None
        now = self._now()
        await self._cancel_pending(profile.id, AutoResponseReason.PAUSED, now)
        self._event(profile.id, AutoResponseReason.PAUSED, now, preview_id=preview_id)

    async def journal(
        self, actor_id: uuid.UUID, cursor: str | None = None, size: int = 20
    ) -> JournalPage:
        self._require_context(actor_id)
        profile = await CandidateProfileRepository(self.session, actor_id).own_or_404()
        page = await AutoResponseJournal(self.session, profile.id).list_page(
            cursor=cursor, limit=size
        )
        return Page(
            [
                JournalItem(
                    event.id,
                    as_aware(event.created_at),
                    event.preview_id,
                    event.vacancy_id,
                    event.application_id,
                    AutoResponseReason(event.reason),
                )
                for event in page.items
            ],
            page.next_cursor,
        )

    async def claim_due(self, *, limit: int) -> list[AutoResponseClaim]:
        self._require_context(None)
        if not 1 <= limit <= 100:
            raise ValueError("claim limit must be between 1 and 100")
        now = self._now()
        claims = []
        for intent in await self.repo.claimable(now, limit):
            token = uuid.uuid4()
            intent.claim_token = token
            intent.lease_until = now + self.lease
            intent.next_attempt_at = intent.lease_until
            claims.append(AutoResponseClaim(intent.id, token))
        return claims

    async def process_claim(self, job_id: uuid.UUID, claim_token: uuid.UUID) -> ProcessOutcome:
        self._require_context(None)
        owner_id = await self.session.scalar(
            select(CandidateProfile.user_id)
            .join(AutoResponseIntent, AutoResponseIntent.profile_id == CandidateProfile.id)
            .where(AutoResponseIntent.id == job_id)
        )
        if owner_id is None:
            return ProcessOutcome.LEASE_LOST
        try:
            user, profile, settings = await self._lock_actor(owner_id, worker=True)
        except NotFoundError:
            return ProcessOutcome.LEASE_LOST
        intent = await self.session.get(
            AutoResponseIntent, job_id, with_for_update=True, populate_existing=True
        )
        if intent is None:
            return ProcessOutcome.LEASE_LOST
        if intent.state == SENT:
            return ProcessOutcome.SENT
        if intent.state == SKIPPED:
            return ProcessOutcome.SKIPPED

        now = self._now()
        if not self._owns_lease(intent, claim_token, now):
            return ProcessOutcome.LEASE_LOST
        if settings is None or settings.active_preview_id != intent.preview_id:
            return self._skip(intent, AutoResponseReason.PAUSED, now)
        preview = await self.session.get(AutoResponsePreview, intent.preview_id)
        if preview is None or self._consent(user) != as_aware(preview.consent_at):
            return self._skip(intent, AutoResponseReason.CONSENT_REVOKED, now)
        if profile.version != preview.profile_version:
            return self._skip(intent, AutoResponseReason.STALE_PROFILE, now)
        rules = AutoResponseRules.model_validate(preview.rules)
        target = await self.repo.lock_vacancy(intent.vacancy_id)
        # Waiting for company, vacancy or facts must not extend the worker's lease or budget window.
        now = self._now()
        if not self._owns_lease(intent, claim_token, now):
            return ProcessOutcome.LEASE_LOST
        if target is None:
            return self._skip(intent, AutoResponseReason.VACANCY_UNAVAILABLE, now)
        entitled = await self.entitled(self.session, owner_id)
        now = self._now()
        if not self._owns_lease(intent, claim_token, now):
            return ProcessOutcome.LEASE_LOST
        if not entitled:
            return self._skip(intent, AutoResponseReason.PLAN_INACTIVE, now)
        vacancy, company, facts = target
        reason = _available(vacancy, company, now) or _match(vacancy, facts, rules)
        if reason is not None:
            return self._skip(intent, reason, now)

        start, end = _window(settings, rules, now)
        settings.window_start, settings.window_end = start, end
        if intent.window_start is None or as_aware(intent.window_start) != start:
            spent, reserved = await self.repo.usage(profile.id, start)
            if spent + reserved >= rules.budget_limit:
                return self._skip(intent, AutoResponseReason.BUDGET_EXHAUSTED, now)
            intent.window_start = start
        try:
            application = await write_candidate_response(
                self.session,
                self.cipher,
                profile=profile,
                vacancy=vacancy,
                company=company,
                message="",
                now=now,
            )
        except OpenApplicationPairError:
            return self._skip(intent, AutoResponseReason.OPEN_COMPANY_PAIR, now)
        except ContactsRequiredError:
            return self._skip(intent, AutoResponseReason.CONTACTS_REQUIRED, now)
        intent.state = SENT
        intent.claim_token = intent.lease_until = None
        self._event(
            profile.id,
            AutoResponseReason.SENT,
            now,
            preview_id=intent.preview_id,
            vacancy_id=vacancy.id,
            application_id=application.id,
        )
        return ProcessOutcome.SENT

    async def _lock_actor(
        self, actor_id: uuid.UUID, *, worker: bool = False
    ) -> tuple[User, CandidateProfile, AutoResponseSettings | None]:
        if not worker:
            self._require_context(actor_id)
        # Commercial and client API operations take the account lock before user rows.
        await _lock_candidate(self.session, actor_id)
        # Deletion locks the user before cascading to the profile. Manual response locks
        # only the profile and takes a user FK KEY SHARE, compatible with our user lock.
        user = await self.repo.lock_user(actor_id)
        if user is None:
            raise NotFoundError("actor not found")
        if not worker:
            policy.ensure(Principal(user.id, user.role), Action.PROFILE_MANAGE_OWN)
            if not user.is_active:
                raise ForbiddenError("access denied")
        profile = await self.repo.lock_profile(actor_id)
        if profile is None:
            raise NotFoundError("profile not found")
        return user, profile, await self.repo.lock_settings(profile.id)

    def _require_context(self, actor_id: uuid.UUID | None) -> None:
        expected = (None, SYSTEM_ROLE) if actor_id is None else (actor_id, UserRole.CANDIDATE)
        if self.session.info.get(RLS_KEY) != expected:
            raise ForbiddenError("access denied")

    @staticmethod
    def _consent(user: User) -> datetime | None:
        if user.is_active and user.role == UserRole.CANDIDATE and user.consent_at is not None:
            return as_aware(user.consent_at)
        return None

    def _now(self) -> datetime:
        return as_aware(self.clock()).astimezone(UTC)

    @staticmethod
    def _owns_lease(intent: AutoResponseIntent, token: uuid.UUID, now: datetime) -> bool:
        return (
            intent.claim_token == token
            and intent.lease_until is not None
            and as_aware(intent.lease_until) > now
        )

    async def _cancel_pending(
        self, profile_id: uuid.UUID, reason: AutoResponseReason, now: datetime
    ) -> None:
        for intent in await self.repo.pending(profile_id):
            self._skip(intent, reason, now)

    def _skip(
        self, intent: AutoResponseIntent, reason: AutoResponseReason, now: datetime
    ) -> ProcessOutcome:
        intent.state = SKIPPED
        intent.reason = reason
        intent.window_start = intent.claim_token = intent.lease_until = None
        self._event(
            intent.profile_id,
            reason,
            now,
            preview_id=intent.preview_id,
            vacancy_id=intent.vacancy_id,
        )
        return ProcessOutcome.SKIPPED

    def _event(
        self,
        profile_id: uuid.UUID,
        reason: AutoResponseReason,
        now: datetime,
        *,
        preview_id: uuid.UUID | None = None,
        vacancy_id: uuid.UUID | None = None,
        application_id: uuid.UUID | None = None,
    ) -> None:
        self.session.add(
            AutoResponseEvent(
                profile_id=profile_id,
                preview_id=preview_id,
                vacancy_id=vacancy_id,
                application_id=application_id,
                reason=reason,
                created_at=now,
            )
        )
