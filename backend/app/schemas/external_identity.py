"""Вход, подтверждение привязки и разрешение импорта имеют отдельное серверное состояние."""

from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
    model_validator,
)

from app.schemas.auth import MfaChallengeOut, TokenOut

ProviderKey = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]


class IdentityDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


def internal_portal_path(value: str) -> str:
    path = urlsplit(value).path
    if (
        not value.startswith("/")
        or value.startswith("//")
        or path.split("/")[1] not in {"app", "company", "admin"}
        or unquote(path) != path
        or "\\" in value
        or any(part in {".", ".."} for part in path.split("/"))
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise ValueError("Нужен внутренний путь портала")
    return value


PortalPath = Annotated[str, Field(max_length=2048), AfterValidator(internal_portal_path)]


class ExternalStartIn(IdentityDTO):
    provider: ProviderKey = Field(description="Ключ из серверного реестра провайдеров.")
    next: PortalPath | None = None


class ExternalLoginIn(ExternalStartIn):
    """Вход без привязки и без выдачи прав импорта."""


class ExternalLinkStartIn(ExternalStartIn):
    current_password: SecretStr = Field(min_length=1, max_length=128, exclude=True, repr=False)


class ExternalChallengeOut(IdentityDTO):
    operation_id: UUID = Field(description="Одноразовая операция с серверной привязкой цели.")
    authorization_url: HttpUrl = Field(description="Адрес авторизации настроенного провайдера.")


class ExternalProofIn(IdentityDTO):
    """Код и state, полученные при возврате. Issuer и subject проверяет сервер."""

    operation_id: UUID
    state: str = Field(min_length=1, max_length=2048, repr=False)
    code: str | None = Field(default=None, min_length=1, max_length=4096, repr=False)
    error: Literal["access_denied", "provider_error"] | None = None

    @model_validator(mode="after")
    def code_or_error(self):
        if (self.code is None) == (self.error is None):
            raise ValueError("Укажите один исход авторизации")
        return self


class ExternalIdentityOut(IdentityDTO):
    identity_id: UUID
    provider: ProviderKey


class ExternalLoginOut(IdentityDTO):
    result: TokenOut | MfaChallengeOut
    next: PortalPath = Field(description="Внутренний путь, проверенный для роли текущего аккаунта.")


class LocalImportGrantIn(IdentityDTO):
    provider: Literal["file", "fsp"]


class ImportGrantOut(IdentityDTO):
    grant_id: UUID
    provider: ProviderKey
    scope: Literal["import_profile"]


class ExternalLinkCompleteOut(ExternalIdentityOut):
    next: PortalPath


class ImportGrantCompleteOut(ImportGrantOut):
    next: PortalPath


class ExternalFlowDenied(IdentityDTO):
    code: Literal["external_authorization_denied"]
    message: Literal["Внешняя авторизация отклонена"] = "Внешняя авторизация отклонена"
    next: PortalPath = Field(description="Возврат только после проверки состояния операции.")


class ExternalFlowDeniedOut(IdentityDTO):
    error: ExternalFlowDenied
