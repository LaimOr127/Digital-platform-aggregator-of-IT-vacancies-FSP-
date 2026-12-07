"""HTTP-контракт пакетного импорта в собственный профиль."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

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
    "contacts.email",
    "contacts.phone",
    "contacts.telegram",
]
FieldValue = str | bool | int | float | list[str]


def _bigint(value: str) -> str:
    if int(value) > 2**63 - 1:
        raise ValueError("Версия выходит за пределы BIGINT")
    return value


Version = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,18})$"), AfterValidator(_bigint)]


class ImportDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImportItemIn(ImportDTO):
    item_id: UUID = Field(description="Стабильный ключ элемента, свой UUID на каждый файл.")
    kind: SourceKind
    consent_id: UUID | None = Field(
        default=None, description="Разрешение текущего пользователя, если его требует источник."
    )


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
    attempt_id: UUID
    state: Literal["awaiting_upload", "queued", "running", "succeeded", "failed", "unavailable"]
    phase: Literal["waiting", "reading", "parsing", "saving", "finished"]
    done: int = Field(ge=0, description="Фактически обработанные записи.")
    total: int | None = Field(default=None, ge=0)
    label: str = Field(max_length=120, description="Безопасная подпись элемента для владельца.")
    next_action: Literal["upload_file", "wait", "retry", "authorize", "none"]
    error: ImportSourceError | None

    @model_validator(mode="after")
    def error_matches_phase(self):
        if (self.state in {"failed", "unavailable"}) != (self.error is not None):
            raise ValueError("Ошибке источника должна соответствовать фаза")
        return self


class ImportVariantOut(ImportDTO):
    option_id: UUID
    item_id: UUID = Field(description="Источник в items этого пакета.")
    value: FieldValue
    imported_at: AwareDatetime
    source_updated_at: AwareDatetime | None


class ImportFieldOut(ImportDTO):
    field: ProfileField | Literal["grade", "specialization"]
    locked: bool
    current_value: FieldValue | None
    current_source: SourceKind | Literal["manual"] | None
    current_updated_at: AwareDatetime | None
    variants: list[ImportVariantOut]


class ImportBatchOut(ImportDTO):
    """Срез текущего профиля и уже полученных вариантов, включая частичный результат."""

    batch_id: UUID
    base_profile_version: Version | None = Field(
        default=None, description="Версия профиля на момент создания пакета, если она сохранена."
    )
    profile_version: Version = Field(description="Текущая версия профиля при чтении.")
    batch_version: Version
    items: list[ImportItemOut]
    fields: list[ImportFieldOut]

    @model_validator(mode="after")
    def coherent_options(self):
        items = {item.item_id for item in self.items}
        options = [option for field in self.fields for option in field.variants]
        if (
            len(items) != len(self.items)
            or len({field.field for field in self.fields}) != len(self.fields)
            or len({option.option_id for option in options}) != len(options)
            or any(option.item_id not in items for option in options)
        ):
            raise ValueError("Несогласованные источники или варианты в результате")
        return self


class ImportSelection(ImportDTO):
    field: ProfileField | Literal["grade", "specialization"]
    option_id: UUID


class ImportRetryIn(ImportDTO):
    expected_attempt_id: UUID


class ImportApplyIn(ImportDTO):
    expected_profile_version: Version
    expected_batch_version: Version
    selections: list[ImportSelection] = Field(
        min_length=1, max_length=32, description="Только варианты этого поля из этого пакета."
    )

    @model_validator(mode="after")
    def unique_selection(self):
        if len({s.field for s in self.selections}) != len(self.selections) or len(
            {s.option_id for s in self.selections}
        ) != len(self.selections):
            raise ValueError("Поле или вариант выбраны дважды")
        return self


class ImportApplyOut(ImportDTO):
    """Квитанция сохранения. Тот же ключ и тело возвращают исходную квитанцию."""

    batch_id: UUID
    profile_version: Version
    changed_fields: list[ProfileField]


class ImportConflict(ImportDTO):
    code: Literal[
        "idempotency_conflict",
        "stale_option",
        "locked_field",
        "import_source_state_conflict",
        "file_content_conflict",
        "invalid_state",
    ]
    message: str


class ProfileVersionConflict(ImportDTO):
    code: Literal["profile_version_conflict"]
    message: str
    current_profile_version: Version


class BatchVersionConflict(ImportDTO):
    code: Literal["batch_version_conflict"]
    message: str
    current_batch_version: Version


class ImportConflictOut(ImportDTO):
    """Ничего не записано. GET исходного пакета возвращает актуальный срез для выбора."""

    error: Annotated[
        ProfileVersionConflict | BatchVersionConflict | ImportConflict, Field(discriminator="code")
    ]


class ImportSourceCapability(ImportDTO):
    kind: SourceKind
    available: bool = Field(description="Можно запустить пакетный импорт в текущем аккаунте.")
    formats: list[Literal["pdf", "docx"]] = Field(default_factory=list)
    max_bytes: int | None = Field(default=None, gt=0)
    action: Literal["upload_file", "authorize", "link_fsp", "none"] = "none"
    conditions: list[
        Literal[
            "own_file",
            "local_import_consent",
            "verified_fsp_link",
            "registered_app_and_applicant_permission",
            "separate_portability_product_and_region",
            "ats_access_does_not_grant_profile_import",
            "partner_access_and_format_unconfirmed",
            "direct_access_and_export_unconfirmed",
        ]
    ] = Field(description="Условия источника для импорта собственного профиля.")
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
