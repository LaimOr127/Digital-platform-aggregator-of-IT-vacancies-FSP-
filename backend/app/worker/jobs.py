"""Фоновые задачи. Каждая задача — наследник Job (паттерн Strategy); набор собирает build_jobs."""

import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.core.logging import get_logger
from app.core.ratelimit_pg import purge_expired
from app.db.session import RLS_KEY, SYSTEM_ROLE, Database, set_rls_context
from app.integrations.fsp import FspClient
from app.integrations.notifier import Notifier
from app.integrations.sources import SourceFailure
from app.models import CandidateProfile, FspLink
from app.models.enums import UserRole
from app.repositories.applications import expire_overdue as expire_applications
from app.repositories.audit import AuditRepository
from app.repositories.fsp import claim_due_links
from app.repositories.interviews import expire_overdue as expire_interviews
from app.repositories.offers import expire_overdue
from app.services.access import Principal
from app.services.auto_responses import AutoResponseService
from app.services.fsp_sync import FspSyncer, backoff
from app.services.outbox import OutboxDelivery
from app.services.profile_import import FspImportService
from app.services.profile_import_batch import ProfileImportBatchService, QueuedAttempt
from app.services.profile_import_sources import (
    EXTERNAL_KINDS,
    ProfileImportSources,
    SourceLimits,
    SourceRequest,
    run_queued_once,
)
from app.services.resume.service import ResumeImportService

log = get_logger(__name__)

_RESUME_FILENAMES = {
    "application/pdf": "resume.pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "resume.docx",
}


class Job(ABC):
    name: str
    interval_seconds: int

    @abstractmethod
    async def run(self) -> None: ...


class HeartbeatJob(Job):
    name, interval_seconds = "heartbeat", 60

    async def run(self) -> None:
        log.info("worker alive")


class FspSyncJob(Job):
    """Обновляет достижения и категории привязанных профилей по расписанию next_sync_at.
    Ошибка профиля откладывает только его (пауза растёт), остальные не ждут; недоступность
    ФСП прерывает пакет; аккаунт, удалённый в ФСП, отвязывается (паспорт отзывается)."""

    name, interval_seconds = "fsp-sync", 300
    batch_size = 50
    lease = timedelta(minutes=10)  # столько пачка «занята» одним экземпляром worker

    def __init__(self, db: Database, client: FspClient, sync_every: timedelta) -> None:
        self.db = db
        self.client = client
        self.sync_every = sync_every

    async def run(self) -> int:  # type: ignore[override]
        async with self.db.sessionmaker() as session:
            await set_rls_context(session, None, SYSTEM_ROLE)
            # пачка захватывается атомарно: несколько экземпляров worker не дублируют работу
            targets = await claim_due_links(session, datetime.now(UTC), self.batch_size, self.lease)
            synced = 0
            for link_id, profile_id in targets:
                outcome = await self._sync_one(session, link_id, profile_id)
                synced += outcome == "synced"
                if outcome == "fsp_down":
                    break
            if targets:
                log.info("fsp sync: %d of %d profile(s) updated", synced, len(targets))
            return synced

    async def _sync_one(
        self, session: AsyncSession, link_id: uuid.UUID, profile_id: uuid.UUID
    ) -> str:
        syncer = FspSyncer(session, self.client, self.sync_every)
        try:
            link = await session.get(FspLink, link_id)
            profile = await session.get(CandidateProfile, profile_id)
            if link is None or profile is None:
                return "skipped"
            await syncer.sync(profile, link)
            await session.commit()
            return "synced"
        except NotFoundError:
            await session.rollback()
            await self._detach_missing(session, syncer, link_id, profile_id)
            return "detached"
        except Exception as exc:
            await session.rollback()
            await self._postpone(session, link_id)
            log.warning("fsp sync failed for link %s: %s", link_id, type(exc).__name__)
            return "fsp_down" if isinstance(exc, ServiceUnavailableError) else "failed"

    async def _postpone(self, session: AsyncSession, link_id: uuid.UUID) -> None:
        link = await session.get(FspLink, link_id)
        if link is not None:
            link.sync_failures += 1
            link.next_sync_at = datetime.now(UTC) + backoff(link.sync_failures)
            await session.commit()

    async def _detach_missing(
        self, session: AsyncSession, syncer: FspSyncer, link_id: uuid.UUID, profile_id: uuid.UUID
    ) -> None:
        link = await session.get(FspLink, link_id)
        profile = await session.get(CandidateProfile, profile_id)
        if link is None or profile is None:
            return
        await syncer.detach(profile, link)
        await AuditRepository(session).record("fsp.removed_in_fsp", None, "fsp_link", link_id)
        await session.commit()


class OfferExpiryJob(Job):
    """Офферы, приглашения на собеседование, приглашения и отклики без ответа — «истёк»."""

    name, interval_seconds = "offer-expiry", 600

    def __init__(self, db: Database) -> None:
        self.db = db

    async def run(self) -> int:  # type: ignore[override]
        async with self.db.sessionmaker() as session:
            await set_rls_context(session, None, SYSTEM_ROLE)
            now = datetime.now(UTC)
            expired = (
                await expire_overdue(session, now)
                + await expire_interviews(session, now)
                + await expire_applications(session, now)
            )
            await session.commit()
            if expired:
                log.info("offers expired: %d", expired)
            return expired


class RateLimitPurgeJob(Job):
    """Удаляет истёкшие счётчики лимитов (только при RATE_LIMIT_BACKEND=postgres)."""

    name, interval_seconds = "rate-limit-purge", 600

    def __init__(self, db: Database) -> None:
        self.db = db

    async def run(self) -> int:  # type: ignore[override]
        return await purge_expired(self.db.engine)


class OutboxJob(Job):
    """Отправка писем из очереди: часто, небольшими пачками, до опустошения очереди."""

    name, interval_seconds = "outbox", 5

    def __init__(self, db: Database, cipher: FieldCipher, notifier: Notifier, public_url: str):
        self.db = db
        self.cipher = cipher
        self.notifier = notifier
        self.public_url = public_url

    async def run(self) -> int:  # type: ignore[override]
        total = 0
        while True:
            async with self.db.sessionmaker() as session:
                await set_rls_context(session, None, SYSTEM_ROLE)
                delivery = OutboxDelivery(session, self.cipher, self.notifier, self.public_url)
                processed = await delivery.deliver_due()
            total += processed
            if processed == 0:
                return total


class AutoResponseJob(Job):
    name, interval_seconds = "auto-responses", 5

    def __init__(self, db: Database, cipher: FieldCipher) -> None:
        self.db = db
        self.cipher = cipher

    async def run(self) -> None:
        async with self.db.sessionmaker.begin() as session:
            await set_rls_context(session, None, SYSTEM_ROLE)
            claims = await AutoResponseService(session, self.cipher).claim_due(limit=10)
        for claim in claims:
            async with self.db.sessionmaker.begin() as session:
                await set_rls_context(session, None, SYSTEM_ROLE)
                await AutoResponseService(session, self.cipher).process_claim(
                    claim.job_id, claim.claim_token
                )


class ProfileImportJob(Job):
    name, interval_seconds = "profile-import", 5

    def __init__(
        self,
        settings: Settings,
        db: Database,
        cipher: FieldCipher,
        client: FspClient | None,
        limits: SourceLimits,
    ) -> None:
        self.settings = settings
        self.db = db
        self.cipher = cipher
        self.client = client
        self.limits = limits

    async def run(self) -> None:
        selected = await run_queued_once(
            list_queued=self._list_queued, execute_attempt=self._execute_attempt
        )
        if selected:
            log.info("profile import: selected %d attempt(s)", selected)

    def _paused_kinds(self) -> tuple[str, ...]:
        if self.settings.fsp_enabled and self.client is not None:
            return EXTERNAL_KINDS
        return (*EXTERNAL_KINDS, "fsp")

    @asynccontextmanager
    async def _store(self) -> AsyncIterator[ProfileImportBatchService]:
        async with self.db.sessionmaker.begin() as session:
            await set_rls_context(session, None, SYSTEM_ROLE)
            yield ProfileImportBatchService(session, self.cipher)

    async def _list_queued(self, *, limit: int) -> tuple[QueuedAttempt, ...]:
        async with self._store() as store:
            return await store.list_queued_attempts(limit=limit, paused_kinds=self._paused_kinds())

    async def _execute_attempt(self, attempt: QueuedAttempt) -> None:
        ids = (attempt.actor_id, attempt.batch_id, attempt.item_id, attempt.attempt_id)
        async with self._store() as store:
            claim = await store.start_attempt(*ids, paused=attempt.kind in self._paused_kinds())
        if claim is None:
            return

        async def before_io() -> bool:
            async with self._store() as store:
                return await store.check_attempt(
                    *ids, claim.claim_token, paused=claim.kind in self._paused_kinds()
                )

        async with self.db.sessionmaker() as session:
            principal = Principal(user_id=claim.actor_id, role=UserRole.CANDIDATE)
            # Apply actor RLS when the importer first uses the DB, after the separate guard.
            session.sync_session.info[RLS_KEY] = (principal.user_id, principal.role)
            sources = ProfileImportSources(
                self.settings,
                limits=self.limits,
                resume_import=ResumeImportService(session, principal, ai=None),
                fsp_import=FspImportService(session, principal, self.client)
                if self.client is not None
                else None,
                before_io=before_io,
            )
            # The upload stores its verified media type, without the original name.
            request = SourceRequest(
                item_id=claim.item_id,
                attempt_id=claim.attempt_id,
                kind=claim.kind,
                content=claim.content,
                filename=_RESUME_FILENAMES.get(claim.media_type, ""),
                content_type=claim.media_type,
            )
            try:
                result = await sources.run(request)
            except SourceFailure as exc:
                outcome = {"error_code": exc.code, "retryable": exc.retryable}
            else:
                outcome = {"data": result.data, "attribution": result.attribution}

        async with self._store() as store:
            await store.finish_attempt(
                *ids, claim.claim_token, paused=claim.kind in self._paused_kinds(), **outcome
            )


def build_jobs(
    settings: Settings,
    db: Database,
    client: FspClient | None,
    cipher: FieldCipher,
    notifier: Notifier,
) -> list[Job]:
    sync_every = timedelta(minutes=settings.fsp_sync_interval_minutes)
    return [
        HeartbeatJob(),
        *([FspSyncJob(db, client, sync_every)] if client is not None else []),
        OfferExpiryJob(db),
        OutboxJob(db, cipher, notifier, settings.public_url),
        *([AutoResponseJob(db, cipher)] if settings.auto_response_daily_limit else []),
        *([RateLimitPurgeJob(db)] if settings.rate_limit_backend == "postgres" else []),
    ]
