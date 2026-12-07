"""Independent source execution. Ownership, grants, attempts and commits belong to callers.

Reuse one SourceLimits per process/event loop to enforce provider concurrency. Each job
must have its own actor-authorized import services and AsyncSession; never share sessions.
External profile OAuth is intentionally separate from OIDC sign-in and unavailable until
an actual connector and operation-specific approved rights exist.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import PurePath
from typing import Any, Protocol

from app.core.config import Settings
from app.core.errors import AppError
from app.integrations.sources import SourceFailure, SourceResult, profile_source_result
from app.schemas.profile_import import ProfileDraftOut
from app.services.resume.extract import MAX_BYTES, extract_text
from app.services.resume.service import EXTRACT_TIMEOUT_SECONDS

EXTERNAL_KINDS = ("hh", "linkedin", "indeed", "boss_zhipin", "zhaopin", "51job")
FILE_FORMATS = (
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
)


class ResumeImporter(Protocol):
    async def draft_from_text(self, text: str, use_ai: bool) -> ProfileDraftOut: ...


class FspImporter(Protocol):
    async def draft(self) -> ProfileDraftOut: ...


@dataclass(frozen=True)
class ImportCapability:
    kind: str
    available: bool
    reason_code: str | None
    action: str
    limits: dict[str, int] = field(default_factory=dict)
    formats: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceRequest:
    item_id: uuid.UUID
    attempt_id: uuid.UUID
    kind: str
    content: bytes | None = field(default=None, repr=False)
    filename: str = ""
    content_type: str | None = None


@dataclass(frozen=True)
class SourceProgress:
    item_id: uuid.UUID
    attempt_id: uuid.UUID
    phase: str
    processed: int = 0
    result: SourceResult | None = field(default=None, repr=False)
    code: str | None = None
    retryable: bool = False


class SourceLimits:
    def __init__(self, *, file: int = 2, fsp: int = 1) -> None:
        if file < 1 or fsp < 1:
            raise ValueError("Source concurrency must be positive")
        self.file = asyncio.Semaphore(file)
        self.fsp = asyncio.Semaphore(fsp)


def _finish_file_extraction(semaphore: asyncio.Semaphore, task: asyncio.Task[str]) -> None:
    # The only detached work is pure extraction; this callback holds no request/session.
    try:
        if not task.cancelled():
            task.exception()
    finally:
        semaphore.release()


class ProfileImportSources:
    def __init__(
        self,
        settings: Settings,
        *,
        limits: SourceLimits,
        resume_import: ResumeImporter | None = None,
        fsp_import: FspImporter | None = None,
        timeout_seconds: float = 30,
        before_io: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("Source timeout must be positive")
        self.settings = settings
        self.resume_import = resume_import
        self.fsp_import = fsp_import
        self.limits = limits
        self.timeout_seconds = timeout_seconds
        self.before_io = before_io

    def capabilities(self) -> tuple[ImportCapability, ...]:
        file_available = self.resume_import is not None
        fsp_available = self.settings.fsp_enabled and self.fsp_import is not None
        return (
            ImportCapability(
                "file",
                file_available,
                None if file_available else "not_configured",
                "upload_file",
                {"max_bytes": MAX_BYTES},
                FILE_FORMATS,
            ),
            ImportCapability(
                "fsp",
                fsp_available,
                None if fsp_available else "not_configured",
                "verify_fsp_link",
            ),
            *(
                ImportCapability(kind, False, "rights_not_confirmed", "upload_file")
                for kind in EXTERNAL_KINDS
            ),
        )

    async def _execute(self, kind: str, operation: Callable[[], Awaitable[ProfileDraftOut]]):
        try:
            # Queue admission and guard count towards the same lease-compatible await bound.
            async with asyncio.timeout(self.timeout_seconds):
                return profile_source_result(kind, await operation())
        except SourceFailure:
            raise
        except TimeoutError:
            raise SourceFailure("source_timeout", retryable=True) from None
        except AppError as exc:
            code = {
                403: "permission_denied",
                404: "source_not_linked",
                422: "unsupported_file",
                429: "provider_rate_limited",
                503: "provider_unavailable",
            }.get(exc.status_code, "source_failed")
            raise SourceFailure(code, retryable=exc.status_code in {429, 503}) from None
        except Exception:
            # Provider errors may contain tokens or personal data; never propagate their text.
            raise SourceFailure("source_failed") from None

    async def _guard(self) -> None:
        if self.before_io is not None and not await self.before_io():
            raise SourceFailure("permission_denied")

    async def _file_draft(self, content: bytes) -> ProfileDraftOut:
        await self.limits.file.acquire()
        try:
            await self._guard()
            extraction = asyncio.create_task(asyncio.to_thread(extract_text, content))
        except BaseException:
            self.limits.file.release()
            raise
        extraction.add_done_callback(partial(_finish_file_extraction, self.limits.file))
        # Cancellation stops request-local continuation but not the thread or its slot.
        text = await asyncio.wait_for(asyncio.shield(extraction), EXTRACT_TIMEOUT_SECONDS)
        return await self.resume_import.draft_from_text(text, use_ai=False)

    async def _fsp_draft(self) -> ProfileDraftOut:
        async with self.limits.fsp:
            await self._guard()
            return await self.fsp_import.draft()

    async def run_file(
        self, content: bytes, filename: str, content_type: str | None = None
    ) -> SourceResult:
        if len(content) > MAX_BYTES:
            raise SourceFailure("file_too_large")
        if PurePath(filename).suffix.lower() not in {".pdf", ".docx"}:
            raise SourceFailure("unsupported_file")
        if content_type not in (None, "application/octet-stream", *FILE_FORMATS):
            raise SourceFailure("unsupported_file")
        if self.resume_import is None:
            raise SourceFailure("not_configured")
        # Existing parser inspects bytes, bounds decompression/pages/text and rejects scans.
        return await self._execute("file", lambda: self._file_draft(content))

    async def run_fsp(self) -> SourceResult:
        if not self.settings.fsp_enabled or self.fsp_import is None:
            raise SourceFailure("not_configured")
        # Existing service checks candidate ownership and confirmed FSP link on every read.
        return await self._execute("fsp", self._fsp_draft)

    async def run_external(self, kind: str) -> SourceResult:
        raise SourceFailure("rights_not_confirmed" if kind in EXTERNAL_KINDS else "unknown_source")

    async def run(self, request: SourceRequest) -> SourceResult:
        if request.kind == "file":
            if request.content is None:
                raise SourceFailure("file_required")
            return await self.run_file(request.content, request.filename, request.content_type)
        if request.kind == "fsp":
            return await self.run_fsp()
        return await self.run_external(request.kind)

    async def run_many(self, requests: Sequence[SourceRequest]) -> AsyncIterator[SourceProgress]:
        """Yield actual per-item phases, including successes before slower peers finish.

        For sessions with state use run_queued_once below: this convenience method requires
        the supplied importers to be safe for concurrent calls (e.g. a session-per-call factory).
        Close the iterator deterministically with contextlib.aclosing on an early exit.
        """
        if len({r.item_id for r in requests}) != len(requests):
            raise ValueError("Duplicate import item")
        queue: asyncio.Queue[SourceProgress] = asyncio.Queue()

        async def execute(request: SourceRequest) -> SourceProgress:
            await queue.put(SourceProgress(request.item_id, request.attempt_id, "running"))
            try:
                result = await self.run(request)
                event = SourceProgress(
                    request.item_id,
                    request.attempt_id,
                    "completed",
                    1,
                    result,
                )
            except SourceFailure as exc:
                event = SourceProgress(
                    request.item_id,
                    request.attempt_id,
                    "failed",
                    code=exc.code,
                    retryable=exc.retryable,
                )
            return event

        def finished(request: SourceRequest, task: asyncio.Task[SourceProgress]) -> None:
            if task.cancelled():
                event = SourceProgress(
                    request.item_id,
                    request.attempt_id,
                    "failed",
                    code="source_cancelled",
                    retryable=True,
                )
            else:
                try:
                    event = task.result()
                except Exception:
                    event = SourceProgress(
                        request.item_id,
                        request.attempt_id,
                        "failed",
                        code="source_failed",
                    )
            queue.put_nowait(event)

        for request in requests:
            yield SourceProgress(request.item_id, request.attempt_id, "queued")
        tasks = []
        for request in requests:
            task = asyncio.create_task(execute(request))
            task.add_done_callback(partial(finished, request))
            tasks.append(task)
        try:
            remaining = len(tasks)
            while remaining:
                event = await queue.get()
                yield event
                remaining -= event.phase in {"completed", "failed"}
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def run_queued_once(
    *,
    list_queued: Callable[..., Awaitable[Sequence[Any]]],
    execute_attempt: Callable[[Any], Awaitable[None]],
    limit: int = 100,
    concurrency: int = 4,
) -> int:
    """Poll the durable Data queue once, including work whose HTTP signal was lost.

    execute_attempt owns a fresh session: start_attempt + commit, adapter outside that
    transaction, finish_attempt + commit in a new transaction. A losing start returns
    without executing. No second queue, reclaims or automatic provider retries live here.
    Running-at-crash recovery requires Data leases and is deliberately not claimed.
    """
    if not 1 <= limit <= 1000 or concurrency < 1:
        raise ValueError("Invalid import runner limits")
    try:
        queued = await list_queued(limit=limit)
    except Exception:
        raise SourceFailure("attempt_scan_failed", retryable=True) from None
    semaphore = asyncio.Semaphore(concurrency)

    async def execute(attempt):
        async with semaphore:
            await execute_attempt(attempt)

    # Complete independent jobs even if one database transaction fails, then report failure.
    results = await asyncio.gather(*(execute(q) for q in queued), return_exceptions=True)
    if any(isinstance(result, BaseException) for result in results):
        raise SourceFailure("attempt_execution_failed", retryable=True)
    return len(queued)
