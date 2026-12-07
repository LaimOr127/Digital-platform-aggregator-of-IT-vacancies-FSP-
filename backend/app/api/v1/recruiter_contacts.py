from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse

from app.api.deps import CipherDep, PrincipalDep, SessionDep
from app.core.errors import NotFoundError
from app.models.recruiter_contacts import ContactChannelKind, RecipientKind
from app.schemas.recruiter_contacts import (
    ContactChannelIn,
    ContactDirectoryOut,
    ContactQuotaErrorBody,
    ContactQuotaErrorOut,
    ContactQuotaOut,
    ManagedRecipientOut,
    RecipientConsentIn,
    RevealContactIn,
    RevealedContactOut,
)
from app.services.recruiter_contacts import ContactQuotaExceededError, RecruiterContactsService

router = APIRouter(tags=["recruiter contacts"])
_MANAGE = "/employer/recruiter-contacts/{kind}"
_DIRECTORY = "/candidate/vacancies/{vacancy_id}/recruiter-contacts"


def _service(
    session: SessionDep, principal: PrincipalDep, cipher: CipherDep, response: Response
) -> RecruiterContactsService:
    response.headers["Cache-Control"] = "no-store"
    return RecruiterContactsService(session, principal, cipher)


ServiceDep = Annotated[RecruiterContactsService, Depends(_service)]


@router.get(_MANAGE, operation_id="getRecruiterContacts")
async def get_recipient(kind: RecipientKind, service: ServiceDep) -> ManagedRecipientOut:
    recipient = await service.get_recipient(kind)
    if recipient is None:
        raise NotFoundError("Контакты ещё не настроены")
    return recipient


@router.put(_MANAGE + "/consent", operation_id="setRecruiterContactConsent")
async def set_consent(
    kind: RecipientKind, data: RecipientConsentIn, service: ServiceDep
) -> ManagedRecipientOut:
    return await service.set_consent(kind, accepting=data.accepting, visibility=data.visibility)


@router.put(_MANAGE + "/channels/{channel}", operation_id="upsertRecruiterContactChannel")
async def set_channel(
    kind: RecipientKind, channel: ContactChannelKind, data: ContactChannelIn, service: ServiceDep
) -> ManagedRecipientOut:
    return await service.set_channel(kind, channel, **data.model_dump())


@router.delete(_MANAGE + "/channels/{channel}", operation_id="removeRecruiterContactChannel")
async def remove_channel(
    kind: RecipientKind, channel: ContactChannelKind, service: ServiceDep
) -> ManagedRecipientOut:
    return await service.remove_channel(kind, channel)


@router.get(_DIRECTORY, operation_id="listVacancyRecruiterContacts")
async def list_recipients(vacancy_id: UUID, service: ServiceDep) -> ContactDirectoryOut:
    """Вернуть доступных получателей вакансии и квоту. Предпросмотр не расходует квоту."""
    recipients = await service.list_recipients(vacancy_id)
    quota = await service.get_quota()
    return ContactDirectoryOut(recipients=recipients, quota=quota)


@router.get("/candidate/recruiter-contacts/quota", operation_id="getRecruiterContactQuota")
async def get_quota(service: ServiceDep) -> ContactQuotaOut:
    return await service.get_quota()


@router.post(
    _DIRECTORY + "/{recipient_id}/reveal",
    operation_id="revealRecruiterContact",
    response_model=RevealedContactOut,
    responses={429: {"model": ContactQuotaErrorOut, "description": "Дневная квота исчерпана"}},
)
async def reveal_contact(
    vacancy_id: UUID, recipient_id: UUID, data: RevealContactIn, service: ServiceDep
) -> RevealedContactOut | JSONResponse:
    """Проверить контекст, видимость и разрешение на показ выбранного канала при каждом открытии."""
    try:
        return await service.open_contact(recipient_id, data.channel, vacancy_id=vacancy_id)
    except ContactQuotaExceededError as exc:
        error = ContactQuotaErrorOut(
            error=ContactQuotaErrorBody(code=exc.code, message=exc.message, quota=exc.quota)
        )
        return JSONResponse(
            error.model_dump(mode="json", by_alias=True, exclude_none=True),
            status_code=429,
            headers={"Cache-Control": "no-store"},
        )
