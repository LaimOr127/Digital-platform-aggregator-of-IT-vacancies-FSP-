"""Профиль кандидата: чтение и изменение только своего; имя и контакты шифруются."""

import json
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import FieldCipher, profile_field_context
from app.core.errors import InvalidStateError
from app.core.logging import get_logger
from app.core.timeutil import as_aware
from app.models import CandidateProfile
from app.repositories.candidates import CandidateProfileRepository, SkillRepository
from app.schemas.candidate import Contacts, ProfileOut, ProfileUpdateIn
from app.schemas.common import SkillOut
from app.services.access import Action, Principal, policy
from app.services.assessment.policy import CHANGE_COOLDOWN
from app.services.common import apply_fields, apply_salary, resolve_skills

log = get_logger(__name__)
_PLAIN_FIELDS = (
    "experience_years",
    "roles",
    "soft_skills",
    "title",
    "about",
    "grade",
    "work_formats",
    "city",
    "relocation",
    "education",
    "custom_skills",
    "is_hidden",
    "search_status",
    "show_fsp",
    "show_salary",
    "show_about",
)


def mark_profile_written(profile: CandidateProfile, fields: set[str]) -> None:
    profile.version += 1
    if fields.intersection(profile.import_provenance):
        profile.import_provenance = {
            field: origin
            for field, origin in profile.import_provenance.items()
            if field not in fields
        }


class CandidateService:
    def __init__(self, session: AsyncSession, principal: Principal, cipher: FieldCipher) -> None:
        policy.ensure(principal, Action.PROFILE_MANAGE_OWN)
        self.session = session
        self.cipher = cipher
        self.profiles = CandidateProfileRepository(session, owner_id=principal.user_id)
        self.skills = SkillRepository(session)

    async def get_profile(self) -> ProfileOut:
        return self.profile_out(await self.profiles.own_or_404())

    async def update_profile(self, data: ProfileUpdateIn) -> ProfileOut:
        profile = await self.profiles.own_or_404(for_update=True)
        edited = set(data.model_fields_set)
        if "contacts" in edited:
            before = self.profile_out(profile).contacts.model_dump()
            after = (data.contacts or Contacts()).model_dump()
            edited.update(f"contacts.{key}" for key in before if before[key] != after[key])
        await self.apply_update(profile, data)
        mark_profile_written(profile, edited)
        await self.session.commit()
        return self.profile_out(profile)

    async def apply_update(self, profile: CandidateProfile, data: ProfileUpdateIn) -> None:
        """Write fields on the caller's locked profile without committing the transaction."""
        changes = data.model_dump(exclude_unset=True)
        apply_fields(profile, changes, _PLAIN_FIELDS)
        apply_salary(profile, changes)
        if "full_name" in changes:
            profile.full_name_enc = self._encrypt(profile, "full_name", data.full_name)
        if "contacts" in changes:
            contacts = data.contacts or Contacts()
            profile.contacts_enc = self._encrypt(profile, "contacts", contacts.model_dump_json())
        if data.skills is not None:
            profile.skills = await resolve_skills(self.skills, data.skills)
        if data.specialization is not None and data.specialization != profile.specialization:
            # заявленная специализация — подсказка для опроса; подтверждённую категорию из профиля
            # (резюме, анкета ФСП) не сменить — только через опрос с ограничением по сроку
            if profile.confirmed_grade is not None:
                raise InvalidStateError("категория подтверждена тестом — сменить её можно в опросе")
            profile.specialization = data.specialization
        profile.last_activity_at = datetime.now(UTC)  # обновлённый профиль — актуальный

    def _encrypt(self, p: CandidateProfile, field: str, value: str | None) -> str | None:
        return self.cipher.encrypt(value, profile_field_context(field, p.user_id))

    def _decrypt(self, p: CandidateProfile, field: str, token: str | None) -> str | None:
        """Повреждённое значение (сменили ключ, подмена в БД) не ломает профиль навсегда:
        поле отдаётся пустым, кандидат может заполнить его заново; событие пишется в лог."""
        try:
            return self.cipher.decrypt(token, profile_field_context(field, p.user_id))
        except ValueError:
            log.warning("undecryptable field %s in profile %s", field, p.id)
            return None

    def profile_out(self, p: CandidateProfile) -> ProfileOut:
        contacts_raw = self._decrypt(p, "contacts", p.contacts_enc)
        return ProfileOut(
            anon_id=p.anon_id,
            full_name=self._decrypt(p, "full_name", p.full_name_enc),
            # сохранённые данные уже прошли валидацию при записи; правила могли ужесточиться
            contacts=Contacts.model_construct(**json.loads(contacts_raw))
            if contacts_raw
            else Contacts(),
            title=p.title,
            about=p.about,
            grade=p.grade,
            work_formats=p.work_formats or [],
            city=p.city,
            relocation=p.relocation,
            education=p.education,
            custom_skills=p.custom_skills or [],
            salary_min=p.salary_min,
            salary_max=p.salary_max,
            verification_tier=p.verification_tier,
            is_hidden=p.is_hidden,
            search_status=p.search_status,
            skills=[SkillOut.model_validate(s) for s in p.skills],
            specialization=p.specialization,
            confirmed_grade=p.confirmed_grade,
            category_change_at=as_aware(p.grade_confirmed_at) + CHANGE_COOLDOWN
            if p.confirmed_grade and p.grade_confirmed_at
            else None,
            assessment_score=p.assessment_score,
            experience_years=p.experience_years,
            industries=p.industries or [],
            roles=p.roles or [],
            soft_skills=p.soft_skills or [],
            show_fsp=p.show_fsp,
            show_salary=p.show_salary,
            show_about=p.show_about,
        )
