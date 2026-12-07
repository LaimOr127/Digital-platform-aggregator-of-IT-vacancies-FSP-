"""Выход на контакт со стороны кандидата: ответ на приглашение и самостоятельный отклик.

Принимая приглашение или откликаясь, кандидат соглашается передать компании имя и контакты.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import FieldCipher
from app.core.errors import ConflictError, InvalidStateError, NotFoundError
from app.core.timeutil import as_aware
from app.models import Application, CandidateProfile, EmployerCompany, Vacancy
from app.models.enums import (
    ApplicationDirection,
    ApplicationStatus,
    CompanyStatus,
    VacancyStatus,
)
from app.repositories.applications import (
    CandidateApplicationRepository,
    expire_pair,
    status_condition,
)
from app.repositories.audit import AuditRepository
from app.repositories.candidates import CandidateProfileRepository
from app.schemas.applications import ApplicationOut, ResponseIn
from app.services.access import Action, Principal, policy
from app.services.applications.common import (
    APPLICATION_TTL,
    candidate_out,
    companies,
    decline,
    is_open,
    notify,
    snapshot_contacts,
)


class OpenApplicationPairError(ConflictError):
    def __init__(self) -> None:
        super().__init__(
            "с этой компанией уже есть открытый отклик или приглашение — дождитесь ответа"
        )


async def write_candidate_response(
    session: AsyncSession,
    cipher: FieldCipher,
    *,
    profile: CandidateProfile,
    vacancy: Vacancy,
    company: EmployerCompany,
    message: str,
    now: datetime,
) -> Application:
    """Записать отклик из проверенной вакансии и заблокированного профиля."""
    application = Application(
        id=uuid.uuid4(),
        direction=ApplicationDirection.RESPONSE,
        company_id=company.id,
        profile_id=profile.id,
        vacancy_id=vacancy.id,
        created_by=profile.user_id,
        is_itmatch_native=True,
        company_name=company.name,
        title=vacancy.title,
        description=vacancy.description,
        grade=vacancy.grade,
        work_format=vacancy.work_format,
        city=vacancy.city,
        salary_min=vacancy.salary_min,
        salary_max=vacancy.salary_max,
        message=message.strip(),
        expires_at=now + APPLICATION_TTL,
    )
    snapshot_contacts(cipher, profile, application)
    try:
        async with session.begin_nested():
            await expire_pair(session, company.id, profile.id, now)
            await CandidateApplicationRepository(session, profile.id).add(application)
    except IntegrityError as exc:
        # asyncpg reports the index on the chained driver error, SQLite lists its columns.
        original = exc.orig
        constraint = getattr(getattr(original, "__cause__", None), "constraint_name", None)
        sqlite_pair = "UNIQUE constraint failed: applications.company_id, applications.profile_id"
        if constraint == "uq_applications_open_pair" or sqlite_pair in str(original):
            raise OpenApplicationPairError() from exc
        raise
    profile.last_activity_at = now
    await AuditRepository(session).record(
        "application.responded", profile.user_id, "application", application.id
    )
    notify(session, cipher, "response_received", application, True)
    return application


class CandidateApplicationService:
    def __init__(self, session: AsyncSession, principal: Principal, cipher: FieldCipher) -> None:
        policy.ensure(principal, Action.PROFILE_MANAGE_OWN)
        self.session = session
        self.principal = principal
        self.cipher = cipher
        self.profiles = CandidateProfileRepository(session, owner_id=principal.user_id)
        self.audit = AuditRepository(session)

    async def list_applications(
        self,
        direction: ApplicationDirection | None,
        status: ApplicationStatus | None,
        cursor: str | None,
        limit: int,
    ) -> tuple[list[ApplicationOut], str | None]:
        profile = await self.profiles.own_or_404()
        repo = CandidateApplicationRepository(self.session, profile.id)
        now = datetime.now(UTC)
        conditions = [status_condition(status, now)] if status else []
        if direction:
            conditions.append(Application.direction == direction)
        page = await repo.list_page(*conditions, cursor=cursor, limit=limit)
        # кандидат открыл список — новые приглашения в нём становятся «просмотрено»
        await repo.mark_viewed(ApplicationDirection.INVITATION, page.items, now)
        await self.session.commit()
        return await self._outs(page.items), page.next_cursor

    async def accept(self, application_id: uuid.UUID) -> ApplicationOut:
        profile = await self.profiles.own_or_404(for_update=True)
        application = await self._open(profile.id, application_id, ApplicationDirection.INVITATION)
        snapshot_contacts(self.cipher, profile, application)
        application.status = ApplicationStatus.ACCEPTED
        application.responded_at = datetime.now(UTC)
        profile.last_activity_at = application.responded_at
        await self.audit.record(
            "application.accepted", self.principal.user_id, "application", application.id
        )
        notify(self.session, self.cipher, "invitation_answered", application, True, accepted=True)
        await self.session.commit()
        return (await self._outs([application]))[0]

    async def decline(self, application_id: uuid.UUID, reason: str) -> ApplicationOut:
        profile = await self.profiles.own_or_404()
        application = await self._open(profile.id, application_id, ApplicationDirection.INVITATION)
        decline(application, reason)
        await self.audit.record(
            "application.declined", self.principal.user_id, "application", application.id
        )
        notify(self.session, self.cipher, "invitation_answered", application, True, accepted=False)
        await self.session.commit()
        return (await self._outs([application]))[0]

    async def respond(self, vacancy_id: uuid.UUID, data: ResponseIn) -> ApplicationOut:
        """Самостоятельный отклик на опубликованную вакансию: контакты уходят компании сразу."""
        profile = await self.profiles.own_or_404(for_update=True)
        vacancy, company = await self._published(vacancy_id)
        try:
            application = await write_candidate_response(
                self.session,
                self.cipher,
                profile=profile,
                vacancy=vacancy,
                company=company,
                message=data.message,
                now=datetime.now(UTC),
            )
        except OpenApplicationPairError:
            await self.session.rollback()
            raise
        await self.session.commit()
        return (await self._outs([application]))[0]

    async def withdraw(self, application_id: uuid.UUID) -> ApplicationOut:
        profile = await self.profiles.own_or_404()
        application = await self._open(profile.id, application_id, ApplicationDirection.RESPONSE)
        application.status = ApplicationStatus.WITHDRAWN
        await self.audit.record(
            "application.withdrawn", self.principal.user_id, "application", application.id
        )
        await self.session.commit()
        return (await self._outs([application]))[0]

    async def _open(
        self, profile_id: uuid.UUID, application_id: uuid.UUID, direction: ApplicationDirection
    ) -> Application:
        repo = CandidateApplicationRepository(self.session, profile_id)
        application = await repo.lock_or_404(application_id)
        if application.direction != direction or not is_open(application):
            raise InvalidStateError("ответить можно только на открытое обращение")
        return application

    async def _published(self, vacancy_id: uuid.UUID) -> tuple[Vacancy, EmployerCompany]:
        """Опубликованная, не истёкшая вакансия одобренной компании (в PostgreSQL то же — RLS)."""
        row = (
            await self.session.execute(
                select(Vacancy, EmployerCompany)
                .join(EmployerCompany, EmployerCompany.id == Vacancy.company_id)
                .where(Vacancy.id == vacancy_id)
            )
        ).first()
        if row is None:
            raise NotFoundError("вакансия не найдена")
        vacancy, company = row
        expired = vacancy.expires_at and as_aware(vacancy.expires_at) <= datetime.now(UTC)
        if (
            vacancy.status != VacancyStatus.ACTIVE
            or expired
            or company.status != CompanyStatus.APPROVED
        ):
            raise NotFoundError("вакансия не найдена или снята с публикации")
        return vacancy, company

    async def _outs(self, applications: list[Application]) -> list[ApplicationOut]:
        found = await companies(self.session, {a.company_id for a in applications})
        return [candidate_out(a, found.get(a.company_id)) for a in applications]
