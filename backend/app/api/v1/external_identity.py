"""Раздельные цели внешней авторизации. Браузер передаёт только результат обмена."""

import secrets
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from app.api.deps import CipherDep, PrincipalDep, SessionDep, require
from app.api.v1.auth import AuthLimited, AuthServiceDep, _respond
from app.core.errors import (
    AppError,
    EmailNotVerifiedError,
    ErrorOut,
    ServiceUnavailableError,
    UnauthorizedError,
)
from app.models.enums import UserRole
from app.schemas.auth import MfaChallengeOut
from app.schemas.external_identity import (
    ExternalChallengeOut,
    ExternalFlowDeniedOut,
    ExternalIdentityOut,
    ExternalLinkCompleteOut,
    ExternalLoginIn,
    ExternalLoginOut,
    ExternalProofIn,
    ExternalStartIn,
    ImportGrantCompleteOut,
    ImportGrantOut,
    LocalImportGrantIn,
)
from app.services.access import Action, Principal
from app.services.enrollment import mfa_stamp

router = APIRouter(tags=["external identity"], responses={503: {"model": ErrorOut}})
LOGIN = "/auth/login/external"
LINK = "/account/identities"
GRANT = "/candidate/import/batches/grants"
Purpose = Literal["login", "link", "import_profile"]
OwnProfile = require(Action.PROFILE_MANAGE_OWN)
FLOW_ERRORS = {403: {"model": ExternalFlowDeniedOut | ErrorOut}}


@dataclass(frozen=True)
class VerifiedLogin:
    """Результат одноразового intent и поиска проверенной пары issuer/subject."""

    user_id: UUID
    next: str | None


class IdentityOperations(Protocol):
    async def begin(
        self,
        purpose: Purpose,
        data: ExternalStartIn,
        browser_binding: str,
    ) -> ExternalChallengeOut: ...
    async def login(
        self, data: ExternalProofIn, browser_binding: str
    ) -> VerifiedLogin | ExternalFlowDeniedOut: ...
    async def link(
        self, data: ExternalProofIn, browser_binding: str
    ) -> ExternalLinkCompleteOut | ExternalFlowDeniedOut: ...
    async def authorize_import(
        self, data: ExternalProofIn, browser_binding: str
    ) -> ImportGrantCompleteOut | ExternalFlowDeniedOut: ...
    async def list_methods(self) -> list[ExternalIdentityOut]: ...
    async def unlink(self, identity_id: UUID) -> None: ...
    async def grant(self, data: LocalImportGrantIn) -> ImportGrantOut: ...
    async def list_grants(self) -> list[ImportGrantOut]: ...
    async def revoke(self, grant_id: UUID) -> None: ...


def _operations(request, session, cipher, principal: Principal | None):
    factory = getattr(request.app.state, "external_identity_operations", None)
    return factory(session, principal, cipher) if factory is not None else None


def get_login_operations(
    request: Request, session: SessionDep, cipher: CipherDep
) -> IdentityOperations | None:
    return _operations(request, session, cipher, None)


def get_account_operations(
    request: Request,
    session: SessionDep,
    cipher: CipherDep,
    principal: PrincipalDep,
) -> IdentityOperations | None:
    return _operations(request, session, cipher, principal)


LoginDep = Annotated[IdentityOperations | None, Depends(get_login_operations)]
AccountDep = Annotated[IdentityOperations | None, Depends(get_account_operations)]


def _required(service: IdentityOperations | None) -> IdentityOperations:
    if service is None:
        raise ServiceUnavailableError("Сервис внешних подключений недоступен")
    return service


def _cookie(operation_id: UUID) -> str:
    return f"external_flow_{operation_id.hex}"


def _role_next(value: str | None, role: UserRole) -> str:
    home = {UserRole.ADMIN: "/admin", UserRole.CANDIDATE: "/app", UserRole.EMPLOYER: "/company"}[
        role
    ]
    if value and (value == home or value.startswith(home + "/")):
        return value
    return home


async def _begin(
    purpose: Purpose,
    data: ExternalStartIn,
    service: IdentityOperations | None,
    request: Request,
    response: Response,
) -> ExternalChallengeOut:
    binding = secrets.token_urlsafe(32)
    challenge = await _required(service).begin(purpose, data, binding)
    response.set_cookie(
        _cookie(challenge.operation_id),
        binding,
        path=request.url.path.removesuffix("/start") + "/complete",
        max_age=600,
        httponly=True,
        secure=request.app.state.settings.is_prod,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    return challenge


def _binding(request: Request, data: ExternalProofIn) -> str:
    binding = request.cookies.get(_cookie(data.operation_id))
    if not binding:
        raise AppError("Не удалось подтвердить состояние операции")
    return binding


def _finish(value, data, request, response):
    if isinstance(value, ExternalFlowDeniedOut):
        response = JSONResponse(value.model_dump(mode="json"), status_code=403)
        value = response
    response.headers["Cache-Control"] = "no-store"
    response.delete_cookie(_cookie(data.operation_id), path=request.url.path)
    return value


@router.post(LOGIN + "/start", operation_id="startExternalLogin", dependencies=[AuthLimited])
async def login_start(
    data: ExternalLoginIn, request: Request, response: Response, service: LoginDep
) -> ExternalChallengeOut:
    """Сохранить operation_id в текущей вкладке и перейти на authorization_url."""
    return await _begin("login", data, service, request, response)


@router.post(
    LOGIN + "/complete",
    operation_id="completeExternalLogin",
    dependencies=[AuthLimited],
    response_model=ExternalLoginOut,
    responses=FLOW_ERRORS,
)
async def login_complete(
    data: ExternalProofIn,
    request: Request,
    response: Response,
    service: LoginDep,
    auth: AuthServiceDep,
):
    """Callback-страница возвращает operation_id, state и code или безопасный error.
    Проверка одноразового intent предшествует выдаче сессии или локального MFA challenge.
    """
    proof = await _required(service).login(data, _binding(request, data))
    if isinstance(proof, ExternalFlowDeniedOut):
        return _finish(proof, data, request, response)
    user = await auth.users.get(proof.user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Вход недоступен")
    if not user.email_verified:
        raise EmailNotVerifiedError("Подтвердите почту текущего аккаунта")
    next_path = _role_next(proof.next, user.role)
    if user.role == UserRole.ADMIN:
        await auth.audit.record("auth.mfa_challenge", user.id)
        await auth.session.commit()
        result = MfaChallengeOut(
            mfa_token=auth.tokens.issue_mfa(user.id, mfa_stamp(user)), enrolled=user.totp_enabled
        )
    else:
        result = _respond(request, response, await auth.complete_login(user))
    return _finish(ExternalLoginOut(result=result, next=next_path), data, request, response)


@router.get(LINK, operation_id="listExternalIdentities")
async def list_identities(service: AccountDep) -> list[ExternalIdentityOut]:
    return await _required(service).list_methods()


@router.post(LINK + "/start", operation_id="startExternalLink")
async def link_start(
    data: ExternalStartIn,
    request: Request,
    response: Response,
    service: AccountDep,
    principal: PrincipalDep,
) -> ExternalChallengeOut:
    data.next = _role_next(data.next, principal.role)
    return await _begin("link", data, service, request, response)


@router.post(
    LINK + "/complete",
    operation_id="completeExternalLink",
    response_model=ExternalLinkCompleteOut,
    responses=FLOW_ERRORS,
)
async def link_complete(
    data: ExternalProofIn, request: Request, response: Response, service: AccountDep
):
    """Подтвердить владение в той же сессии и с той же целью. Занятый ключ даёт 409."""
    value = await _required(service).link(data, _binding(request, data))
    return _finish(value, data, request, response)


@router.delete(LINK + "/{identity_id}", operation_id="unlinkExternalIdentity", status_code=204)
async def unlink_identity(identity_id: UUID, service: AccountDep) -> None:
    """Отвязать свой метод входа. Удаление последнего рабочего метода даёт 409."""
    await _required(service).unlink(identity_id)


@router.get(GRANT, operation_id="listImportGrants", dependencies=[OwnProfile])
async def list_grants(service: AccountDep) -> list[ImportGrantOut]:
    return await _required(service).list_grants()


@router.post(
    GRANT, operation_id="createLocalImportGrant", dependencies=[OwnProfile], status_code=201
)
async def local_grant(data: LocalImportGrantIn, service: AccountDep) -> ImportGrantOut:
    """Явное согласие на свой файл или анкету ФСП. Привязка ФСП проверяется отдельно."""
    return await _required(service).grant(data)


@router.post(GRANT + "/start", operation_id="startImportGrant", dependencies=[OwnProfile])
async def grant_start(
    data: ExternalStartIn,
    request: Request,
    response: Response,
    service: AccountDep,
    principal: PrincipalDep,
) -> ExternalChallengeOut:
    data.next = _role_next(data.next, principal.role)
    return await _begin("import_profile", data, service, request, response)


@router.post(
    GRANT + "/complete",
    operation_id="completeImportGrant",
    dependencies=[OwnProfile],
    response_model=ImportGrantCompleteOut,
    responses=FLOW_ERRORS,
)
async def grant_complete(
    data: ExternalProofIn, request: Request, response: Response, service: AccountDep
):
    value = await _required(service).authorize_import(data, _binding(request, data))
    return _finish(value, data, request, response)


@router.delete(
    GRANT + "/{grant_id}",
    operation_id="revokeImportGrant",
    dependencies=[OwnProfile],
    status_code=204,
)
async def revoke_grant(grant_id: UUID, service: AccountDep) -> None:
    """Отозвать конкретное разрешение. Ранее подтверждённые поля профиля сохраняются."""
    await _required(service).revoke(grant_id)
