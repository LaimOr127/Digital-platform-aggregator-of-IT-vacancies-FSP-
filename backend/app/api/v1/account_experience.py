from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import PrincipalDep, SessionDep
from app.schemas.account_experience import (
    OnboardingEventIn,
    OnboardingOut,
    OnboardingPatch,
    PreferencesInitializePatch,
    PreferencesOut,
    PreferencesPatch,
)
from app.services.account_experience import AccountExperienceService

router = APIRouter(prefix="/account", tags=["account"])


def _service(session: SessionDep, principal: PrincipalDep) -> AccountExperienceService:
    return AccountExperienceService(session, principal)


ExperienceDep = Annotated[AccountExperienceService, Depends(_service)]


@router.get("/preferences", summary="Получить настройки своего аккаунта")
async def get_preferences(service: ExperienceDep) -> PreferencesOut:
    return await service.get_preferences()


@router.patch("/preferences", summary="Изменить настройки или перенести первый выбор")
async def patch_preferences(
    data: PreferencesPatch | PreferencesInitializePatch, service: ExperienceDep
) -> PreferencesOut:
    return await service.patch_preferences(data)


@router.get("/onboarding", summary="Получить шаги обучения своей роли")
async def get_onboarding(service: ExperienceDep) -> OnboardingOut:
    return await service.get_onboarding()


@router.patch("/onboarding", summary="Пропустить или возобновить обучение")
async def patch_onboarding(data: OnboardingPatch, service: ExperienceDep) -> OnboardingOut:
    return await service.patch_onboarding(data)


@router.post("/onboarding/actions", summary="Отметить действие в обучении своей роли")
async def record_onboarding_event(data: OnboardingEventIn, service: ExperienceDep) -> OnboardingOut:
    """Работодатель отмечает копирование ссылки на опубликованную вакансию своей компании.
    Кандидат отмечает открытие полученного ответа на свой отклик. Повтор идемпотентен.
    При несовместимой роли или отсутствии членства возвращается 403, при чужом,
    отсутствующем или неподходящем источнике — 404.
    """
    return await service.record_onboarding_event(data)
