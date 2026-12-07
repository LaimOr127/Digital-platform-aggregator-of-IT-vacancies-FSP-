import uuid
from datetime import datetime

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, raiseload

from app.models import CandidateProfile, EmployerCompany, User, Vacancy
from app.models.auto_response import (
    AutoResponseEvent,
    AutoResponseIntent,
    AutoResponseSettings,
    AutoResponseVacancyFacts,
)
from app.models.enums import CompanyStatus, VacancyStatus
from app.repositories.base import OwnedRepository

PENDING = "pending"
SENT = "sent"
SKIPPED = "skipped"


class AutoResponseJournal(OwnedRepository[AutoResponseEvent]):
    model = AutoResponseEvent
    column = AutoResponseEvent.profile_id


class AutoResponseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def lock_user(self, actor_id: uuid.UUID) -> User | None:
        # NO KEY UPDATE orders against consent changes/deletion and permits manual writer FKs.
        return await self.session.get(
            User,
            actor_id,
            options=(load_only(User.id, User.role, User.is_active, User.consent_at),),
            with_for_update={"key_share": True},
            populate_existing=True,
        )

    async def lock_profile(self, actor_id: uuid.UUID) -> CandidateProfile | None:
        # Employer invitations may take a KEY SHARE for their application foreign key.
        return await self.session.scalar(
            select(CandidateProfile)
            .where(CandidateProfile.user_id == actor_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )

    async def lock_settings(self, profile_id: uuid.UUID) -> AutoResponseSettings | None:
        return await self.session.get(
            AutoResponseSettings, profile_id, with_for_update=True, populate_existing=True
        )

    async def usage(self, profile_id: uuid.UUID, window_start: datetime) -> tuple[int, int]:
        rows = await self.session.execute(
            select(AutoResponseIntent.state, func.count())
            .where(
                AutoResponseIntent.profile_id == profile_id,
                AutoResponseIntent.window_start == window_start,
            )
            .group_by(AutoResponseIntent.state)
        )
        counts = {state: count for state, count in rows}
        return counts.get(SENT, 0), counts.get(PENDING, 0)

    async def pending(self, profile_id: uuid.UUID) -> list[AutoResponseIntent]:
        rows = await self.session.scalars(
            select(AutoResponseIntent)
            .where(AutoResponseIntent.profile_id == profile_id, AutoResponseIntent.state == PENDING)
            .order_by(AutoResponseIntent.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return list(rows)

    async def claimable(self, now: datetime, limit: int) -> list[AutoResponseIntent]:
        rows = await self.session.scalars(
            select(AutoResponseIntent)
            .where(
                AutoResponseIntent.state == PENDING,
                AutoResponseIntent.next_attempt_at <= now,
                or_(
                    AutoResponseIntent.lease_until.is_(None), AutoResponseIntent.lease_until <= now
                ),
            )
            .order_by(AutoResponseIntent.next_attempt_at, AutoResponseIntent.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        return list(rows)

    def preview_vacancies(self, now: datetime) -> Select:
        return (
            select(Vacancy, AutoResponseVacancyFacts)
            .join(EmployerCompany, EmployerCompany.id == Vacancy.company_id)
            .outerjoin(AutoResponseVacancyFacts, AutoResponseVacancyFacts.vacancy_id == Vacancy.id)
            .where(
                Vacancy.is_itmatch_native.is_(True),
                Vacancy.status == VacancyStatus.ACTIVE,
                or_(Vacancy.expires_at.is_(None), Vacancy.expires_at > now),
                EmployerCompany.status == CompanyStatus.APPROVED,
            )
            .options(raiseload(Vacancy.skills))
            .order_by(Vacancy.created_at.desc(), Vacancy.id.desc())
        )

    async def lock_vacancy(
        self, vacancy_id: uuid.UUID
    ) -> tuple[Vacancy, EmployerCompany, AutoResponseVacancyFacts | None] | None:
        company_id = await self.session.scalar(
            select(Vacancy.company_id).where(Vacancy.id == vacancy_id)
        )
        if company_id is None:
            return None
        company = await self.session.get(
            EmployerCompany, company_id, with_for_update={"read": True}, populate_existing=True
        )
        vacancy = await self.session.get(
            Vacancy,
            vacancy_id,
            # The facts producer takes FOR UPDATE on the vacancy before writing.
            with_for_update={"read": True},
            options=(raiseload(Vacancy.skills),),
            populate_existing=True,
        )
        if company is None or vacancy is None or vacancy.company_id != company.id:
            return None
        facts = await self.session.get(
            AutoResponseVacancyFacts,
            vacancy_id,
            with_for_update={"read": True},
            populate_existing=True,
        )
        return vacancy, company, facts
