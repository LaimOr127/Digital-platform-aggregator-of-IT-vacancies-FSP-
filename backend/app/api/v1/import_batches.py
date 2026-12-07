"""Пакетный импорт владельца. Опрос GET доступен до завершения остальных элементов."""

from typing import Annotated, Protocol, get_args
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from fastapi.responses import JSONResponse

from app.api.deps import CipherDep, PrincipalDep, SessionDep, require
from app.core.errors import ErrorOut, ServiceUnavailableError
from app.schemas.import_batches import (
    ImportApplyIn,
    ImportApplyOut,
    ImportBatchIn,
    ImportBatchOut,
    ImportCapabilities,
    ImportConflictOut,
    ImportRetryIn,
    ImportSourceCapability,
    SourceKind,
)
from app.services.access import Action
from app.services.resume.extract import MAX_BYTES, UnsupportedResumeError

router = APIRouter(
    prefix="/candidate/import/batches",
    tags=["candidate"],
    dependencies=[require(Action.PROFILE_MANAGE_OWN)],
    responses={503: {"model": ErrorOut, "description": "Пакетный сервис недоступен"}},
)

WriteKey = Annotated[
    str,
    Header(alias="Idempotency-Key", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
]
CONFLICT = {409: {"model": ImportConflictOut, "description": "Запись отклонена целиком"}}


class BatchOperations(Protocol):
    """HTTP-проекция сервиса, привязанная к текущей сессии БД и её владельцу."""

    async def capabilities(self) -> ImportCapabilities: ...
    async def create(self, data: ImportBatchIn, key: str) -> ImportBatchOut | ImportConflictOut: ...
    async def read(self, batch_id: UUID) -> ImportBatchOut: ...
    async def upload(
        self,
        batch_id: UUID,
        item_id: UUID,
        expected_attempt_id: UUID,
        content: bytes,
        media_type: str,
    ) -> ImportBatchOut | ImportConflictOut: ...
    async def retry(
        self, batch_id: UUID, item_id: UUID, data: ImportRetryIn, key: str
    ) -> ImportBatchOut | ImportConflictOut: ...
    async def apply(
        self, batch_id: UUID, data: ImportApplyIn, key: str
    ) -> ImportApplyOut | ImportConflictOut: ...


def get_batch_operations(
    request: Request, session: SessionDep, principal: PrincipalDep, cipher: CipherDep
) -> BatchOperations | None:
    factory = getattr(request.app.state, "import_batch_operations", None)
    return factory(session, principal, cipher) if factory is not None else None


BatchDep = Annotated[BatchOperations | None, Depends(get_batch_operations)]


def _available(service: BatchDep) -> BatchOperations:
    if service is None:
        raise ServiceUnavailableError("Сервис пакетного импорта недоступен")
    return service


def _result[T](value: T | ImportConflictOut) -> T | JSONResponse:
    if isinstance(value, ImportConflictOut):
        return JSONResponse(value.model_dump(mode="json", exclude_none=True), status_code=409)
    return value


@router.get("/capabilities", operation_id="getImportBatchCapabilities")
async def capabilities(service: BatchDep) -> ImportCapabilities:
    if service is not None:
        return await service.capabilities()
    conditions = {
        "file": ["own_file", "local_import_consent"],
        "fsp": ["verified_fsp_link", "local_import_consent"],
        "hh": ["registered_app_and_applicant_permission"],
        "linkedin": ["separate_portability_product_and_region"],
        "indeed": ["ats_access_does_not_grant_profile_import"],
        "boss_zhipin": ["partner_access_and_format_unconfirmed"],
        "zhaopin": ["partner_access_and_format_unconfirmed"],
        "51job": ["direct_access_and_export_unconfirmed"],
    }
    return ImportCapabilities(
        sources=[
            ImportSourceCapability(
                kind=kind,
                available=False,
                reason="service_unavailable"
                if kind in {"file", "fsp"}
                else "provider_access_unconfirmed",
                formats=["pdf", "docx"] if kind == "file" else [],
                max_bytes=MAX_BYTES if kind == "file" else None,
                conditions=conditions[kind],
            )
            for kind in get_args(SourceKind)
        ]
    )


@router.post(
    "",
    operation_id="createImportBatch",
    status_code=201,
    response_model=ImportBatchOut,
    responses=CONFLICT,
)
async def create_batch(data: ImportBatchIn, key: WriteKey, service: BatchDep):
    """Выбрать источники. Для file/FSP требуется своё локальное согласие. Повтор с тем же
    ключом и выбором возобновляет пакет. Неудача одного элемента сохраняет результаты остальных.
    """
    return _result(await _available(service).create(data, key))


@router.get("/{batch_id}", operation_id="getImportBatch")
async def read_batch(batch_id: UUID, service: BatchDep) -> ImportBatchOut:
    """Перечитать согласованный срез по ID пакета. Выбор до apply хранится у клиента."""
    return await _available(service).read(batch_id)


@router.put(
    "/{batch_id}/items/{item_id}/file",
    operation_id="uploadImportBatchFile",
    response_model=ImportBatchOut,
    responses=CONFLICT,
)
async def upload_file(
    batch_id: UUID,
    item_id: UUID,
    service: BatchDep,
    expected_attempt_id: Annotated[UUID, Form()],
    file: Annotated[UploadFile, File(description="Свой PDF/DOCX, до 5242880 байт.")],
):
    """Повтор тех же байтов в той же попытке безопасен. Очередь и файл сохраняются атомарно."""
    operations = _available(service)
    content = await file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise UnsupportedResumeError("файл больше 5 МиБ")
    return _result(
        await operations.upload(
            batch_id,
            item_id,
            expected_attempt_id,
            content,
            file.content_type or "application/octet-stream",
        )
    )


@router.post(
    "/{batch_id}/items/{item_id}/retry",
    operation_id="retryImportBatchItem",
    response_model=ImportBatchOut,
    responses=CONFLICT,
)
async def retry_item(
    batch_id: UUID, item_id: UUID, data: ImportRetryIn, key: WriteKey, service: BatchDep
):
    """Повторить один источник. Для новой попытки файла требуется новый PUT."""
    return _result(await _available(service).retry(batch_id, item_id, data, key))


@router.post(
    "/{batch_id}/apply",
    operation_id="applyImportBatch",
    response_model=ImportApplyOut,
    responses=CONFLICT,
)
async def apply_batch(batch_id: UUID, data: ImportApplyIn, key: WriteKey, service: BatchDep):
    """Применить весь непустой выбор атомарно, в том числе до завершения других источников.
    Сначала вернуть сохранённую квитанцию повтора, затем проверить версии профиля и пакета.
    После 409 перечитать GET пакета и подтвердить новый выбор с новым ключом.
    """
    return _result(await _available(service).apply(batch_id, data, key))
