"""Session key management and paid, key-authenticated projections."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum
from typing import Annotated, Protocol
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader
from pydantic import ValidationError

from app.api.deps import PrincipalDep, SessionDep
from app.core.errors import (
    AppError,
    ErrorBody,
    ErrorOut,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    UnauthorizedError,
)
from app.models.enums import UserRole
from app.schemas.client_api import (
    ClientApplicationOut,
    ClientKeyOut,
    ClientPageOut,
    ClientProfileOut,
    ClientQuotaErrorBody,
    ClientQuotaErrorOut,
    ClientScope,
    ClientVacancyOut,
    IssueClientKeyIn,
    IssuedClientKeyOut,
)
from app.services.access import Principal

# On the integrated build use the provider's actual result, scope and exception identities.
try:
    from app.services.client_api import (
        ApiKeyInfo,
        ClientApiForbidden,
        ClientApiNotFound,
        ClientApiQuotaExceeded,
        ClientApiRead,
        ClientApiScope,
        ClientApiUnavailable,
        InvalidApiKey,
        IssuedApiKey,
    )
except ModuleNotFoundError as exc:
    if exc.name != "app.services.client_api":
        raise

    class ClientApiScope(IntEnum):
        CANDIDATE_PROFILE = 1
        CANDIDATE_APPLICATIONS = 2
        COMPANY_VACANCIES = 4
        COMPANY_APPLICATIONS = 8

    @dataclass(frozen=True)
    class ApiKeyInfo:
        id: UUID
        scopes: tuple[ClientApiScope, ...]
        created_at: datetime
        expires_at: datetime
        revoked_at: datetime | None

    @dataclass(frozen=True)
    class IssuedApiKey:
        key: ApiKeyInfo
        secret: str = field(repr=False)

    @dataclass(frozen=True)
    class ClientApiRead:
        items: tuple[Mapping[str, object], ...]
        total: int
        remaining: int
        resets_at: datetime

    class InvalidApiKey(Exception):
        pass

    class ClientApiForbidden(Exception):
        pass

    class ClientApiNotFound(Exception):
        pass

    class ClientApiQuotaExceeded(Exception):
        def __init__(self, resets_at: datetime) -> None:
            self.resets_at = resets_at

    class ClientApiUnavailable(Exception):
        pass


class ClientApiPort(Protocol):
    async def issue(
        self, principal: Principal, *, owner_id: UUID, scopes: Collection[ClientApiScope]
    ) -> IssuedApiKey: ...

    async def list_keys(
        self, principal: Principal, *, owner_id: UUID
    ) -> tuple[ApiKeyInfo, ...]: ...

    async def revoke(self, principal: Principal, *, owner_id: UUID, key_id: UUID) -> None: ...

    async def read(
        self,
        secret: str,
        *,
        scope: ClientApiScope,
        resource_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
        request_id: UUID | None = None,
    ) -> ClientApiRead: ...


def get_client_api(session: SessionDep) -> ClientApiPort:
    """Integration binds ClientApiService(session, policy=...) after policy acceptance."""
    raise ClientApiUnavailable


ServiceDep = Annotated[ClientApiPort, Depends(get_client_api)]
_credential = APIKeyHeader(name="X-API-Key", scheme_name="ClientApiKey", auto_error=False)
_KEYS = "/account/client-api/keys"
_READ = "/client-api"


class ClientApiRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def protected(request: Request):
            try:
                response = await handle(request)
            except InvalidApiKey:
                response = _error(UnauthorizedError("Недействительный клиентский ключ"))
            except ClientApiForbidden:
                response = _error(ForbiddenError("Операция недоступна"))
            except ClientApiNotFound:
                response = _error(NotFoundError("Ресурс недоступен"))
            except (ClientApiUnavailable, ResponseValidationError, ValidationError):
                response = _error(ServiceUnavailableError("Клиентский API недоступен"))
            except ClientApiQuotaExceeded as exc:
                payload = ClientQuotaErrorOut(
                    error=ClientQuotaErrorBody(
                        code="client_api_quota_exceeded",
                        message="Исчерпана квота",
                        resets_at=exc.resets_at,
                    )
                )
                response = JSONResponse(payload.model_dump(mode="json", exclude_none=True), 429)
            except RequestValidationError:
                # Field names in validation locations can contain arbitrary submitted strings.
                response = JSONResponse(
                    {"error": {"code": "validation_error", "message": "Некорректные данные"}}, 422
                )
            response.headers["Cache-Control"] = "no-store"
            return response

        return protected


def _error(error: AppError) -> JSONResponse:
    body = ErrorOut(error=ErrorBody(code=error.code, message=error.message))
    return JSONResponse(body.model_dump(exclude_none=True), error.status_code)


router = APIRouter(
    tags=["client API"],
    route_class=ClientApiRoute,
    responses={503: {"model": ErrorOut, "description": "Сервис клиентского API недоступен"}},
)
_PAID_RESPONSES = {
    401: {"model": ErrorOut, "description": "Ключ отсутствует, недействителен, истёк или отозван"},
    403: {"model": ErrorOut, "description": "Нет доступа к операции или актуального права D"},
    404: {"model": ErrorOut, "description": "Запись отсутствует или недоступна"},
    429: {"model": ClientQuotaErrorOut, "description": "Квота исчерпана до resets_at"},
}


def _owner(principal: Principal) -> UUID:
    if principal.role == UserRole.CANDIDATE:
        return principal.user_id
    if principal.role == UserRole.EMPLOYER and principal.company_id is not None:
        return principal.company_id
    raise ClientApiForbidden


def _metadata(key: ApiKeyInfo) -> ClientKeyOut:
    return ClientKeyOut(
        id=key.id,
        scopes=tuple(ClientScope[s.name] for s in key.scopes),
        created_at=key.created_at,
        expires_at=key.expires_at,
        revoked_at=key.revoked_at,
    )


@router.get(_KEYS, operation_id="listClientApiKeys")
async def list_keys(principal: PrincipalDep, service: ServiceDep) -> list[ClientKeyOut]:
    """Ключи активного кандидата или OWNER своей организации. Просмотр сохраняется
    при отключении тарифа или блокировке компании. Наличие ключа не подтверждает право D.
    """
    keys = await service.list_keys(principal, owner_id=_owner(principal))
    return [_metadata(key) for key in keys]


@router.post(
    _KEYS,
    operation_id="issueClientApiKey",
    status_code=201,
    responses={
        201: {"headers": {"Cache-Control": {"schema": {"type": "string", "const": "no-store"}}}}
    },
)
async def issue_key(
    data: IssueClientKeyIn,
    principal: PrincipalDep,
    service: ServiceDep,
) -> IssuedClientKeyOut:
    """Выпуск для своего аккаунта или OWNER одобренной организации по актуальному праву D.

    При потере ответа обновите список. Автоматический повтор выпустил бы ещё один ключ.
    """
    issued = await service.issue(
        principal,
        owner_id=_owner(principal),
        scopes=tuple(ClientApiScope[s.name] for s in data.scopes),
    )
    return IssuedClientKeyOut(key=_metadata(issued.key), secret=issued.secret)


@router.delete(_KEYS + "/{key_id}", operation_id="revokeClientApiKey", status_code=204)
async def revoke_key(key_id: UUID, principal: PrincipalDep, service: ServiceDep) -> None:
    """Отзыв своего ключа, включая отключённый тариф или заблокированную компанию.
    Доступен самому кандидату или OWNER организации. Повтор для своего ключа возвращает 204.
    """
    await service.revoke(principal, owner_id=_owner(principal), key_id=key_id)


def _secret(value: Annotated[str | None, Depends(_credential)]) -> str:
    if not value:
        raise InvalidApiKey
    return value


def _read(scope: ClientApiScope):
    async def authorized_projection(
        secret: Annotated[str, Depends(_secret)],
        service: ServiceDep,
        # FastAPI caches this server-generated ID within this request.
        request_id: Annotated[UUID, Depends(uuid4)],
        resource_id: Annotated[
            UUID | None, Query(description="ID в пределах видимой выборки")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> ClientApiRead:
        """Only the service can authorize a read, filter its records and consume quota."""
        return await service.read(
            secret,
            scope=scope,
            resource_id=resource_id,
            limit=limit,
            offset=offset,
            request_id=request_id,
        )

    return authorized_projection


for path, operation, scope, item, summary in (
    (
        "/candidate/profile",
        "getClientCandidateProfile",
        ClientApiScope.CANDIDATE_PROFILE,
        ClientProfileOut,
        "Собственный профиль кандидата",
    ),
    (
        "/candidate/applications",
        "listClientCandidateApplications",
        ClientApiScope.CANDIDATE_APPLICATIONS,
        ClientApplicationOut,
        "Статусы своих откликов и приглашений без отметки о просмотре",
    ),
    (
        "/company/vacancies",
        "listClientCompanyVacancies",
        ClientApiScope.COMPANY_VACANCIES,
        ClientVacancyOut,
        "Вакансии своей организации",
    ),
    (
        "/company/applications",
        "listClientCompanyApplications",
        ClientApiScope.COMPANY_APPLICATIONS,
        ClientApplicationOut,
        "Отклики своей организации",
    ),
):
    router.add_api_route(
        _READ + path,
        _read(scope),
        methods=["GET"],
        operation_id=operation,
        summary=summary,
        response_model=ClientPageOut[item],
        responses=_PAID_RESPONSES,
        description=f"Требуется действующий ключ со scope `{ClientScope[scope.name].value}` "
        "и актуальное право D. Для организации нужен OWNER с тем же членством и статус "
        "организации APPROVED. Записи партнёров и неподтверждённые записи "
        "исключены из выборки и total.",
    )
