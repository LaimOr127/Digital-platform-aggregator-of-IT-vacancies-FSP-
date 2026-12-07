"""Pure contact actions. Call only after the owning service has granted disclosure.

Creating an action does not open an app, enqueue a message, or confirm delivery.
"""

import re
import unicodedata
from enum import StrEnum
from typing import Literal
from urllib.parse import quote, unquote, urlsplit

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, model_validator

from app.core.errors import AppError


class Channel(StrEnum):
    EMAIL = "email"
    TELEGRAM = "telegram"
    WHATSAPP = "whatsapp"
    SMS = "sms"
    WECHAT = "wechat"


class InvalidContactActionError(AppError):
    code = "bad_request"

    def __init__(self) -> None:
        super().__init__("Invalid contact action")


class ContactAction(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    channel: Channel
    kind: Literal["open_url", "copy_identifier"]
    status: Literal["action_ready"] = "action_ready"
    value: str

    @model_validator(mode="after")
    def validate_action(self) -> "ContactAction":
        raw = self.value
        if self.channel == Channel.EMAIL:
            raw = unquote(raw.removeprefix("mailto:"))
        elif self.channel == Channel.WHATSAPP:
            raw = "+" + raw.removeprefix("https://wa.me/")
        elif self.channel == Channel.SMS:
            raw = raw.removeprefix("sms:")
        try:
            kind, value = _build_action(self.channel, raw)
        except InvalidContactActionError:
            raise ValueError("Invalid contact action") from None
        if (self.kind, self.value) != (kind, value):
            raise ValueError("Invalid contact action")
        return self


# Reserved Telegram paths can perform actions rather than resolve public usernames.
_TELEGRAM_RESERVED = {
    "addemoji",
    "addlist",
    "addstickers",
    "addstyle",
    "addtheme",
    "auction",
    "auth",
    "boost",
    "call",
    "confirmphone",
    "contact",
    "giftcode",
    "invoice",
    "joinchat",
    "login",
    "m",
    "nft",
    "proxy",
    "setlanguage",
    "share",
    "socks",
    "web",
    "www",
    "a",
    "k",
    "z",
}


def _build_action(
    channel: Channel | str, value: str
) -> tuple[Literal["open_url", "copy_identifier"], str]:
    """Accept a single published address, never arbitrary URI schemes or message parameters."""
    try:
        channel = Channel(channel)
        if not isinstance(value, str) or not value or len(value) > 254:
            raise ValueError("Invalid value")
        if value != value.strip() or any(unicodedata.category(c).startswith("C") for c in value):
            raise ValueError("Unsafe value")
        if channel == Channel.EMAIL:
            address = validate_email(value, check_deliverability=False, allow_smtputf8=False)
            action = "mailto:" + quote(address.ascii_email, safe="@.")
        elif channel == Channel.TELEGRAM:
            username = value.removeprefix("@")
            if value.startswith("https://"):
                url = urlsplit(value)
                if url.query or url.fragment:
                    raise ValueError("Invalid Telegram link")
                if url.netloc == "t.me":
                    username = url.path.removeprefix("/")
                elif (
                    url.netloc.endswith(".t.me")
                    and url.path in {"", "/"}
                    and "?" not in value
                    and "#" not in value
                ):
                    username = url.netloc.removesuffix(".t.me")
                else:
                    raise ValueError("Invalid Telegram link")
            # App policy: 4-32 ASCII characters for published names, including collectibles.
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", username):
                raise ValueError("Invalid username")
            if username.lower() in _TELEGRAM_RESERVED:
                raise ValueError("Reserved Telegram path")
            action = f"https://t.me/{username}"
        elif channel in {Channel.WHATSAPP, Channel.SMS}:
            if not re.fullmatch(r"\+[1-9][0-9]{6,14}", value):
                raise ValueError("Expected international phone number")
            action = f"https://wa.me/{value[1:]}" if channel == Channel.WHATSAPP else f"sms:{value}"
        else:
            # Conservative product syntax, not a claim about Tencent's identifier rules.
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
                raise ValueError("Invalid identifier")
            return "copy_identifier", value
        return "open_url", action
    except (ValueError, TypeError, EmailNotValidError):
        raise InvalidContactActionError() from None


def build_contact_action(channel: Channel | str, value: str) -> ContactAction:
    kind, action = _build_action(channel, value)
    return ContactAction(channel=Channel(channel), kind=kind, value=action)
