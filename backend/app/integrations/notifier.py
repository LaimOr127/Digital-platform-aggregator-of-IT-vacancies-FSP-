"""Канал доставки уведомлений. Интерфейс Notifier: сейчас — почта (SMTP), Telegram и другие
каналы подключаются новой реализацией без изменений в сервисах."""

import asyncio
import smtplib
import ssl
from abc import ABC, abstractmethod
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import urlsplit

from app.core.config import Settings

_TIMEOUT_SECONDS = 15


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    body: str


class Notifier(ABC):
    @abstractmethod
    async def send(self, email: Email) -> None:
        """Доставить письмо; любая ошибка — повод повторить попытку позже."""


class SmtpNotifier(Notifier):
    """Отправка через SMTP (в dev — Mailpit, в prod — почтовый сервис из .env)."""

    def __init__(self, settings: Settings) -> None:
        if settings.is_prod:
            host = settings.smtp_host.lower().strip()
            sender_domain = parseaddr(settings.smtp_from)[1].rpartition("@")[2].lower()
            public_url = urlsplit(settings.public_url)
            if (
                not host
                or host in {"mailpit", "localhost", "127.0.0.1", "::1"}
                or not sender_domain
                or sender_domain.endswith(".local")
            ):
                raise RuntimeError("Для рабочей почты задайте SMTP_HOST и SMTP_FROM в .env")
            if public_url.scheme != "https" or not public_url.hostname:
                raise RuntimeError("Задайте публичный HTTPS-адрес в PUBLIC_URL")
            if settings.smtp_user and not settings.smtp_starttls:
                raise RuntimeError("Включите SMTP_STARTTLS для SMTP с авторизацией")
        self._host = settings.smtp_host
        self._port = settings.smtp_port
        self._user = settings.smtp_user
        self._password = settings.smtp_password.get_secret_value()
        self._sender = settings.smtp_from
        self._starttls = settings.smtp_starttls

    async def send(self, email: Email) -> None:
        # smtplib синхронный: отправка в отдельном потоке не блокирует остальные задачи worker
        await asyncio.to_thread(self._send_sync, self._message(email))

    def _message(self, email: Email) -> EmailMessage:
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.body)
        return message

    def _send_sync(self, message: EmailMessage) -> None:
        with smtplib.SMTP(self._host, self._port, timeout=_TIMEOUT_SECONDS) as smtp:
            if self._starttls:
                # без контекста smtplib шифрует, но не проверяет сертификат сервера (MITM)
                smtp.starttls(context=ssl.create_default_context())
            if self._user:
                smtp.login(self._user, self._password)
            smtp.send_message(message)
