"""Шаблоны писем: тема и текст по виду письма. Только простой текст — без HTML и трекинга.

Темы статичные: данные пользователей (названия компаний, вакансий) попадают только в текст.
Ссылки с токенами используют фрагмент (#token=...): он не уходит на сервер и в логи прокси.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.integrations.localization import resolve_delivery_preferences

Payload = dict[str, Any]
Renderer = Callable[[Payload, str], tuple[str, str]]

_SIGNATURE = "\n\n— IT Match"


def _when(iso: str, timezone: str, locale: str = "ru") -> str:
    moment = datetime.fromisoformat(iso)
    if moment.tzinfo is None:
        raise ValueError("Interview time requires a UTC offset")
    local = moment.astimezone(ZoneInfo(timezone))
    if locale == "ru" and timezone == "Europe/Moscow":
        return local.strftime("%d.%m.%Y %H:%M МСК")
    pattern = "%Y-%m-%d %H:%M" if locale == "en" else "%d.%m.%Y %H:%M"
    return f"{local.strftime(pattern)} {timezone} (UTC{local.strftime('%z')})"


def _salary(payload: Payload) -> str:
    return f"{payload['salary_min']:,} – {payload['salary_max']:,} ₽".replace(",", " ")


def _verify_email(payload: Payload, url: str) -> tuple[str, str]:
    vacancy = f"&vacancy={payload['vacancy_id']}" if payload.get("vacancy_id") else ""
    return "Подтвердите почту", (
        "Здравствуйте!\n\nЧтобы завершить регистрацию, откройте ссылку (действует 24 часа):\n"
        f"{url}/verify-email#token={payload['token']}{vacancy}\n\n"
        "Если вы не регистрировались, просто проигнорируйте письмо."
    )


def _account_exists(_: Payload, url: str) -> tuple[str, str]:
    return "Попытка регистрации", (
        "Здравствуйте!\n\nКто-то (возможно, вы) пытался зарегистрироваться с этим адресом, "
        "но аккаунт уже существует.\n\n"
        f"Войти: {url}/login\nЗабыли пароль? {url}/forgot-password\n\n"
        "Если это были не вы, ничего делать не нужно: доступ к аккаунту не изменился."
    )


def _password_reset(payload: Payload, url: str) -> tuple[str, str]:
    return "Сброс пароля", (
        "Здравствуйте!\n\nЧтобы задать новый пароль, откройте ссылку (действует 1 час):\n"
        f"{url}/reset-password#token={payload['token']}\n\n"
        "Если вы не запрашивали сброс, проигнорируйте письмо: пароль останется прежним."
    )


def _offer_received(payload: Payload, url: str) -> tuple[str, str]:
    return "Новый оффер", (
        f"Компания «{payload['company']}» предлагает вам вакансию «{payload['vacancy']}» "
        f"с зарплатой {_salary(payload)}.\n\n"
        f"Ответить можно 7 дней:\n{url}/app/offers"
    )


def _offer_answered(payload: Payload, url: str) -> tuple[str, str]:
    if payload["accepted"]:
        return "Оффер принят", (
            f"Кандидат принял оффер по вакансии «{payload['vacancy']}». "
            f"Контакты доступны в разделе «Офферы»:\n{url}/company/offers"
        )
    return "Оффер отклонён", (
        f"Кандидат отклонил оффер по вакансии «{payload['vacancy']}».\n{url}/company/offers"
    )


def _company_status(payload: Payload, url: str) -> tuple[str, str]:
    if payload["status"] == "approved":
        return "Компания одобрена", (
            f"Компания «{payload['company']}» прошла модерацию: публикуйте вакансии и ищите "
            f"кандидатов в каталоге.\n{url}/company"
        )
    return "Компания заблокирована", (
        f"Компания «{payload['company']}» заблокирована модератором: вакансии скрыты, "
        "неотвеченные офферы отозваны."
    )


def _interview_invited(payload: Payload, url: str) -> tuple[str, str]:
    slots = "\n".join(f"• {_when(s, payload['_timezone'])}" for s in payload["slots"])
    return "Приглашение на собеседование", (
        f"Компания «{payload['company']}» приглашает вас на собеседование по вакансии "
        f"«{payload['vacancy']}». Проводит: {payload['interviewer']}.\n\n"
        f"Варианты времени:\n{slots}\n\n"
        f"Выберите удобное время или откажитесь в кабинете:\n{url}/app/interviews"
    )


def _interview_scheduled(payload: Payload, url: str) -> tuple[str, str]:
    return "Собеседование назначено", (
        f"Кандидат выбрал время собеседования по вакансии «{payload['vacancy']}»: "
        f"{_when(payload['when'], payload['_timezone'])}.\n{url}/company/interviews"
    )


def _interview_declined(payload: Payload, url: str) -> tuple[str, str]:
    return "Кандидат отказался от собеседования", (
        f"Кандидат отказался от собеседования по вакансии «{payload['vacancy']}».\n"
        f"{url}/company/interviews"
    )


def _interview_cancelled(payload: Payload, url: str) -> tuple[str, str]:
    return "Собеседование отменено", (
        f"Компания «{payload['company']}» отменила собеседование по вакансии "
        f"«{payload['vacancy']}».\n{url}/app/interviews"
    )


def _interview_result(payload: Payload, url: str) -> tuple[str, str]:
    if payload["passed"]:
        text = "Собеседование пройдено — компания может прислать вам оффер."
    else:
        text = "К сожалению, компания не готова продолжить. Отзыв — в кабинете."
    return "Итоги собеседования", (
        f"Итоги собеседования по вакансии «{payload['vacancy']}» в компании "
        f"«{payload['company']}»: {text}\n{url}/app/interviews"
    )


def _invitation_received(payload: Payload, url: str) -> tuple[str, str]:
    return "Приглашение от компании", (
        f"Компания «{payload['company']}» приглашает вас: «{payload['title']}», "
        f"зарплата {_salary(payload)}.\n\n"
        "Имя и контакты компания увидит, только если вы примете приглашение. "
        f"Ответить можно 14 дней:\n{url}/app/applications"
    )


def _invitation_answered(payload: Payload, url: str) -> tuple[str, str]:
    if payload["accepted"]:
        return "Приглашение принято", (
            f"Кандидат принял приглашение «{payload['title']}». "
            f"Контакты — в разделе «Приглашения и отклики»:\n{url}/company/applications"
        )
    return "Приглашение отклонено", (
        f"Кандидат отклонил приглашение «{payload['title']}».\n{url}/company/applications"
    )


def _response_received(payload: Payload, url: str) -> tuple[str, str]:
    return "Новый отклик", (
        f"Кандидат откликнулся на вакансию «{payload['title']}». "
        f"Карточка и контакты — в кабинете:\n{url}/company/applications"
    )


def _response_answered(payload: Payload, url: str) -> tuple[str, str]:
    if payload["accepted"]:
        return "Отклик принят", (
            f"Компания «{payload['company']}» ответила на ваш отклик «{payload['title']}». "
            f"Как связаться: {payload['contact']}\n{url}/app/applications"
        )
    return "Ответ на отклик", (
        f"Компания «{payload['company']}» не готова продолжить по отклику «{payload['title']}».\n"
        f"{url}/app/applications"
    )


TEMPLATES: dict[str, Renderer] = {
    "verify_email": _verify_email,
    "account_exists": _account_exists,
    "password_reset": _password_reset,
    "offer_received": _offer_received,
    "offer_answered": _offer_answered,
    "company_status": _company_status,
    "interview_invited": _interview_invited,
    "interview_scheduled": _interview_scheduled,
    "interview_declined": _interview_declined,
    "interview_cancelled": _interview_cancelled,
    "interview_result": _interview_result,
    "invitation_received": _invitation_received,
    "invitation_answered": _invitation_answered,
    "response_received": _response_received,
    "response_answered": _response_answered,
}


def _english(kind: str, p: Payload, url: str) -> tuple[str, str]:
    if kind == "verify_email":
        vacancy = f"&vacancy={p['vacancy_id']}" if p.get("vacancy_id") else ""
        return "Verify your email", (
            "Hello!\n\nTo complete registration, open this link (valid for 24 hours):\n"
            f"{url}/verify-email#token={p['token']}{vacancy}\n\n"
            "If you did not register, ignore this email."
        )
    if kind == "account_exists":
        return "Registration attempt", (
            "Hello!\n\nSomeone tried to register with this address, but the account exists.\n\n"
            f"Sign in: {url}/login\nForgot your password? {url}/forgot-password\n\n"
            "If this was not you, no action is needed. Your account access has not changed."
        )
    if kind == "password_reset":
        return "Reset your password", (
            "Hello!\n\nTo set a new password, open this link (valid for 1 hour):\n"
            f"{url}/reset-password#token={p['token']}\n\n"
            "If you did not request this, ignore this email. Your password will stay the same."
        )
    if kind == "offer_received":
        salary = f"{p['salary_min']:,} – {p['salary_max']:,} RUB"
        return "New offer", (
            f"{p['company']} offers you the position {p['vacancy']} with a salary of {salary}.\n\n"
            f"You have 7 days to respond:\n{url}/app/offers"
        )
    if kind == "offer_answered":
        if p["accepted"]:
            return "Offer accepted", (
                f"The candidate accepted the offer for {p['vacancy']}. "
                f"Contact details are in Offers:\n{url}/company/offers"
            )
        return "Offer declined", (
            f"The candidate declined the offer for {p['vacancy']}.\n{url}/company/offers"
        )
    if kind == "company_status":
        if p["status"] == "approved":
            return "Company approved", (
                f"{p['company']} passed moderation. Publish vacancies and find candidates.\n"
                f"{url}/company"
            )
        return "Company blocked", (
            f"{p['company']} was blocked by a moderator. Vacancies are hidden "
            "and unanswered offers have been withdrawn."
        )
    if kind == "interview_invited":
        slots = "\n".join(f"• {_when(s, p['_timezone'], 'en')}" for s in p["slots"])
        return "Interview invitation", (
            f"{p['company']} invites you to an interview for {p['vacancy']}. "
            f"Interviewer: {p['interviewer']}.\n\nAvailable times:\n{slots}\n\n"
            f"Choose a time or decline:\n{url}/app/interviews"
        )
    if kind == "interview_scheduled":
        return "Interview scheduled", (
            f"The candidate selected a time for {p['vacancy']}: "
            f"{_when(p['when'], p['_timezone'], 'en')}.\n{url}/company/interviews"
        )
    if kind == "interview_declined":
        return "Interview declined", (
            f"The candidate declined the interview for {p['vacancy']}.\n{url}/company/interviews"
        )
    if kind == "interview_cancelled":
        return "Interview cancelled", (
            f"{p['company']} cancelled the interview for {p['vacancy']}.\n{url}/app/interviews"
        )
    if kind == "interview_result":
        result = (
            "You passed the interview. The company may send you an offer."
            if p["passed"]
            else "The company is not ready to proceed. Feedback is in your account."
        )
        return "Interview results", (
            f"Interview results for {p['vacancy']} at {p['company']}: {result}\n"
            f"{url}/app/interviews"
        )
    if kind == "invitation_received":
        salary = f"{p['salary_min']:,} – {p['salary_max']:,} RUB"
        return "Company invitation", (
            f"{p['company']} invites you: {p['title']}, salary {salary}.\n\n"
            "The company will see your name and contacts only if you accept. "
            f"You have 14 days to respond:\n{url}/app/applications"
        )
    if kind == "invitation_answered":
        if p["accepted"]:
            return "Invitation accepted", (
                f"The candidate accepted {p['title']}. Contact details are in Applications:\n"
                f"{url}/company/applications"
            )
        return "Invitation declined", (
            f"The candidate declined {p['title']}.\n{url}/company/applications"
        )
    if kind == "response_received":
        return "New application", (
            f"A candidate applied for {p['title']}. View their profile and contacts:\n"
            f"{url}/company/applications"
        )
    if kind == "response_answered":
        if p["accepted"]:
            return "Application accepted", (
                f"{p['company']} responded to your application for {p['title']}. "
                f"Contact: {p['contact']}\n{url}/app/applications"
            )
        return "Application response", (
            f"{p['company']} is not ready to proceed with {p['title']}.\n{url}/app/applications"
        )
    raise KeyError(kind)


def render(
    kind: str,
    payload: Payload,
    public_url: str,
    *,
    locale: str | None = None,
    timezone: str | None = "Europe/Moscow",
) -> tuple[str, str]:
    preferences = resolve_delivery_preferences(locale, timezone)
    payload = {**payload, "_timezone": preferences.timezone}
    url = public_url.rstrip("/")
    subject, body = (
        _english(kind, payload, url)
        if preferences.locale == "en"
        else TEMPLATES[kind](payload, url)
    )
    return subject, body + _SIGNATURE
