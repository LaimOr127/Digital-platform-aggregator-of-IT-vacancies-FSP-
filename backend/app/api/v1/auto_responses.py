from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.api.deps import CipherDep, PrincipalDep, SessionDep, SettingsDep, require
from app.core.errors import AppError, ServiceUnavailableError
from app.repositories.base import Page
from app.repositories.candidates import CandidateProfileRepository
from app.services.access import Action
from app.services.auto_responses import (
    AutoResponseRules,
    AutoResponseService,
    EnableResult,
    JournalItem,
    PreviewResult,
)
from app.services.commercial import candidate_plus_active

router = APIRouter(
    prefix="/candidate/auto-responses",
    tags=["auto-responses"],
    dependencies=[require(Action.PROFILE_MANAGE_OWN)],
)
DAY_SECONDS = 86400


class AutoResponseStatus(BaseModel):
    daily_limit: int
    plus_active: bool
    profile_version: int


class PreviewIn(BaseModel):
    profile_version: int = Field(ge=1)
    rules: AutoResponseRules


class EnableIn(BaseModel):
    preview_id: UUID


def _daily_limit(session: SessionDep, settings: SettingsDep) -> int:
    if session.get_bind().dialect.name != "postgresql":
        return 0
    return settings.auto_response_daily_limit


@router.get("/status", operation_id="getAutoResponseStatus")
async def get_status(
    session: SessionDep, principal: PrincipalDep, settings: SettingsDep
) -> AutoResponseStatus:
    profile = await CandidateProfileRepository(session, principal.user_id).own_or_404()
    limit = _daily_limit(session, settings)
    return AutoResponseStatus(
        daily_limit=limit,
        plus_active=bool(limit) and await candidate_plus_active(session, principal.user_id),
        profile_version=profile.version,
    )


@router.post("/preview", operation_id="previewAutoResponse")
async def preview(
    data: PreviewIn, session: SessionDep, principal: PrincipalDep,
    settings: SettingsDep, cipher: CipherDep,
) -> PreviewResult:
    limit = _daily_limit(session, settings)
    if not limit:
        raise ServiceUnavailableError("Auto responses are disabled")
    if data.rules.budget_window_seconds != DAY_SECONDS or data.rules.budget_limit > limit:
        raise AppError("Auto response budget exceeds the daily limit")
    service = AutoResponseService(session, cipher)
    result = await service.preview(principal.user_id, data.rules, data.profile_version)
    await session.commit()
    return result


@router.post("/enable", operation_id="enableAutoResponse")
async def enable(
    data: EnableIn, session: SessionDep, principal: PrincipalDep,
    settings: SettingsDep, cipher: CipherDep,
) -> EnableResult:
    if not _daily_limit(session, settings):
        raise ServiceUnavailableError("Auto responses are disabled")
    result = await AutoResponseService(session, cipher).enable(principal.user_id, data.preview_id)
    await session.commit()
    return result


@router.post("/pause", status_code=204, operation_id="pauseAutoResponse")
async def pause(session: SessionDep, principal: PrincipalDep, cipher: CipherDep) -> None:
    await AutoResponseService(session, cipher).pause(principal.user_id)
    await session.commit()


@router.get("/journal", operation_id="getAutoResponseJournal")
async def journal(
    session: SessionDep, principal: PrincipalDep, cipher: CipherDep,
    cursor: str | None = Query(None, max_length=240),
) -> Page[JournalItem]:
    return await AutoResponseService(session, cipher).journal(principal.user_id, cursor)
