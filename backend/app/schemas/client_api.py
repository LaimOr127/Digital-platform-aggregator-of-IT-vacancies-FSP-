"""Public client API contract. Only issuance can serialize the credential."""

from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.core.errors import ErrorBody
from app.models.enums import ApplicationDirection, ApplicationStatus, SearchStatus, VacancyStatus


class ClientScope(StrEnum):
    CANDIDATE_PROFILE = "candidate.profile"
    CANDIDATE_APPLICATIONS = "candidate.applications"
    COMPANY_VACANCIES = "company.vacancies"
    COMPANY_APPLICATIONS = "company.applications"


class IssueClientKeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scopes: set[ClientScope] = Field(min_length=1, max_length=4)


class ClientKeyOut(BaseModel):
    id: UUID
    scopes: tuple[ClientScope, ...]
    created_at: AwareDatetime
    expires_at: AwareDatetime = Field(description="Абсолютный срок действия ключа.")
    revoked_at: AwareDatetime | None = Field(description="Момент отзыва или null.")


class IssuedClientKeyOut(BaseModel):
    key: ClientKeyOut
    secret: str = Field(repr=False, description="Доступен только в ответе на выпуск.")


class ClientProfileOut(BaseModel):
    id: UUID
    version: int
    search_status: SearchStatus


class ClientVacancyOut(BaseModel):
    id: UUID
    title: str
    status: VacancyStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ClientApplicationOut(BaseModel):
    id: UUID
    direction: ApplicationDirection
    status: ApplicationStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime
    vacancy_id: UUID | None = Field(description="ID только подтверждённой видимой вакансии.")


class ClientPageOut[T](BaseModel):
    model_config = ConfigDict(from_attributes=True)

    items: tuple[T, ...]
    total: int = Field(ge=0, description="Число видимых записей до разбиения на страницы.")
    remaining: int = Field(ge=0, description="Остаток общей квоты субъекта после чтения.")
    resets_at: AwareDatetime


class ClientQuotaErrorBody(ErrorBody):
    resets_at: AwareDatetime


class ClientQuotaErrorOut(BaseModel):
    error: ClientQuotaErrorBody
