"""Locale, recipient zone, legacy queue and safe diagnostics without network delivery."""

import json
import sys
import uuid
from datetime import UTC, datetime
from types import ModuleType
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text, update

from app.core.crypto import outbox_payload_context
from app.db.session import RLS_KEY, SYSTEM_ROLE, set_rls_context
from app.integrations.localization import (
    DeliveryPreferences,
    localized_error_message,
    resolve_delivery_preferences,
)
from app.models import CompanyMember, OutboxMessage, User
from app.models.enums import MemberRole, OutboxStatus, RecipientType, UserRole
from app.services.emails import TEMPLATES, render
from app.services.outbox import Outbox, OutboxDelivery, PreferencesReaderUnavailable
from app.services.outbox import read_recipient_preferences as account_reader
from tests.fake_notifier import MemoryNotifier
from tests.helpers import company_id, register_employer

PAYLOAD = {
    "token": "synthetic-token",
    "company": "Company",
    "vacancy": "Engineer",
    "title": "Engineer",
    "salary_min": 100,
    "salary_max": 200,
    "accepted": True,
    "passed": True,
    "status": "approved",
    "interviewer": "CTO",
    "contact": "hr@example.org",
    "when": "2026-11-01T09:30:00+00:00",
    "slots": ["2026-11-01T08:30:00+00:00", "2026-11-01T09:30:00+00:00"],
}


@pytest.mark.parametrize("kind", TEMPLATES)
@pytest.mark.parametrize("positive", [True, False])
def test_all_english_templates_and_branches(kind, positive):
    payload = {
        **PAYLOAD,
        "accepted": positive,
        "passed": positive,
        "status": "approved" if positive else "blocked",
    }
    subject, body = render(kind, payload, "https://example.org/", locale="en", timezone="UTC")
    assert subject.isascii() and subject and "\n" not in subject
    assert body.endswith("— IT Match") and "МСК" not in body
    assert not any("а" <= char.lower() <= "я" for char in body)
    assert payload == {
        **PAYLOAD,
        "accepted": positive,
        "passed": positive,
        "status": "approved" if positive else "blocked",
    }


def test_locale_and_timezone_are_independent_and_dst_preserves_moment():
    _, en = render("interview_invited", PAYLOAD, "u", locale="en", timezone="America/Los_Angeles")
    assert "2026-11-01 01:30 America/Los_Angeles (UTC-0700)" in en
    assert "2026-11-01 01:30 America/Los_Angeles (UTC-0800)" in en
    _, ru = render("interview_scheduled", PAYLOAD, "u", locale="ru", timezone="Asia/Tokyo")
    assert "01.11.2026 18:30 Asia/Tokyo (UTC+0900)" in ru
    assert "Собеседование" in render("interview_scheduled", PAYLOAD, "u")[0]


@pytest.mark.parametrize("locale,zone", [(None, None), ("de", "../UTC"), ("en-US", ""), (None, 42)])
def test_invalid_preferences_fall_back_independently(locale, zone):
    assert resolve_delivery_preferences(locale, zone) == DeliveryPreferences()
    assert resolve_delivery_preferences("en", zone).locale == "en"
    assert resolve_delivery_preferences(locale, "Asia/Tokyo").timezone == "Asia/Tokyo"


def test_naive_time_rejected_and_error_code_not_provider_text():
    with pytest.raises(ValueError, match="UTC offset"):
        render("interview_scheduled", {**PAYLOAD, "when": "2026-11-01T09:30:00"}, "u")
    assert localized_error_message("service_unavailable", "en") == "Service temporarily unavailable"
    assert localized_error_message("service_unavailable", "ru") == "Сервис временно недоступен"
    assert localized_error_message("SMTP secret recipient@example.org", "en") == "Internal error"


async def test_missing_account_reader_is_a_deployment_dependency_not_a_send_failure(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "app.services.account_experience", ModuleType("missing_reader")
    )
    with pytest.raises(PreferencesReaderUnavailable):
        await account_reader(None, set())


async def test_company_recipients_have_individual_preferences_and_legacy_compatibility(
    client,
    db,
    app,
):
    token = await register_employer(client)
    cid = uuid.UUID(await company_id(client, token))
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        owner = (await session.execute(select(User))).scalar_one()
        colleague = User(
            email="colleague@example.org",
            password_hash="synthetic",
            role=UserRole.EMPLOYER,
            email_verified=True,
        )
        session.add(colleague)
        await session.flush()
        session.add(CompanyMember(company_id=cid, user_id=colleague.id, role=MemberRole.OWNER))
        await session.execute(update(OutboxMessage).values(status=OutboxStatus.SENT))
        Outbox(session, app.state.cipher).enqueue(
            "interview_scheduled", RecipientType.COMPANY, cid, PAYLOAD
        )
        await session.commit()
        reader = AsyncMock(
            return_value={
                owner.id: DeliveryPreferences("en", "America/Los_Angeles"),
                colleague.id: DeliveryPreferences("ru", "Asia/Tokyo"),
            }
        )
        notifier = MemoryNotifier()
        delivery = OutboxDelivery(
            session, app.state.cipher, notifier, "https://example.org", preferences_reader=reader
        )
        assert await delivery.deliver_due() == 1
        reader.assert_awaited_once_with(session, {owner.id, colleague.id})
        by_address = {email.to: email for email in notifier.sent}
        assert by_address[owner.email].subject == "Interview scheduled"
        assert "UTC-0800" in by_address[owner.email].body
        assert by_address[colleague.email].subject == "Собеседование назначено"
        assert "18:30 Asia/Tokyo" in by_address[colleague.email].body

        legacy_id = uuid.uuid4()
        legacy = OutboxMessage(
            id=legacy_id,
            kind="interview_scheduled",
            recipient_type=RecipientType.COMPANY,
            recipient_id=cid,
            payload_enc=app.state.cipher.encrypt(
                json.dumps(PAYLOAD), outbox_payload_context(legacy_id)
            ),
        )
        session.add(legacy)
        await session.commit()
        reader.reset_mock()
        notifier.sent.clear()
        assert await delivery.deliver_due() == 1
        reader.assert_not_awaited()
        assert len(notifier.sent) == 2
        assert all("01.11.2026 12:30 МСК" in e.body for e in notifier.sent)
        Outbox(session, app.state.cipher).enqueue(
            "interview_scheduled", RecipientType.COMPANY, cid, PAYLOAD
        )
        await session.commit()
        reader.return_value = {}
        notifier.sent.clear()
        assert await delivery.deliver_due() == 1
        assert all("01.11.2026 09:30 UTC (UTC+0000)" in e.body for e in notifier.sent)


async def test_reader_failure_and_smtp_retry_are_safe(client, db, app, caplog):
    await register_employer(client)
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        reader = AsyncMock(side_effect=RuntimeError("secret token recipient@example.org"))
        notifier = MemoryNotifier()
        delivery = OutboxDelivery(
            session, app.state.cipher, notifier, "https://example.org", preferences_reader=reader
        )
        assert await delivery.deliver_due() == 1
        assert not notifier.sent
        message = (await session.execute(select(OutboxMessage))).scalar_one()
        assert message.status == OutboxStatus.PENDING and message.attempts == 1
        assert message.payload_enc is not None
        message.next_attempt_at = datetime.now(UTC)
        await session.commit()
        # A recipient without a preference row gets ru / UTC, never the initiator's settings.
        reader.side_effect = None
        reader.return_value = {}
        notifier.fail = True
        assert await delivery.deliver_due() == 1
        assert message.attempts == 2 and message.status == OutboxStatus.PENDING
        notifier.fail = False
        message.next_attempt_at = datetime.now(UTC)
        await session.commit()
        assert await delivery.deliver_due() == 1
        assert message.status == OutboxStatus.SENT and message.payload_enc is None
        assert notifier.sent[0].subject == "Подтвердите почту"
        assert "secret token" not in caplog.text and "recipient@example.org" not in caplog.text


@pytest.mark.parametrize("version", [None, True, "1", 2])
async def test_unknown_queue_version_fails_without_sending_or_reading_preferences(
    client,
    db,
    app,
    version,
):
    await register_employer(client)
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        message = (await session.execute(select(OutboxMessage))).scalar_one()
        message.payload_enc = app.state.cipher.encrypt(
            json.dumps({"_delivery_version": version}), outbox_payload_context(message.id)
        )
        await session.commit()
        reader = AsyncMock()
        notifier = MemoryNotifier()
        delivery = OutboxDelivery(
            session, app.state.cipher, notifier, "https://example.org", preferences_reader=reader
        )
        assert await delivery.deliver_due() == 1
        reader.assert_not_awaited()
        assert notifier.sent == []
        assert message.status == OutboxStatus.FAILED and message.payload_enc is None


async def test_missing_reader_defers_repeatedly_without_exhausting_or_losing_payload(
    client,
    db,
    app,
):
    await register_employer(client)
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        notifier = MemoryNotifier()
        reader = AsyncMock(side_effect=PreferencesReaderUnavailable())
        delivery = OutboxDelivery(
            session, app.state.cipher, notifier, "https://example.org", preferences_reader=reader
        )
        message = (await session.execute(select(OutboxMessage))).scalar_one()
        for _ in range(10):
            message.next_attempt_at = datetime.now(UTC)
            await session.commit()
            assert await delivery.deliver_due() == 1
            assert message.attempts == 0 and message.status == OutboxStatus.PENDING
            assert message.payload_enc is not None and not notifier.sent
        reader.side_effect = None
        reader.return_value = {}
        message.next_attempt_at = datetime.now(UTC)
        await session.commit()
        assert await delivery.deliver_due() == 1
        assert message.status == OutboxStatus.SENT and message.payload_enc is None


async def test_failed_preference_select_keeps_system_transaction_and_persists_retry(
    client,
    db,
    app,
):
    """Runs on SQLite locally and on real PostgreSQL when TEST_POSTGRES_URL is configured."""
    await register_employer(client)
    notifier = MemoryNotifier()

    async def broken_reader(session, recipient_ids):
        assert recipient_ids and session.sync_session.info[RLS_KEY] == (None, SYSTEM_ROLE)
        await session.execute(text("SELECT * FROM itmatch_intentionally_missing_preferences_table"))

    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        delivery = OutboxDelivery(
            session,
            app.state.cipher,
            notifier,
            "https://example.org",
            preferences_reader=broken_reader,
        )
        assert await delivery.deliver_due() == 1
        assert not notifier.sent
        assert session.sync_session.info[RLS_KEY] == (None, SYSTEM_ROLE)
        if session.bind.dialect.name == "postgresql":
            assert (
                await session.execute(text("SELECT current_setting('app.role')"))
            ).scalar_one() == SYSTEM_ROLE
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        message = (await session.execute(select(OutboxMessage))).scalar_one()
        assert message.attempts == 1 and message.status == OutboxStatus.PENDING
        assert message.payload_enc is not None
        assert message.next_attempt_at.replace(tzinfo=UTC) > datetime.now(UTC)
