"""Вход, подтверждение привязки и разрешение импорта имеют отдельное серверное состояние."""

from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ProviderKey = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]


class IdentityDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExternalStartIn(IdentityDTO):
    provider: ProviderKey = Field(description="Ключ из серверного реестра провайдеров.")


class ExternalLoginIn(ExternalStartIn):
    next: str | None = Field(default=None, max_length=2048)

    @field_validator("next")
    @classmethod
    def internal_portal_path(cls, value: str | None) -> str | None:
        if value is None:
            return value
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


class ExternalChallengeOut(IdentityDTO):
    operation_id: UUID = Field(description="Одноразовая операция с серверной привязкой цели.")
    authorization_url: str = Field(description="Адрес авторизации настроенного провайдера.")


class ExternalProofIn(IdentityDTO):
    """Код и state, полученные при возврате. Issuer и subject проверяет сервер."""

    operation_id: UUID
    state: str = Field(min_length=1, max_length=2048, repr=False)
    code: str = Field(min_length=1, max_length=4096, repr=False)


class ExternalIdentityOut(IdentityDTO):
    identity_id: UUID
    provider: ProviderKey


class ImportGrantOut(IdentityDTO):
    provider: ProviderKey
    purpose: Literal["profile_import"]
