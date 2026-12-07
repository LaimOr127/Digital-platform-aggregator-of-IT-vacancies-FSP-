import asyncio
import threading
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.core.errors import ServiceUnavailableError
from app.models import AuditLog, User
from app.models.enums import UserRole
from app.services.access import Principal
from app.services.resume.extract import extract_text
from app.services.resume.service import ResumeImportService
from tests.resume_files import docx


async def test_text_seam_preserves_draft_and_audit(db):
    actor = uuid.uuid4()
    async with db.sessionmaker() as session:
        session.add(
            User(
                id=actor, email="seam@example.org", password_hash="unused", role=UserRole.CANDIDATE
            )
        )
        await session.commit()
        service = ResumeImportService(session, Principal(actor, UserRole.CANDIDATE), None)
        original = await service.draft(docx(), use_ai=False)
        from_text = await service.draft_from_text(extract_text(docx()), use_ai=False)
        assert from_text == original
        actions = list((await session.scalars(select(AuditLog.action))).all())
        assert actions == ["profile.resume_parsed", "profile.resume_parsed"]


async def test_legacy_draft_keeps_extraction_timeout_before_session_use(monkeypatch):
    release, finished = threading.Event(), threading.Event()

    def slow_extract(data):
        try:
            release.wait(2)
            return "Synthetic resume text long enough"
        finally:
            finished.set()

    monkeypatch.setattr("app.services.resume.service.extract_text", slow_extract)
    monkeypatch.setattr("app.services.resume.service.EXTRACT_TIMEOUT_SECONDS", 0.01)
    session = AsyncMock()
    service = ResumeImportService(session, Principal(uuid.uuid4(), UserRole.CANDIDATE), None)
    try:
        with pytest.raises(ServiceUnavailableError, match="файл обрабатывается слишком долго"):
            await service.draft(b"synthetic", use_ai=False)
        session.execute.assert_not_awaited()
        session.commit.assert_not_awaited()
    finally:
        release.set()
        assert await asyncio.to_thread(finished.wait, 2)
