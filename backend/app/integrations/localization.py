"""Internal locale contract; provider diagnostics are never user-facing messages."""

from dataclasses import dataclass
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class DeliveryPreferences:
    locale: Literal["ru", "en"] = "ru"
    timezone: str = "UTC"


def resolve_request_locale(accept_language: str | None) -> Literal["ru", "en"]:
    """The API client sends one effective language; all other values retain RU fallback."""
    return "en" if accept_language and accept_language.strip().lower() == "en" else "ru"


def resolve_delivery_preferences(
    locale: str | None = None, timezone: str | None = None
) -> DeliveryPreferences:
    """Invalid input falls back independently; auto locale is Russian at delivery."""
    language: Literal["ru", "en"] = "en" if locale == "en" else "ru"
    zone = timezone if isinstance(timezone, str) else "UTC"
    try:
        ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError):
        zone = "UTC"
    return DeliveryPreferences(language, zone)


_ERRORS = {
    "bad_request": ("Некорректный запрос", "Invalid request"),
    "not_found": ("Объект не найден", "Not found"),
    "forbidden": ("Недостаточно прав", "Access denied"),
    "unauthorized": ("Войдите в аккаунт", "Sign in to continue"),
    "mfa_expired": ("Сессия входа истекла — войдите заново", "Sign-in session expired"),
    "wrong_password": ("Неверный пароль", "Incorrect password"),
    "email_not_verified": ("Подтвердите почту", "Verify your email"),
    "invalid_link": ("Ссылка недействительна или истекла", "Invalid or expired link"),
    "conflict": ("Конфликт данных", "Data conflict"),
    "invalid_state": (
        "Действие недоступно в текущем состоянии",
        "Action unavailable in this state",
    ),
    "rate_limited": ("Слишком много запросов", "Too many requests"),
    "service_unavailable": ("Сервис временно недоступен", "Service temporarily unavailable"),
    "validation_error": ("Некорректные данные", "Invalid data"),
    "http_error": ("Ошибка запроса", "Request failed"),
    "internal_error": ("Внутренняя ошибка", "Internal error"),
    "fsp_verification_failed": ("Неверный или просроченный код", "Invalid or expired code"),
    "unsupported_file": ("Формат файла не поддерживается", "Unsupported file format"),
    "unsafe_url": ("Адрес недопустим", "URL is not allowed"),
    "unknown_skills": ("Неизвестные навыки", "Unknown skills"),
    "null_not_allowed": ("Поле не может быть пустым", "Field cannot be null"),
    "unknown_category": ("Неизвестная категория", "Unknown category"),
    "invalid_answers": ("Некорректные ответы", "Invalid answers"),
    "invalid_cursor": ("Некорректный указатель страницы", "Invalid page cursor"),
    "contacts_required": ("Укажите контакты", "Contact details required"),
    "invalid_slot": ("Некорректное время собеседования", "Invalid interview time"),
}


def localized_error_message(code: str, locale: str | None = None) -> str:
    """Opt-in code catalog; never infer locale from exception text or provider language.

    Shared codes (for example conflict) can carry distinct domain reasons. HTTP handlers
    must preserve a more specific safe message unless they have an unambiguous message key.
    """
    return _ERRORS.get(code, _ERRORS["internal_error"])[locale == "en"]
