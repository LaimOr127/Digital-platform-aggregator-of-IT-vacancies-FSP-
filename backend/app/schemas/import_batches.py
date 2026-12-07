"""HTTP-контракт пакетного импорта в собственный профиль."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.schemas.candidate import Contacts

SourceKind = Literal["file", "fsp", "hh", "linkedin", "indeed", "boss_zhipin", "zhaopin", "51job"]
ProfileField = Literal[
    "full_name",
    "title",
    "about",
    "work_formats",
    "city",
    "relocation",
    "education",
    "salary_min",
    "salary_max",
    "skills",
    "custom_skills",
    "experience_years",
    "roles",
    "soft_skills",
    "contacts",
]
FieldValue = str | bool | int | float | list[str] | Contacts
ProfileVersion = Annotated[int, Field(strict=True, ge=0)]


class ImportDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImportItemIn(ImportDTO):
    item_id: UUID = Field(description="Стабильный ключ элемента, свой UUID на каждый файл.")
    kind: SourceKind


class ImportBatchIn(ImportDTO):
    items: list[ImportItemIn] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def unique_items(self):
        ids = [item.item_id for item in self.items]
        providers = [item.kind for item in self.items if item.kind != "file"]
        if len(set(ids)) != len(ids) or len(set(providers)) != len(providers):
            raise ValueError("Элемент или внешний источник выбран дважды")
        return self


class ImportSourceError(ImportDTO):
    code: Literal[
        "unavailable",
        "invalid_file",
        "consent_required",
        "consent_revoked",
        "not_linked",
        "upstream_unavailable",
        "rate_limited",
        "processing_failed",
    ]
    retryable: bool


class ImportItemOut(ImportItemIn):
    phase: Literal["awaiting_file", "queued", "running", "succeeded", "failed", "unavailable"]
    processed_count: int = Field(ge=0, description="Фактически обработанные записи.")
    error: ImportSourceError | None

    @model_validator(mode="after")
    def error_matches_phase(self):
        if (self.phase in {"failed", "unavailable"}) != (self.error is not None):
            raise ValueError("Ошибке источника должна соответствовать фаза")
        return self


class ImportVariantOut(ImportDTO):
    variant_id: UUID
    item_id: UUID = Field(description="Источник в items этого пакета.")
    value: FieldValue
    observed_at: AwareDatetime


class ImportFieldOut(ImportDTO):
    field: ProfileField
    current_value: FieldValue | None
    current_source: SourceKind | Literal["manual"] | None
    current_updated_at: AwareDatetime | None
    variants: list[ImportVariantOut]


class ImportBatchOut(ImportDTO):
    """Срез текущего профиля и уже полученных вариантов, включая частичный результат."""

    batch_id: UUID
    profile_version: ProfileVersion
    items: list[ImportItemOut]
    fields: list[ImportFieldOut]


class ImportSelection(ImportDTO):
    field: ProfileField
    variant_id: UUID


class ImportApplyIn(ImportDTO):
    expected_profile_version: ProfileVersion
    selections: list[ImportSelection] = Field(
        min_length=1, max_length=32, description="Только варианты этого поля из этого пакета."
    )

    @model_validator(mode="after")
    def unique_selection(self):
        if len({s.field for s in self.selections}) != len(self.selections) or len(
            {s.variant_id for s in self.selections}
        ) != len(self.selections):
            raise ValueError("Поле или вариант выбраны дважды")
        return self


class ImportApplyOut(ImportDTO):
    """Квитанция сохранения. Тот же ключ и тело возвращают исходную квитанцию."""

    batch_id: UUID
    profile_version: ProfileVersion
    applied: list[ImportSelection]


class ImportConflict(ImportDTO):
    code: Literal["profile_version_conflict", "idempotency_conflict", "invalid_state"]
    message: str


class ImportConflictOut(ImportDTO):
    """Ничего не записано. GET исходного пакета возвращает актуальный срез для выбора."""

    error: ImportConflict


class ImportSourceCapability(ImportDTO):
    kind: SourceKind
    available: bool = Field(description="Можно запустить пакетный импорт в текущем аккаунте.")
    reason: Literal[
        "available",
        "service_unavailable",
        "not_linked",
        "consent_required",
        "integration_disabled",
        "provider_access_unconfirmed",
    ]


class ImportCapabilities(ImportDTO):
    sources: list[ImportSourceCapability]
