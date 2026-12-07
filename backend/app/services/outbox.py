"""Очередь писем: постановка в транзакции действия и доставка воркером.

Адресат хранится ссылкой (пользователь, профиль кандидата, компания) и разрешается в email
при отправке: заблокированным и удалённым письма не уходят. Параметры письма зашифрованы
и стираются после отправки или окончательной ошибки.
"""

import json
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import FieldCipher, outbox_payload_context
from app.core.logging import get_logger
from app.integrations.localization import DeliveryPreferences, resolve_delivery_preferences
from app.integrations.notifier import Email, Notifier
from app.models import CandidateProfile, CompanyMember, OutboxMessage, User
from app.models.enums import OutboxStatus, RecipientType
from app.services.emails import render

log = get_logger(__name__)
MAX_ATTEMPTS = 8
BATCH = 20


class _AccountPreferences(Protocol):
    """Structural view of the account service's frozen RecipientPreferences."""

    @property
    def locale(self) -> str | None: ...

    @property
    def timezone(self) -> str: ...


PreferencesReader = Callable[
    [AsyncSession, Collection[uuid.UUID]], Awaitable[Mapping[uuid.UUID, _AccountPreferences]]
]
PAYLOAD_VERSION = 1


class PreferencesReaderUnavailable(RuntimeError):
    """Deployment dependency is not ready; defer without exhausting delivery attempts."""


async def read_recipient_preferences(
    session: AsyncSession, recipient_ids: Collection[uuid.UUID]
) -> Mapping[uuid.UUID, _AccountPreferences]:
    # Lazy import keeps legacy delivery usable before the account service is deployed.
    # New delivery retries on missing service; it must never silently bypass preferences.
    try:
        from app.services.account_experience import read_recipient_preferences as read
    except ImportError:
        raise PreferencesReaderUnavailable() from None

    return await read(session, recipient_ids)


class Outbox:
    def __init__(self, session: AsyncSession, cipher: FieldCipher) -> None:
        self.session = session
        self.cipher = cipher

    def enqueue(
        self,
        kind: str,
        recipient_type: RecipientType,
        recipient_id: uuid.UUID,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Письмо уйдёт, только если транзакция действия зафиксируется."""
        message_id = uuid.uuid4()
        encrypted = self.cipher.encrypt(
            json.dumps(
                {**(payload or {}), "_delivery_version": PAYLOAD_VERSION}, ensure_ascii=False
            ),
            outbox_payload_context(message_id),
        )
        self.session.add(
            OutboxMessage(
                id=message_id,
                kind=kind,
                recipient_type=recipient_type,
                recipient_id=recipient_id,
                payload_enc=encrypted,
            )
        )


class OutboxDelivery:
    """Доставка очереди (воркер, системная роль RLS). Ошибка письма откладывает только его."""

    def __init__(
        self,
        session: AsyncSession,
        cipher: FieldCipher,
        notifier: Notifier,
        public_url: str,
        *,
        preferences_reader: PreferencesReader | None = None,
    ) -> None:
        self.session = session
        self.cipher = cipher
        self.notifier = notifier
        self.public_url = public_url
        # The owning account service supplies this reader under the worker's system RLS role.
        self.preferences_reader = preferences_reader or read_recipient_preferences

    async def deliver_due(self) -> int:
        now = datetime.now(UTC)
        due = await self.session.execute(
            select(OutboxMessage)
            .where(
                OutboxMessage.status == OutboxStatus.PENDING, OutboxMessage.next_attempt_at <= now
            )
            .order_by(OutboxMessage.created_at)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
        messages = list(due.scalars())
        for message in messages:
            await self._deliver(message)
        await self.session.commit()
        return len(messages)

    async def _deliver(self, message: OutboxMessage) -> None:
        recipients = await self._recipients(message)
        if not recipients:
            self._finish(message, OutboxStatus.DROPPED)
            return
        try:
            raw = self.cipher.decrypt(message.payload_enc, outbox_payload_context(message.id))
            payload = json.loads(raw or "{}")
            if not isinstance(payload, dict):
                raise ValueError("Invalid outbox payload")
            version = payload.get("_delivery_version")
            legacy = "_delivery_version" not in payload
            if not legacy and (type(version) is not int or version != PAYLOAD_VERSION):
                raise ValueError("Unsupported outbox version")
        except Exception as exc:
            log.warning("outbox %s: invalid payload (%s)", message.id, type(exc).__name__)
            self._finish(message, OutboxStatus.FAILED)
            return
        saved_preferences = {}
        if not legacy:
            try:
                # A failed PostgreSQL SELECT aborts its transaction: contain it before retry writes.
                async with self.session.begin_nested():
                    saved_preferences = await self.preferences_reader(
                        self.session, {user_id for user_id, _ in recipients}
                    )
            except PreferencesReaderUnavailable:
                message.next_attempt_at = datetime.now(UTC) + timedelta(minutes=5)
                log.warning("outbox %s: preferences reader not deployed; deferred", message.id)
                return
            except Exception as exc:
                self._retry(message, exc)
                return
        emails = []
        for user_id, address in recipients:
            preferences = DeliveryPreferences(timezone="Europe/Moscow")
            if not legacy:
                saved = saved_preferences.get(user_id)
                preferences = resolve_delivery_preferences(
                    saved.locale if saved else None, saved.timezone if saved else None
                )
            try:
                subject, body = render(
                    message.kind,
                    payload,
                    self.public_url,
                    locale=preferences.locale,
                    timezone=preferences.timezone,
                )
            except Exception as exc:
                log.warning("outbox %s: cannot render (%s)", message.id, type(exc).__name__)
                self._finish(message, OutboxStatus.FAILED)
                return
            emails.append(Email(address, subject, body))
        try:
            for email in emails:
                await self.notifier.send(email)
        except Exception as exc:
            self._retry(message, exc)
            return
        self._finish(message, OutboxStatus.SENT)

    def _retry(self, message: OutboxMessage, exc: Exception) -> None:
        message.attempts += 1
        log.warning(
            "outbox %s attempt %d failed: %s", message.id, message.attempts, type(exc).__name__
        )
        if message.attempts >= MAX_ATTEMPTS:
            self._finish(message, OutboxStatus.FAILED)
        else:
            # 1, 2, 4 ... минут: временный сбой почты не теряет письма и не долбит сервер
            delay = timedelta(minutes=2 ** (message.attempts - 1))
            message.next_attempt_at = datetime.now(UTC) + delay

    @staticmethod
    def _finish(message: OutboxMessage, status: OutboxStatus) -> None:
        message.status = status
        message.payload_enc = None
        if status == OutboxStatus.SENT:
            message.sent_at = datetime.now(UTC)

    async def _recipients(self, message: OutboxMessage) -> list[tuple[uuid.UUID, str]]:
        """Активные адресаты; кандидату и компании — только с подтверждённой почтой."""
        query = select(User.id, User.email).where(User.is_active.is_(True))
        if message.recipient_type == RecipientType.USER:
            query = query.where(User.id == message.recipient_id)
        elif message.recipient_type == RecipientType.PROFILE:
            query = query.join(CandidateProfile, CandidateProfile.user_id == User.id).where(
                CandidateProfile.id == message.recipient_id, User.email_verified.is_(True)
            )
        else:
            query = query.join(CompanyMember, CompanyMember.user_id == User.id).where(
                CompanyMember.company_id == message.recipient_id, User.email_verified.is_(True)
            )
        rows = (await self.session.execute(query)).all()
        return list({email.casefold(): (user_id, email) for user_id, email in rows}.values())
