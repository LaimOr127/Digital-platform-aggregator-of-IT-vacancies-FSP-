"""Контракт управления каталогом и выдачи адреса с действующим согласием."""

from datetime import UTC
from typing import Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    computed_field,
    field_validator,
)

from app.core.errors import ErrorBody
from app.models.recruiter_contacts import ContactChannelKind, ContactVisibility, RecipientKind


class CandidateContactPolicyOut(BaseModel):
    """Условия каталожного раскрытия на всех тарифах кандидата, включая Plus."""

    model_config = ConfigDict(frozen=True)

    owner_permission_required: Literal[True]
    list_per_minute: int
    reveal_per_minute: int


CANDIDATE_CONTACT_POLICY = CandidateContactPolicyOut(
    owner_permission_required=True, list_per_minute=60, reveal_per_minute=30
)


class RecipientConsentIn(BaseModel):
    """Пауза закрывает первое раскрытие. Видимость проверяется при каждом запросе."""

    model_config = ConfigDict(extra="forbid")

    accepting: StrictBool
    visibility: ContactVisibility


class ContactChannelIn(BaseModel):
    """При сохранении адреса владелец явно указывает все три разрешения."""

    model_config = ConfigDict(extra="forbid")

    address: str = Field(min_length=1, max_length=320)
    show_address: StrictBool
    relay_message: StrictBool
    notify: StrictBool


class ManagedChannelOut(BaseModel):
    channel: ContactChannelKind
    address: str
    show_address: bool
    relay_message: bool
    notify: bool


class ManagedRecipientOut(BaseModel):
    id: UUID
    kind: RecipientKind
    accepting: bool
    visibility: ContactVisibility
    channels: list[ManagedChannelOut]


class ContactQuotaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    limit: int | None = Field(ge=0)
    remaining: int | None = Field(ge=0)
    reset_at: AwareDatetime
    window_timezone: str = Field(validation_alias="timezone", serialization_alias="window_timezone")

    @field_validator("reset_at")
    @classmethod
    def utc_reset(cls, value: AwareDatetime) -> AwareDatetime:
        return value.astimezone(UTC)

    @computed_field
    @property
    def unlimited(self) -> bool:
        return self.limit is None


class RecipientPreviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: RecipientKind
    display_name: str = Field(description="Публичное название компании получателя.")
    previously_opened: bool
    channels: list[ContactChannelKind]


class ContactDirectoryOut(BaseModel):
    recipients: list[RecipientPreviewOut]
    quota: ContactQuotaOut


class RevealContactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: ContactChannelKind


class RevealedContactOut(BaseModel):
    recipient_id: UUID
    channel: ContactChannelKind
    address: str
    first_opening: bool
    quota: ContactQuotaOut


class ContactQuotaErrorBody(ErrorBody):
    code: Literal["contact_quota_exceeded"]
    quota: ContactQuotaOut


class ContactQuotaErrorOut(BaseModel):
    error: ContactQuotaErrorBody


class ContactRateErrorBody(ErrorBody):
    code: Literal["rate_limited"]


class ContactRateErrorOut(BaseModel):
    error: ContactRateErrorBody
