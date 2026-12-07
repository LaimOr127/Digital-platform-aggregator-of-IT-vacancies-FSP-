"""Durable imports. The caller commits each mutation, including worker claims and admission."""

import base64
import hashlib
import json
import re
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import FieldCipher
from app.core.errors import AppError, ConflictError, ForbiddenError, NotFoundError
from app.core.timeutil import as_aware
from app.db.identity_scope import identity_scope
from app.models import (
    CandidateProfile,
    ProfileImportAttempt,
    ProfileImportBatch,
    ProfileImportItem,
    ProfileImportRequest,
    ProviderGrant,
    User,
)
from app.models.enums import UserRole
from app.repositories.audit import AuditRepository
from app.repositories.candidates import CandidateProfileRepository
from app.schemas.candidate import Contacts, ProfileUpdateIn
from app.services.access import Principal
from app.services.candidates import CandidateService
from app.services.resume.extract import MAX_BYTES, UnsupportedResumeError

IMPORT_KINDS = frozenset(
    ("file", "fsp", "hh", "linkedin", "indeed", "boss_zhipin", "zhaopin", "51job")
)
LOCAL_KINDS = frozenset(("file", "fsp"))
IMPORT_SCOPE = "import_profile"
NOTIFICATION_SCOPE = "notifications"
LEASE = timedelta(seconds=300)
CONTACT_FIELDS = frozenset(f"contacts.{name}" for name in Contacts.model_fields)
IMPORT_FIELDS = frozenset(ProfileUpdateIn.model_fields) - {
    "contacts",
    "is_hidden",
    "search_status",
    "show_fsp",
    "show_salary",
    "show_about",
}
_MEDIA_TYPES = {
    b"%PDF-": "application/pdf",
    b"PK\x03\x04": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
_VISIBLE_REVOKED = {"awaiting_upload", "queued", "running"}


class ImportNotFound(NotFoundError):
    pass


class ImportConflict(ConflictError):
    code = "import_source_state_conflict"


class ProfileVersionConflict(ConflictError):
    code = "import_profile_version_conflict"

    def __init__(self, current_version: int) -> None:
        self.current_version = current_version
        super().__init__()


class BatchVersionConflict(ConflictError):
    code = "import_batch_version_conflict"

    def __init__(self, current_version: int) -> None:
        self.current_version = current_version
        super().__init__()


class IdempotencyConflict(ConflictError):
    code = "import_idempotency_conflict"


class UploadConflict(ImportConflict):
    pass


class InvalidImport(AppError):
    status_code, code = 422, "invalid_import"


class SourceUnavailable(ImportConflict):
    code = "import_source_unavailable"


class GrantRequired(ForbiddenError):
    code = "provider_grant_required"


@dataclass(frozen=True)
class ImportItemSpec:
    item_id: uuid.UUID
    kind: str
    consent_id: uuid.UUID | None = None


@dataclass(frozen=True)
class GrantView:
    grant_id: uuid.UUID
    source_code: str
    scope: str
    identity_id: uuid.UUID | None
    granted_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class QueuedAttempt:
    actor_id: uuid.UUID
    batch_id: uuid.UUID
    item_id: uuid.UUID
    attempt_id: uuid.UUID
    kind: str


@dataclass(frozen=True)
class AttemptInput(QueuedAttempt):
    grant_id: uuid.UUID
    identity_id: uuid.UUID | None
    claim_token: uuid.UUID
    lease_expires_at: datetime
    content: bytes | None = field(repr=False)
    media_type: str | None


@dataclass(frozen=True)
class AttemptRef:
    item_id: uuid.UUID
    attempt_id: uuid.UUID
    status: str
    should_enqueue: bool


@dataclass(frozen=True)
class UploadReceipt(AttemptRef):
    media_type: str


@dataclass(frozen=True)
class ImportOption:
    option_id: uuid.UUID
    item_id: uuid.UUID
    attempt_id: uuid.UUID
    kind: str
    field_path: str
    value: Any = field(repr=False)
    attribution: dict = field(repr=False)
    observed_at: datetime
    applicable: bool


@dataclass(frozen=True)
class SourceView:
    item_id: uuid.UUID
    kind: str
    attempt_id: uuid.UUID
    status: str
    error_code: str | None
    retryable: bool


@dataclass(frozen=True)
class BatchView:
    batch_id: uuid.UUID
    profile_version: int
    batch_version: int
    sources: tuple[SourceView, ...]
    options: tuple[ImportOption, ...]
    current: dict = field(repr=False)
    provenance: dict = field(repr=False)


@dataclass(frozen=True)
class ApplyReceipt:
    batch_id: uuid.UUID
    profile_version: int
    batch_version: int
    applied_fields: tuple[str, ...]


def _grant_view(row: ProviderGrant) -> GrantView:
    return GrantView(
        row.id, row.source_code, row.scope, row.identity_id, row.granted_at, row.revoked_at
    )


class ProviderGrantService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def grant(
        self,
        actor_id: uuid.UUID,
        source_code: str,
        scope: str,
        *,
        identity_id: uuid.UUID | None = None,
    ) -> GrantView:
        if scope not in {IMPORT_SCOPE, NOTIFICATION_SCOPE} or not re.fullmatch(
            r"[a-z0-9_]{1,32}", source_code
        ):
            raise InvalidImport("invalid grant scope or provider")
        if scope == IMPORT_SCOPE and source_code not in IMPORT_KINDS:
            raise InvalidImport("invalid import source")
        if (source_code in LOCAL_KINDS) != (identity_id is None):
            raise GrantRequired()
        await self._lock_actor(actor_id)
        if identity_id is not None and not await self._owns_identity(
            actor_id, source_code, identity_id
        ):
            raise GrantRequired()
        row = await self.session.scalar(
            select(ProviderGrant).where(
                ProviderGrant.user_id == actor_id,
                ProviderGrant.source_code == source_code,
                ProviderGrant.scope == scope,
                ProviderGrant.identity_id == identity_id,
                ProviderGrant.revoked_at.is_(None),
            )
        )
        if row is None:
            row = ProviderGrant(
                user_id=actor_id,
                source_code=source_code,
                scope=scope,
                identity_id=identity_id,
            )
            self.session.add(row)
            await self.session.flush()
            await self._audit("granted", row)
        return _grant_view(row)

    async def revoke(self, actor_id: uuid.UUID, grant_id: uuid.UUID) -> GrantView:
        row = await self._lock(actor_id, grant_id)
        if row is None:
            raise ImportNotFound("grant not found")
        await self._revoke(row)
        return _grant_view(row)

    async def revoke_for_identity(self, actor_id: uuid.UUID, identity_id: uuid.UUID) -> None:
        rows = await self.session.scalars(
            select(ProviderGrant)
            .where(
                ProviderGrant.user_id == actor_id,
                ProviderGrant.identity_id == identity_id,
                ProviderGrant.revoked_at.is_(None),
            )
            .order_by(ProviderGrant.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        for row in rows:
            await self._revoke(row)

    async def list_grants(self, actor_id: uuid.UUID) -> tuple[GrantView, ...]:
        rows = await self.session.scalars(
            select(ProviderGrant)
            .where(ProviderGrant.user_id == actor_id)
            .order_by(ProviderGrant.granted_at, ProviderGrant.id)
        )
        return tuple(_grant_view(row) for row in rows)

    async def check_grant(self, actor_id: uuid.UUID, grant_id: uuid.UUID, scope: str) -> bool:
        """Check the specific issuance immediately before an external operation."""
        row = await self._lock(actor_id, grant_id)
        return row is not None and row.scope == scope and await self._active(row)

    async def _lock_actor(self, actor_id: uuid.UUID) -> None:
        if (
            await self.session.scalar(
                select(User.id).where(User.id == actor_id, User.is_active).with_for_update()
            )
            is None
        ):
            raise ImportNotFound("account not found")

    async def _lock(self, actor_id: uuid.UUID, grant_id: uuid.UUID) -> ProviderGrant | None:
        return await self.session.scalar(
            select(ProviderGrant)
            .where(
                ProviderGrant.user_id == actor_id,
                ProviderGrant.id == grant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def _current(
        self, actor_id: uuid.UUID, source_code: str, identity_id: uuid.UUID | None
    ) -> ProviderGrant | None:
        row = await self.session.scalar(
            select(ProviderGrant)
            .where(
                ProviderGrant.user_id == actor_id,
                ProviderGrant.source_code == source_code,
                ProviderGrant.scope == IMPORT_SCOPE,
                ProviderGrant.revoked_at.is_(None),
                ProviderGrant.identity_id == identity_id,
            )
            .order_by(ProviderGrant.granted_at.desc(), ProviderGrant.id)
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return row if row is not None and await self._active(row) else None

    async def _active(self, row: ProviderGrant) -> bool:
        return row.revoked_at is None and (
            row.source_code in LOCAL_KINDS
            if row.identity_id is None
            else await self._owns_identity(
                row.user_id, row.source_code, row.identity_id, grant_id=row.id
            )
        )

    async def _owns_identity(
        self,
        actor_id: uuid.UUID,
        source_code: str,
        identity_id: uuid.UUID,
        *,
        grant_id: uuid.UUID | None = None,
    ) -> bool:
        from app.models.account_identity import ExternalIdentity

        statement = select(ExternalIdentity.id).where(
            ExternalIdentity.id == identity_id,
            ExternalIdentity.user_id == actor_id,
            ExternalIdentity.provider == source_code,
        )
        if grant_id is None:
            return await self.session.scalar(statement) is not None
        async with identity_scope(self.session, grant_id=str(grant_id)):
            return await self.session.scalar(statement) is not None

    async def _revoke(self, row: ProviderGrant) -> None:
        if row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
            await self._audit("revoked", row)
            await self.session.flush()
            if row.scope == IMPORT_SCOPE:
                # A paused worker may never pick up a revoked file. Clear it in this transaction.
                await self.session.execute(
                    update(ProfileImportAttempt)
                    .where(
                        ProfileImportAttempt.grant_id == row.id,
                        ProfileImportAttempt.is_current,
                        ProfileImportAttempt.status.in_(_VISIBLE_REVOKED),
                    )
                    .values(
                        status="revoked",
                        finished_at=row.revoked_at,
                        upload_enc=None,
                        claim_token=None,
                        lease_expires_at=None,
                        admitted_at=None,
                    )
                )

    async def _audit(self, action: str, row: ProviderGrant) -> None:
        await AuditRepository(self.session).record(
            f"provider_grant.{action}",
            row.user_id,
            "provider_grant",
            row.id,
            {"scope": row.scope, "source_code": row.source_code},
        )


def _fingerprint(payload: object) -> str:
    value = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(value.encode()).hexdigest()


def _context(attempt: ProfileImportAttempt, field_name: str) -> bytes:
    return f"profile_import.{field_name}:{attempt.batch_id}:{attempt.item_id}:{attempt.id}".encode()


def _can_select(path: str, profile: CandidateProfile) -> bool:
    return profile.confirmed_grade is None or path not in {"grade", "specialization"}


def _source_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    fields = {key: value for key, value in data.items() if key in IMPORT_FIELDS | CONTACT_FIELDS}
    if isinstance(contacts := data.get("contacts"), Mapping):
        fields.update((path, contacts.get(path.split(".")[1])) for path in CONTACT_FIELDS)
    if isinstance(fields.get("skills"), list):
        fields["skills"] = [
            value.get("slug") if isinstance(value, Mapping) else value for value in fields["skills"]
        ]
    if "custom_skills" not in fields and data.get("unknown_skills"):
        fields["custom_skills"] = data["unknown_skills"]
    valid = {}
    for path, value in fields.items():
        if value is None or value == [] or (isinstance(value, str) and not value.strip()):
            continue
        try:
            if path in CONTACT_FIELDS:
                name = path.split(".")[1]
                value = Contacts.model_validate({name: value}).model_dump(mode="json")[name]
            else:
                value = ProfileUpdateIn.model_validate({path: value}).model_dump(mode="json")[path]
            if value is not None:
                valid[path] = value
        except ValidationError:
            continue
    return valid


class ProfileImportBatchService:
    def __init__(self, session: AsyncSession, cipher: FieldCipher) -> None:
        self.session = session
        self.cipher = cipher
        self.grants = ProviderGrantService(session)

    async def create(
        self,
        actor_id: uuid.UUID,
        items: Sequence[ImportItemSpec],
        *,
        idempotency_key: str,
        available_kinds: Collection[str],
    ) -> BatchView:
        profile = await self._profile(actor_id)
        digest = _fingerprint(
            [
                (str(item.item_id), item.kind, str(item.consent_id) if item.consent_id else None)
                for item in items
            ]
        )
        previous = await self._replay(profile.id, "create", idempotency_key, digest)
        if previous is not None:
            return await self.get(actor_id, uuid.UUID(previous["batch_id"]))
        if (
            not items
            or len({item.item_id for item in items}) != len(items)
            or any(item.kind not in IMPORT_KINDS for item in items)
        ):
            raise InvalidImport("invalid import items")
        batch = ProfileImportBatch(profile_id=profile.id)
        self.session.add(batch)
        await self.session.flush()
        sources = [
            ProfileImportItem(batch_id=batch.id, item_id=spec.item_id, kind=spec.kind)
            for spec in items
        ]
        self.session.add_all(sources)
        await self.session.flush()
        # Use a stable lock order when a batch requires grants for several sources.
        for spec, source in sorted(
            zip(items, sources, strict=True),
            key=lambda pair: (pair[0].kind, str(pair[0].consent_id)),
        ):
            grant = None
            if spec.consent_id is not None:
                grant = await self.grants._lock(actor_id, spec.consent_id)
                if grant is None or grant.source_code != source.kind or grant.scope != IMPORT_SCOPE:
                    grant = None
            elif source.kind in LOCAL_KINDS and source.kind in available_kinds:
                grant = await self.grants._current(actor_id, source.kind, None)
            await self._new_attempt(source, available_kinds, grant)
        self._record(profile.id, "create", idempotency_key, digest, {"batch_id": str(batch.id)})
        await self.session.flush()
        return await self._view(profile, batch)

    async def get(self, actor_id: uuid.UUID, batch_id: uuid.UUID) -> BatchView:
        profile = await self._profile(actor_id)
        batch = await self._batch(actor_id, batch_id)
        return await self._view(profile, batch)

    async def put_file(
        self,
        actor_id: uuid.UUID,
        batch_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        expected_attempt_id: uuid.UUID,
        content: bytes,
        media_type: str,
    ) -> UploadReceipt:
        await self._batch(actor_id, batch_id)
        item, attempt = await self._attempt(batch_id, item_id)
        if item.kind != "file" or attempt.id != expected_attempt_id:
            raise ImportConflict()
        if len(content) > MAX_BYTES or not content:
            raise UnsupportedResumeError()
        digest = hashlib.sha256(content).hexdigest()
        if attempt.upload_digest is not None:
            if digest != attempt.upload_digest:
                raise UploadConflict()
            return UploadReceipt(item_id, attempt.id, "queued", False, attempt.upload_media_type)
        detected = next(
            (mime for magic, mime in _MEDIA_TYPES.items() if content.startswith(magic)), None
        )
        if detected is None or media_type not in {detected, "", "application/octet-stream"}:
            raise UnsupportedResumeError()
        if attempt.status != "awaiting_upload":
            raise ImportConflict()
        if await self._attempt_grant(actor_id, attempt) is None:
            raise GrantRequired()
        attempt.upload_digest = digest
        attempt.upload_media_type = detected
        attempt.upload_enc = self.cipher.encrypt(
            base64.b64encode(content).decode(), _context(attempt, "file")
        )
        attempt.status = "queued"
        await self.session.flush()
        return UploadReceipt(item_id, attempt.id, "queued", True, detected)

    async def retry(
        self,
        actor_id: uuid.UUID,
        batch_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        expected_attempt_id: uuid.UUID,
        idempotency_key: str,
        available_kinds: Collection[str],
    ) -> AttemptRef:
        profile = await self._profile(actor_id)
        batch = await self._batch(actor_id, batch_id)
        digest = _fingerprint([str(batch_id), str(item_id), str(expected_attempt_id)])
        previous = await self._replay(profile.id, "retry", idempotency_key, digest)
        if previous is not None:
            return AttemptRef(item_id, uuid.UUID(previous["attempt_id"]), previous["status"], False)
        item, attempt = await self._attempt(batch_id, item_id)
        if attempt.id != expected_attempt_id:
            raise ImportConflict()
        if item.kind not in available_kinds:
            raise SourceUnavailable()
        origin = (
            await self.session.get(ProviderGrant, attempt.grant_id) if attempt.grant_id else None
        )
        if item.kind not in LOCAL_KINDS and (
            origin is None or origin.user_id != actor_id or origin.identity_id is None
        ):
            raise GrantRequired()
        identity_id = origin.identity_id if origin is not None else None
        grant = await self.grants._current(actor_id, item.kind, identity_id)
        if grant is None:
            raise GrantRequired()
        self._discard(batch, attempt, "superseded")
        attempt.is_current = False
        await self.session.flush()
        created = await self._new_attempt(item, available_kinds, grant)
        self._record(
            profile.id,
            "retry",
            idempotency_key,
            digest,
            {
                "attempt_id": str(created.id),
                "status": created.status,
            },
        )
        await self.session.flush()
        return AttemptRef(item_id, created.id, created.status, created.status == "queued")

    async def cancel(
        self,
        actor_id: uuid.UUID,
        batch_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        expected_attempt_id: uuid.UUID,
    ) -> None:
        batch = await self._batch(actor_id, batch_id)
        _, attempt = await self._attempt(batch_id, item_id)
        if attempt.id != expected_attempt_id:
            raise ImportConflict()
        if attempt.status != "cancelled":
            self._discard(batch, attempt, "cancelled")
            await self.session.flush()

    async def list_queued_attempts(
        self,
        *,
        limit: int = 100,
        paused_kinds: Collection[str] = (),
    ) -> tuple[QueuedAttempt, ...]:
        attempt, batch, item, profile = (
            ProfileImportAttempt,
            ProfileImportBatch,
            ProfileImportItem,
            CandidateProfile,
        )
        rows = await self.session.execute(
            select(profile.user_id, batch.id, item.item_id, attempt.id, item.kind)
            .select_from(attempt)
            .join(item, and_(item.batch_id == attempt.batch_id, item.item_id == attempt.item_id))
            .join(batch, batch.id == attempt.batch_id)
            .join(profile, profile.id == batch.profile_id)
            .join(User, User.id == profile.user_id)
            .where(
                User.is_active,
                User.role == UserRole.CANDIDATE,
                attempt.is_current,
                item.kind.not_in(paused_kinds),
                or_(
                    attempt.status == "queued",
                    and_(
                        attempt.status == "running", attempt.lease_expires_at <= datetime.now(UTC)
                    ),
                ),
            )
            .order_by(attempt.created_at, attempt.id)
            .limit(max(1, min(limit, 100)))
        )
        return tuple(QueuedAttempt(*row) for row in rows)

    async def start_attempt(
        self,
        actor_id: uuid.UUID,
        batch_id: uuid.UUID,
        item_id: uuid.UUID,
        attempt_id: uuid.UUID,
        *,
        paused: bool = False,
    ) -> AttemptInput | None:
        batch = await self._batch(actor_id, batch_id)
        item, attempt = await self._attempt(batch_id, item_id)
        now = datetime.now(UTC)
        expired = attempt.status == "running" and as_aware(attempt.lease_expires_at) <= now
        if attempt.id != attempt_id or not (attempt.status == "queued" or expired):
            return None
        grant = await self._attempt_grant(actor_id, attempt)
        if grant is None:
            self._discard(batch, attempt, "revoked")
            await self.session.flush()
            return None
        if paused:
            return None
        attempt.claim_token = uuid.uuid4()
        attempt.lease_expires_at = datetime.now(UTC) + LEASE
        attempt.admitted_at = None
        attempt.status = "running"
        content = None
        if item.kind == "file":
            await self.session.refresh(attempt, ["upload_enc"])
            encrypted = self.cipher.decrypt(attempt.upload_enc, _context(attempt, "file"))
            if encrypted is None:
                self._discard(batch, attempt, "failed")
                attempt.error_code = "upload_missing"
                attempt.retryable = True
                await self.session.flush()
                return None
            content = base64.b64decode(encrypted)
        await self.session.flush()
        return AttemptInput(
            actor_id,
            batch_id,
            item_id,
            attempt.id,
            item.kind,
            grant.id,
            grant.identity_id,
            attempt.claim_token,
            attempt.lease_expires_at,
            content,
            attempt.upload_media_type,
        )

    async def check_attempt(
        self,
        actor_id: uuid.UUID,
        batch_id: uuid.UUID,
        item_id: uuid.UUID,
        attempt_id: uuid.UUID,
        claim_token: uuid.UUID,
        *,
        paused: bool = False,
    ) -> bool:
        batch = await self._batch(actor_id, batch_id)
        _, attempt = await self._attempt(batch_id, item_id)
        if attempt.admitted_at is not None or not await self._live_claim(
            actor_id, batch, attempt, attempt_id, claim_token, paused
        ):
            return False
        attempt.admitted_at = datetime.now(UTC)
        await self.session.flush()
        return True

    async def finish_attempt(
        self,
        actor_id: uuid.UUID,
        batch_id: uuid.UUID,
        item_id: uuid.UUID,
        attempt_id: uuid.UUID,
        claim_token: uuid.UUID,
        *,
        data: Mapping[str, Any] | None = None,
        attribution: dict | None = None,
        error_code: str | None = None,
        retryable: bool = False,
        paused: bool = False,
    ) -> bool:
        batch = await self._batch(actor_id, batch_id)
        _, attempt = await self._attempt(batch_id, item_id)
        if not await self._live_claim(actor_id, batch, attempt, attempt_id, claim_token, paused):
            return False
        if attempt.admitted_at is None:
            return False
        if (data is None) == (error_code is None):
            raise InvalidImport("expected exactly one source outcome")
        self._discard(batch, attempt, "failed" if error_code is not None else "succeeded")
        if error_code is not None:
            attempt.error_code = (
                error_code if re.fullmatch(r"[a-z0-9_]{1,64}", error_code) else "source_failed"
            )
            attempt.retryable = retryable
        else:
            fields = _source_fields(data)
            if fields:
                options = {path: [str(uuid.uuid4()), value] for path, value in fields.items()}
                result = json.dumps(
                    {"options": options, "attribution": attribution or {}}, allow_nan=False
                )
                attempt.options_enc = self.cipher.encrypt(result, _context(attempt, "options"))
                batch.version += 1
        await self.session.flush()
        return True

    async def apply(
        self,
        actor_id: uuid.UUID,
        batch_id: uuid.UUID,
        *,
        expected_profile_version: int,
        expected_batch_version: int,
        selections: Mapping[str, uuid.UUID],
        idempotency_key: str,
    ) -> ApplyReceipt:
        profile = await self._profile(actor_id)
        batch = await self._batch(actor_id, batch_id)
        digest = _fingerprint(
            [
                str(batch_id),
                expected_profile_version,
                expected_batch_version,
                {path: str(option_id) for path, option_id in selections.items()},
            ]
        )
        previous = await self._replay(profile.id, "apply", idempotency_key, digest)
        if previous is not None:
            return ApplyReceipt(
                batch.id,
                previous["profile_version"],
                previous["batch_version"],
                tuple(previous["applied_fields"]),
            )
        if profile.version != expected_profile_version:
            raise ProfileVersionConflict(profile.version)
        if batch.version != expected_batch_version:
            raise BatchVersionConflict(batch.version)
        if not selections:
            raise InvalidImport("choose at least one field")
        view = await self._view(profile, batch)
        options = {option.option_id: option for option in view.options if option.applicable}
        changes: dict[str, Any] = {}
        contacts: dict[str, Any] = {}
        provenance = dict(profile.import_provenance)
        for path, option_id in selections.items():
            option = options.get(option_id)
            if option is None or path != option.field_path:
                raise InvalidImport("invalid source option")
            if path in CONTACT_FIELDS:
                contacts[path.split(".")[1]] = option.value
            else:
                changes[path] = option.value
            provenance[path] = {
                "batch_id": str(batch.id),
                "item_id": str(option.item_id),
                "kind": option.kind,
                "attempt_id": str(option.attempt_id),
                "option_id": str(option.option_id),
                "observed_at": option.observed_at.isoformat(),
            }
        candidate = self._candidate(actor_id)
        if contacts:
            current = candidate.profile_out(profile).contacts.model_dump()
            changes["contacts"] = {**current, **contacts}
        try:
            parsed = ProfileUpdateIn.model_validate(changes)
        except ValidationError as exc:
            raise InvalidImport("invalid field combination") from exc
        await candidate.apply_update(profile, parsed)
        profile.import_provenance = provenance
        profile.version += 1
        applied_fields = tuple(sorted(selections))
        self._record(
            profile.id,
            "apply",
            idempotency_key,
            digest,
            {
                "profile_version": profile.version,
                "batch_version": batch.version,
                "applied_fields": list(applied_fields),
            },
        )
        await self.session.flush()
        return ApplyReceipt(batch.id, profile.version, batch.version, applied_fields)

    def _candidate(self, actor_id: uuid.UUID) -> CandidateService:
        return CandidateService(self.session, Principal(actor_id, UserRole.CANDIDATE), self.cipher)

    async def _profile(self, actor_id: uuid.UUID) -> CandidateProfile:
        active = await self.session.scalar(
            select(User.id).where(
                User.id == actor_id, User.is_active, User.role == UserRole.CANDIDATE
            )
        )
        if active is None:
            raise ImportNotFound("profile not found")
        return await CandidateProfileRepository(self.session, actor_id).own_or_404(for_update=True)

    async def _batch(self, actor_id: uuid.UUID, batch_id: uuid.UUID) -> ProfileImportBatch:
        batch = await self.session.scalar(
            select(ProfileImportBatch)
            .join(CandidateProfile, CandidateProfile.id == ProfileImportBatch.profile_id)
            .join(User, User.id == CandidateProfile.user_id)
            .where(
                ProfileImportBatch.id == batch_id,
                CandidateProfile.user_id == actor_id,
                User.is_active,
                User.role == UserRole.CANDIDATE,
            )
            .with_for_update(of=ProfileImportBatch)
            .execution_options(populate_existing=True)
        )
        if batch is None:
            raise ImportNotFound("import batch not found")
        return batch

    async def _attempt(
        self, batch_id: uuid.UUID, item_id: uuid.UUID
    ) -> tuple[ProfileImportItem, ProfileImportAttempt]:
        row = (
            await self.session.execute(
                select(ProfileImportItem, ProfileImportAttempt)
                .join(
                    ProfileImportAttempt,
                    and_(
                        ProfileImportAttempt.batch_id == ProfileImportItem.batch_id,
                        ProfileImportAttempt.item_id == ProfileImportItem.item_id,
                    ),
                )
                .where(
                    ProfileImportItem.batch_id == batch_id,
                    ProfileImportItem.item_id == item_id,
                    ProfileImportAttempt.is_current,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            raise ImportNotFound("import item not found")
        return row[0], row[1]

    async def _new_attempt(
        self,
        item: ProfileImportItem,
        available_kinds: Collection[str],
        grant: ProviderGrant | None,
    ) -> ProfileImportAttempt:
        if item.kind not in available_kinds:
            status = "unavailable"
        elif grant is None:
            status = "consent_required"
        elif not await self.grants._active(grant):
            status = "revoked"
        else:
            status = "awaiting_upload" if item.kind == "file" else "queued"
        attempt = ProfileImportAttempt(
            batch_id=item.batch_id,
            item_id=item.item_id,
            grant_id=grant.id if grant else None,
            status=status,
        )
        self.session.add(attempt)
        await self.session.flush()
        return attempt

    async def _attempt_grant(
        self, actor_id: uuid.UUID, attempt: ProfileImportAttempt
    ) -> ProviderGrant | None:
        if attempt.grant_id is None:
            return None
        row = await self.grants._lock(actor_id, attempt.grant_id)
        if row is None or row.scope != IMPORT_SCOPE or not await self.grants._active(row):
            return None
        return row

    def _discard(
        self,
        batch: ProfileImportBatch,
        attempt: ProfileImportAttempt,
        status: str,
    ) -> None:
        if attempt.options_enc is not None:
            batch.version += 1
        attempt.status = status
        attempt.finished_at = datetime.now(UTC)
        attempt.upload_enc = None
        attempt.options_enc = None
        attempt.claim_token = None
        attempt.lease_expires_at = None
        attempt.admitted_at = None
        attempt.error_code = None
        attempt.retryable = False

    async def _live_claim(
        self,
        actor_id: uuid.UUID,
        batch: ProfileImportBatch,
        attempt: ProfileImportAttempt,
        attempt_id: uuid.UUID,
        claim_token: uuid.UUID,
        paused: bool,
    ) -> bool:
        if (
            attempt.id != attempt_id
            or attempt.status != "running"
            or attempt.claim_token != claim_token
        ):
            return False
        if await self._attempt_grant(actor_id, attempt) is None:
            self._discard(batch, attempt, "revoked")
            await self.session.flush()
            return False
        return not paused and as_aware(attempt.lease_expires_at) > datetime.now(UTC)

    async def _view(self, profile: CandidateProfile, batch: ProfileImportBatch) -> BatchView:
        rows = await self.session.execute(
            select(ProfileImportItem, ProfileImportAttempt, ProviderGrant.revoked_at)
            .join(
                ProfileImportAttempt,
                and_(
                    ProfileImportAttempt.batch_id == ProfileImportItem.batch_id,
                    ProfileImportAttempt.item_id == ProfileImportItem.item_id,
                ),
            )
            .outerjoin(ProviderGrant, ProviderGrant.id == ProfileImportAttempt.grant_id)
            .where(ProfileImportItem.batch_id == batch.id, ProfileImportAttempt.is_current)
            .order_by(ProfileImportAttempt.created_at, ProfileImportItem.item_id)
        )
        sources, options = [], []
        for item, attempt, revoked_at in rows:
            status = attempt.status
            if status in _VISIBLE_REVOKED and revoked_at is not None:
                status = "revoked"
            sources.append(
                SourceView(
                    item.item_id,
                    item.kind,
                    attempt.id,
                    status,
                    attempt.error_code,
                    attempt.retryable,
                )
            )
            encoded = self.cipher.decrypt(attempt.options_enc, _context(attempt, "options"))
            if encoded is None:
                continue
            result = json.loads(encoded)
            for path, (option_id, value) in result["options"].items():
                options.append(
                    ImportOption(
                        uuid.UUID(option_id),
                        item.item_id,
                        attempt.id,
                        item.kind,
                        path,
                        value,
                        result["attribution"],
                        attempt.finished_at,
                        _can_select(path, profile),
                    )
                )
        current = self._candidate(profile.user_id).profile_out(profile).model_dump(mode="json")
        values = {path: current[path] for path in IMPORT_FIELDS}
        values["skills"] = [skill["slug"] for skill in current["skills"]]
        values.update({path: current["contacts"][path.split(".")[1]] for path in CONTACT_FIELDS})
        values["confirmed_grade"] = current["confirmed_grade"]
        return BatchView(
            batch.id,
            profile.version,
            batch.version,
            tuple(sources),
            tuple(options),
            values,
            dict(profile.import_provenance),
        )

    async def _replay(
        self, profile_id: uuid.UUID, operation: str, key: str, digest: str
    ) -> dict | None:
        if not re.fullmatch(r"[\x21-\x7e]{1,128}", key):
            raise InvalidImport("invalid idempotency key")
        row = await self.session.get(ProfileImportRequest, (profile_id, operation, key))
        if row is not None and row.fingerprint != digest:
            raise IdempotencyConflict()
        return row.result if row is not None else None

    def _record(
        self,
        profile_id: uuid.UUID,
        operation: str,
        key: str,
        digest: str,
        result: dict,
    ) -> None:
        self.session.add(
            ProfileImportRequest(
                profile_id=profile_id,
                operation=operation,
                key=key,
                fingerprint=digest,
                result=result,
            )
        )
