"""Executable supported operations; no scraping, identity linking or external applications."""

import uuid
from typing import Any

from app.core.config import Settings
from app.integrations.contact_channels import Channel
from app.models.enums import RecipientType
from app.schemas.profile_import import ProfileDraftOut
from app.services.outbox import Outbox
from app.services.profile_import import FspImportService
from app.services.resume.extract import extract_text
from app.services.source_capabilities import (
    CapabilityUnavailableError,
    Operation,
    Source,
    channel_capability,
    require_capability,
    source_capability,
)


def extract_source_text(source: Source, data: bytes, settings: Settings) -> str:
    """Only a user-supplied original file is parsed; native provider exports are not claimed."""
    require_capability(source_capability(source, Operation.FILE_TEXT, settings))
    return extract_text(data)


async def import_source_profile(
    source: Source,
    settings: Settings,
    *,
    fsp_import: FspImportService | None = None,
) -> ProfileDraftOut:
    capability = source_capability(source, Operation.PROFILE_IMPORT, settings)
    require_capability(capability)
    if fsp_import is None:
        raise CapabilityUnavailableError(
            capability.model_copy(
                update={
                    "available": False,
                    "reason": "Verified FSP import service is not configured",
                    "fields": (),
                }
            )
        )
    # Existing service enforces ownership, confirmed link, RLS and audit on every read.
    return await fsp_import.draft()


def enqueue_email_notification(
    outbox: Outbox,
    settings: Settings,
    kind: str,
    recipient_type: RecipientType,
    recipient_id: uuid.UUID,
    payload: dict[str, Any] | None = None,
) -> None:
    """Transaction-local queue write; delivery status remains the existing outbox's concern."""
    require_capability(channel_capability(Channel.EMAIL, Operation.NOTIFICATION_QUEUE, settings))
    outbox.enqueue(kind, recipient_type, recipient_id, payload)
