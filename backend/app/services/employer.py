"""Кабинет работодателя: своя компания и вакансии своей компании (тенант = company_id).

Чужая вакансия для репозитория не существует: ответ 404, а не 403, — id не подтверждается.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ForbiddenError, InvalidStateError, NotFoundError
from app.models import EmployerCompany, Vacancy
from app.models.enums import MemberRole, VacancyStatus
from app.repositories.base import Page
from app.repositories.candidates import SkillRepository
from app.repositories.companies import CompanyRepository
from app.repositories.vacancies import VacancyRepository
from app.schemas.employer import CompanyUpdateIn, VacancyCreateIn, VacancyUpdateIn
from app.services.access import Action, Principal, policy
from app.services.common import apply_fields, apply_salary, resolve_skills

VACANCY_TTL = timedelta(days=14)
_PLAIN_FIELDS = (
    "title",
    "description",
    "grade",
    "specialization",
    "work_format",
    "work_formats",
    "city",
)


class EmployerService:
    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        policy.ensure(principal, Action.COMPANY_READ_OWN)
        if principal.company_id is None:  # правило выше это исключает; явная проверка для типов
            raise ForbiddenError("no company")
        self.session = session
        self.principal = principal
        self.company_id: uuid.UUID = principal.company_id
        self.vacancies = VacancyRepository(session, company_id=self.company_id)
        self.skills = SkillRepository(session)

    async def company(self) -> EmployerCompany:
        return await CompanyRepository(self.session).get_or_404(self.company_id)

    async def update_company(self, data: CompanyUpdateIn) -> EmployerCompany:
        """Профиль компании меняет владелец; блокировка модератором его не снимает."""
        if self.principal.member_role != MemberRole.OWNER:
            raise ForbiddenError("профиль компании меняет владелец")
        company = await self.company()
        changes = data.model_dump(exclude_unset=True, mode="json")
        for field, value in changes.items():
            if field == "name" and not value:
                continue
            setattr(company, field, value.strip() if isinstance(value, str) else value)
        company.description = company.description or ""
        await self.session.commit()
        return company

    async def list_vacancies(
        self, status: VacancyStatus | None, cursor: str | None, limit: int
    ) -> Page[Vacancy]:
        policy.ensure(self.principal, Action.VACANCY_READ)
        conditions = [Vacancy.status == status] if status else []
        return await self.vacancies.list_page(*conditions, cursor=cursor, limit=limit)

    async def get_vacancy(self, vacancy_id: uuid.UUID) -> Vacancy:
        vacancy = await self.vacancies.get_or_404(vacancy_id)
        policy.ensure(self.principal, Action.VACANCY_READ, vacancy)
        return vacancy

    async def create_vacancy(self, data: VacancyCreateIn) -> Vacancy:
        policy.ensure(self.principal, Action.VACANCY_WRITE)
        formats = data.work_formats or ([data.work_format] if data.work_format else [])
        vacancy = Vacancy(
            company_id=self.company_id,
            created_by=self.principal.user_id,
            **data.model_dump(exclude={"skills", "work_format", "work_formats"}),
            work_format=formats[0],
            work_formats=[format.value for format in formats],
        )
        vacancy.skills = await resolve_skills(self.skills, data.skills or [])
        await self.vacancies.add(vacancy)
        await self.session.commit()
        return vacancy

    async def update_vacancy(self, vacancy_id: uuid.UUID, data: VacancyUpdateIn) -> Vacancy:
        vacancy = await self._writable(vacancy_id)
        changes = data.model_dump(exclude_unset=True)
        # старое одиночное поле обновляет и список; явный null дойдёт до apply_fields — 422
        formats = changes.get("work_formats") or (
            [changes["work_format"]] if changes.get("work_format") else None
        )
        if formats:
            changes["work_format"], changes["work_formats"] = formats[0], [f.value for f in formats]
        apply_fields(vacancy, changes, _PLAIN_FIELDS)
        apply_salary(vacancy, changes)
        if data.skills is not None:
            vacancy.skills = await resolve_skills(self.skills, data.skills)
        await self.session.commit()
        return vacancy

    async def publish_vacancy(self, vacancy_id: uuid.UUID) -> Vacancy:
        """Публикация (и продление ещё на 14 дней) — только для одобренной компании."""
        vacancy = await self._writable(vacancy_id, for_update=True)
        policy.ensure(self.principal, Action.VACANCY_PUBLISH, vacancy)
        # Продление и повторная публикация не восстанавливают неизвестного автора.
        if (
            vacancy.status == VacancyStatus.DRAFT
            and vacancy.expires_at is None
            and vacancy.published_by is None
        ):
            vacancy.published_by = self.principal.user_id
        vacancy.status = VacancyStatus.ACTIVE
        vacancy.expires_at = datetime.now(UTC) + VACANCY_TTL
        await self.session.commit()
        return vacancy

    async def close_vacancy(self, vacancy_id: uuid.UUID) -> Vacancy:
        vacancy = await self._writable(vacancy_id)
        vacancy.status = VacancyStatus.CLOSED
        await self.session.commit()
        return vacancy

    async def delete_vacancy(self, vacancy_id: uuid.UUID) -> None:
        vacancy = await self._writable(vacancy_id)
        await self.vacancies.delete(vacancy)
        await self.session.commit()

    async def _writable(self, vacancy_id: uuid.UUID, *, for_update: bool = False) -> Vacancy:
        vacancy = (
            await self.vacancies.lock_or_404(vacancy_id)
            if for_update
            else await self.vacancies.get(vacancy_id)
        )
        if vacancy is None:
            raise NotFoundError("vacancy not found")
        policy.ensure(self.principal, Action.VACANCY_WRITE, vacancy)
        if vacancy.status == VacancyStatus.BLOCKED:
            raise InvalidStateError("вакансия заблокирована модератором")
        return vacancy
