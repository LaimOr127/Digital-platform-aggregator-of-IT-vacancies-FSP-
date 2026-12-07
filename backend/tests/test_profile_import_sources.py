import asyncio
import uuid
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import Settings
from app.core.errors import ForbiddenError, ServiceUnavailableError
from app.schemas.profile_import import ProfileDraftOut
from app.services.profile_import_sources import (
    ProfileImportSources,
    SourceFailure,
    SourceLimits,
    SourceRequest,
    run_queued_once,
)
from tests.resume_files import docx, pdf


def adapters(**kwargs):
    kwargs.setdefault("limits", SourceLimits())
    return ProfileImportSources(Settings(_env_file=None, app_env="test"), **kwargs)


@pytest.mark.parametrize(
    "content,filename,mime",
    [
        (docx(), "resume.docx", None),
        (
            pdf(["Jane Smith", "Senior Python developer, six years experience"]),
            "resume.pdf",
            "application/pdf",
        ),
    ],
    ids=["docx", "pdf"],
)
async def test_real_file_parser(content, filename, mime, db):
    # Real parser, dictionary and audit with isolated in-memory SQLite.
    from app.models import User
    from app.models.enums import UserRole
    from app.services.access import Principal
    from app.services.resume.service import ResumeImportService

    user_id = uuid.uuid4()
    async with db.sessionmaker() as session:
        session.add(
            User(
                id=user_id,
                email="synthetic@example.org",
                password_hash="unused",
                role=UserRole.CANDIDATE,
            )
        )
        await session.commit()
        service = ResumeImportService(session, Principal(user_id, UserRole.CANDIDATE), None)
        result = await adapters(resume_import=service).run_file(content, filename, mime)
    assert result.kind == "file" and (result.data["full_name"] or result.data["title"])
    assert result.attribution["source"] == "file"


async def test_file_limits_and_actual_content():
    service = AsyncMock()
    runner = adapters(resume_import=service)
    for content, name in [(b"x" * (5242880 + 1), "a.pdf"), (b"bad", "a.exe")]:
        with pytest.raises(SourceFailure) as failure:
            await runner.run_file(content, name)
        assert not failure.value.retryable
    service.draft.assert_not_awaited()


async def test_real_fsp_transport_ownership_and_safe_retry(db):
    from app.integrations.fsp import HttpFspClient
    from app.models import CandidateProfile, FspLink, User
    from app.models.enums import UserRole
    from app.services.access import Principal
    from app.services.profile_import import FspImportService

    actor, profile_id = uuid.uuid4(), uuid.uuid4()
    calls, unavailable = [], False

    def respond(request):
        calls.append(request)
        if unavailable:
            return httpx.Response(503, text="private provider failure")
        if request.url.path.endswith("/questionnaire"):
            return httpx.Response(
                200,
                json={
                    "email": "synthetic@example.org",
                    "city": "Казань",
                    "stack": ["Python"],
                    "experience_years": 3,
                },
            )
        return httpx.Response(200, json={"id": "SYNTHETIC-1", "full_name": "Synthetic Candidate"})

    config = Settings(
        _env_file=None,
        app_env="test",
        fsp_base_url="https://fsp.test",
        fsp_api_key="synthetic-test-only",
    )
    client = HttpFspClient(config, transport=httpx.MockTransport(respond))
    try:
        async with db.sessionmaker() as session:
            session.add(
                User(
                    id=actor,
                    email="fsp-synthetic@example.org",
                    password_hash="unused",
                    role=UserRole.CANDIDATE,
                )
            )
            await session.flush()
            session.add(CandidateProfile(id=profile_id, user_id=actor))
            await session.commit()
            importer = FspImportService(session, Principal(actor, UserRole.CANDIDATE), client)
            runner = adapters(fsp_import=importer)
            with pytest.raises(SourceFailure, match="source_not_linked"):
                await runner.run_fsp()
            assert not calls
            session.add(FspLink(profile_id=profile_id, athlete_id="SYNTHETIC-1"))
            await session.commit()
            unavailable = True
            with pytest.raises(SourceFailure) as failure:
                await runner.run_fsp()
            assert failure.value.code == "provider_unavailable" and failure.value.retryable
            unavailable = False
            result = await runner.run_fsp()
            assert result.data["full_name"] == "Synthetic Candidate"
            assert result.data["city"] == "Казань"
            assert result.attribution == {"source": "fsp", "parser": "fsp"}
            assert all(request.url.host == "fsp.test" for request in calls)
    finally:
        await client.aclose()


async def test_independent_progress_failure_retry_and_provider_limit():
    gate = asyncio.Event()
    resume = AsyncMock()

    async def file_draft(*args, **kwargs):
        await gate.wait()
        return ProfileDraftOut(source="resume", title="Developer")

    resume.draft.side_effect = file_draft
    fsp = AsyncMock()
    fsp.draft.side_effect = ServiceUnavailableError("private provider details")
    runner = adapters(resume_import=resume, fsp_import=fsp)
    file = SourceRequest(uuid.uuid4(), uuid.uuid4(), "file", docx(), "a.docx")
    federation = SourceRequest(uuid.uuid4(), uuid.uuid4(), "fsp")
    seen = []
    async for event in runner.run_many([file, federation]):
        seen.append(event)
        if event.phase == "failed":
            assert event.item_id == federation.item_id
            assert event.code == "provider_unavailable" and event.retryable
            assert "private" not in repr(event)
            gate.set()
    assert any(e.item_id == file.item_id and e.phase == "completed" for e in seen)
    fsp.draft.side_effect = None
    fsp.draft.return_value = ProfileDraftOut(source="fsp", title="Engineer")
    assert (await runner.run_fsp()).data["title"] == "Engineer"
    assert resume.draft.await_count == 1


async def test_permissions_and_capabilities():
    fsp = AsyncMock()
    fsp.draft.side_effect = ForbiddenError("private")
    runner = adapters(fsp_import=fsp)
    with pytest.raises(SourceFailure) as failure:
        await runner.run_fsp()
    assert failure.value.code == "permission_denied" and not failure.value.retryable
    caps = {c.kind: c for c in runner.capabilities()}
    assert caps["file"].limits["max_bytes"] == 5242880
    for kind in ("hh", "linkedin", "indeed", "boss_zhipin", "zhaopin", "51job"):
        assert not caps[kind].available and caps[kind].reason_code == "rights_not_confirmed"
        with pytest.raises(SourceFailure) as failure:
            await runner.run_external(kind)
        assert failure.value.code == "rights_not_confirmed"


async def test_shared_provider_limits_and_timeouts():
    active = peak = 0

    async def draft():
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0.01)
        active -= 1
        return ProfileDraftOut(source="fsp")

    fsp = AsyncMock()
    fsp.draft.side_effect = draft
    limits = SourceLimits(fsp=1)
    runners = [adapters(fsp_import=fsp, limits=limits) for _ in range(3)]
    await asyncio.gather(*(r.run_fsp() for r in runners))
    assert peak == 1

    async def blocked():
        await asyncio.Event().wait()

    fsp.draft.side_effect = blocked
    with pytest.raises(SourceFailure) as failure:
        await adapters(fsp_import=fsp, timeout_seconds=0.01).run_fsp()
    assert failure.value.code == "source_timeout" and failure.value.retryable


async def test_revocation_while_waiting_checks_guard_after_admission():
    limits = SourceLimits(fsp=1)
    started, release = asyncio.Event(), asyncio.Event()
    first = AsyncMock()

    async def draft():
        started.set()
        await release.wait()
        return ProfileDraftOut(source="fsp")

    first.draft.side_effect = draft
    second = AsyncMock()
    allowed = True

    async def guard():
        return allowed

    first_task = asyncio.create_task(adapters(fsp_import=first, limits=limits).run_fsp())
    await started.wait()
    second_task = asyncio.create_task(
        adapters(
            fsp_import=second,
            limits=limits,
            before_io=guard,
        ).run_fsp()
    )
    await asyncio.sleep(0)
    allowed = False
    release.set()
    await first_task
    with pytest.raises(SourceFailure, match="permission_denied"):
        await second_task
    second.draft.assert_not_awaited()


async def test_timeout_includes_limiter_admission():
    limits = SourceLimits(fsp=1)
    service = AsyncMock()
    async with limits.fsp:
        with pytest.raises(SourceFailure, match="source_timeout"):
            await adapters(fsp_import=service, limits=limits, timeout_seconds=0.01).run_fsp()
    service.draft.assert_not_awaited()


async def test_guard_and_source_errors_do_not_leak_exception_text():
    service = AsyncMock()
    service.draft.side_effect = RuntimeError("private provider token")
    with pytest.raises(SourceFailure) as failure:
        await adapters(fsp_import=service).run_fsp()
    assert str(failure.value) == "source_failed" and not failure.value.retryable
    scan = AsyncMock(side_effect=RuntimeError("private database password"))
    with pytest.raises(SourceFailure) as failure:
        await run_queued_once(list_queued=scan, execute_attempt=AsyncMock())
    assert str(failure.value) == "attempt_scan_failed" and failure.value.retryable


async def test_poll_recovers_lost_signal_and_isolates_failed_callback():
    # No PUT signal is sent: the next durable scan still sees both committed attempts.
    list_queued = AsyncMock(return_value=["bad", "good"])
    completed = []

    async def execute(attempt):
        if attempt == "bad":
            raise RuntimeError("private database error")
        await asyncio.sleep(0)
        completed.append(attempt)

    with pytest.raises(SourceFailure) as failure:
        await run_queued_once(list_queued=list_queued, execute_attempt=execute)
    assert completed == ["good"]
    assert failure.value.code == "attempt_execution_failed"
    list_queued.assert_awaited_once_with(limit=100)


async def test_poll_concurrent_start_only_winner_executes():
    claim = asyncio.Lock()
    started = False
    parsed = []

    async def execute(attempt):
        nonlocal started
        async with claim:
            if started:
                return
            started = True
        parsed.append(attempt)

    scan = AsyncMock(return_value=["attempt"])
    await asyncio.gather(
        *(run_queued_once(list_queued=scan, execute_attempt=execute) for _ in range(2))
    )
    assert parsed == ["attempt"]
