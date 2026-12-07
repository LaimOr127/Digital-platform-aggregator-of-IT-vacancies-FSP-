"""Opt-in HTTP translations; unknown reasons and interpolated source data stay intact."""

import re
from typing import Any

from app.core.validation import humanize
from app.integrations.localization import localized_error_message

# Match both code and exact server-owned reason: shared codes are not message keys.
_REASONS = {
    "unauthorized": {
        "authentication required": "Sign in to continue",
        "неверный email или пароль": "Invalid email or password",
        "invalid token": "Invalid token",
        "invalid refresh token": "Invalid refresh token",
        "refresh token missing": "Refresh token missing",
        "неверный или просроченный код подключения": "Invalid or expired enrollment code",
        "неверный или уже использованный код": "Invalid or already used code",
    },
    "forbidden": {
        "access denied": "Access denied",
        "no company": "Company membership required",
        "csrf check failed": "CSRF check failed",
        "профиль компании меняет владелец": "Only the owner can edit the company profile",
        "аккаунт компании удаляется через поддержку": "Contact support to delete a company account",
        "нельзя заблокировать самого себя": "You cannot block yourself",
        "подбор по вакансии доступен работодателю": "Vacancy matching is available to employers",
        "оценка под вакансию доступна работодателю": "Vacancy assessment is available to employers",
        "контакты доступны после того, как кандидат примет оффер": (
            "Contact details are available after the candidate accepts the offer"
        ),
        "контакты откроются, когда кандидат примет приглашение": (
            "Contact details will be available when the candidate accepts the invitation"
        ),
    },
    "mfa_expired": {
        "сессия входа истекла — войдите заново": "Sign-in session expired — sign in again",
    },
    "wrong_password": {"неверный пароль": "Incorrect password"},
    "email_not_verified": {
        "подтвердите почту — ссылка в письме после регистрации": (
            "Verify your email using the link sent after registration"
        ),
    },
    "invalid_link": {
        "ссылка недействительна или устарела — запросите новую": (
            "Invalid or expired link — request a new one"
        ),
    },
    "not_found": {
        "вакансия не найдена": "Vacancy not found",
        "вакансия не найдена или снята с публикации": "Vacancy not found or no longer published",
        "кандидат не найден или скрыл профиль": "Candidate not found or profile hidden",
        "паспорт не найден": "Passport not found",
        "модель не найдена": "Model not found",
        "администратор не найден": "Administrator not found",
        "пользователь с таким email не найден": "User with this email not found",
        "аккаунт ФСП не привязан": "FSP account is not linked",
        "спортсмен ФСП не найден": "FSP athlete not found",
        "сначала привяжите и подтвердите аккаунт ФСП": "Link and verify your FSP account first",
        "Интеграция с ФСП доступна на стенде разработки": (
            "FSP integration is available in the development environment"
        ),
    },
    "conflict": {
        "Конфликт данных": "Data conflict",
        "email уже зарегистрирован": "Email is already registered",
        "2FA уже настроена — введите код из приложения": (
            "2FA is already set up — enter the code from your app"
        ),
        "сначала настройте приложение-аутентификатор": "Set up your authenticator app first",
        "вы уже ответили на эту задачу": "You have already answered this task",
        "вы уже пожаловались на эту вакансию": "You have already reported this vacancy",
        "завершите начатый тест": "Complete the test you started",
        "паспорт уже выпускается — обновите страницу": (
            "Your passport is being generated — refresh the page"
        ),
        "аккаунт ФСП уже привязан — сначала отвяжите его": (
            "An FSP account is already linked — unlink it first"
        ),
        "кандидат уже приглашён на эту вакансию — дождитесь ответа": (
            "The candidate is already invited to this vacancy — wait for a response"
        ),
        "по этому контакту уже есть собеседование — дождитесь ответа": (
            "An interview already exists for this contact — wait for a response"
        ),
        "по этому собеседованию или вакансии оффер уже отправлен — дождитесь ответа": (
            "An offer has already been sent for this interview or vacancy — wait for a response"
        ),
        "с этим кандидатом уже есть открытое приглашение или отклик — дождитесь ответа": (
            "An invitation or application with this candidate is already open — wait for a response"
        ),
        "с этой компанией уже есть открытый отклик или приглашение — дождитесь ответа": (
            "An application or invitation with this company is already open — wait for a response"
        ),
        "Idempotency-Key уже использован для другого оффера": (
            "Idempotency-Key has already been used for another offer"
        ),
    },
    "invalid_state": {
        "вакансия заблокирована модератором": "The vacancy has been blocked by a moderator",
        "вакансия уже заблокирована": "The vacancy is already blocked",
        "вакансия не заблокирована": "The vacancy is not blocked",
        "пользователь уже заблокирован": "The user is already blocked",
        "пользователь не заблокирован": "The user is not blocked",
        "время на тест вышло — ответы не засчитаны": "Test time expired — answers were not counted",
        "тест уже завершён": "The test has already ended",
        "задача предназначена для другой специализации или грейда": (
            "This task is for a different specialization or grade"
        ),
        "категория подтверждена тестом — сменить её можно в опросе": (
            "The category is verified by a test — change it in the survey"
        ),
        "модель не ответила — попробуйте ещё раз позже": (
            "The model did not respond — try again later"
        ),
        "на это приглашение уже нельзя ответить": "This invitation no longer accepts a response",
        "на этот оффер уже нельзя ответить": "This offer no longer accepts a response",
        "некорректный курсор": "Invalid page cursor",
        "ответить можно только на открытое обращение": (
            "Only an open application accepts a response"
        ),
        "отменить можно только предстоящее собеседование": (
            "Only an upcoming interview can be cancelled"
        ),
        "отозвать можно только оффер, ожидающий ответа": (
            "Only an offer awaiting a response can be withdrawn"
        ),
        "оффер отправляется после успешного собеседования": (
            "An offer requires a successful interview"
        ),
        "результат отмечается для назначенного собеседования": (
            "Results require a scheduled interview"
        ),
        "сначала пройдите опрос: специализация и заявленный грейд": (
            "Complete the survey first: specialization and declared grade"
        ),
        "собеседование ещё не прошло": "The interview has not taken place yet",
        "собеседование назначается после принятого приглашения или отклика": (
            "Schedule an interview after an invitation or application is accepted"
        ),
        "собеседование не связано с приглашением или откликом": (
            "The interview is not linked to an invitation or application"
        ),
        "укажите грейд в профиле — путь роста строится от него": (
            "Set your profile grade to build a growth path"
        ),
        "укажите специализацию вакансии — по ней подбираются задания": (
            "Set the vacancy specialization to select tasks"
        ),
        "языковая модель не подключена — её включает администратор": (
            "No language model is connected — an administrator must enable it"
        ),
        "Пройдите опрос в разделе «Профиль → Грейд»: задачи подбираются по специализации": (
            "Complete the survey in Profile → Grade: tasks are selected by specialization"
        ),
    },
    "rate_limited": {
        "слишком много попыток — попробуйте позже": "Too many attempts — try again later",
        "слишком много неверных кодов — попробуйте через 15 минут": (
            "Too many incorrect codes — try again in 15 minutes"
        ),
        "слишком много попыток, запросите новый код": "Too many attempts — request a new code",
    },
    "service_unavailable": {
        "файл обрабатывается слишком долго": "File processing took too long",
        "ФСП временно недоступна": "FSP is temporarily unavailable",
        "ФСП вернула неожиданный ответ": "FSP returned an unexpected response",
        "Сервис пакетного импорта недоступен": "Batch import service unavailable",
        "Сервис внешних подключений недоступен": "External connection service unavailable",
    },
    "fsp_verification_failed": {
        "неверный или просроченный код": "Invalid or expired code",
        "код устарел — запросите новый": "Code expired — request a new one",
        "код выдан для другого аккаунта ФСП": "The code was issued for another FSP account",
    },
    "unsupported_file": {
        "файл больше 5 МБ": "File exceeds 5 MB",
        "файл больше 5 МиБ": "File exceeds 5 MiB",
        "нужен файл PDF или DOCX": "A PDF or DOCX file is required",
        "PDF защищён паролем": "PDF is password protected",
        "не удалось прочитать PDF": "Could not read PDF",
        "слишком большой документ": "Document is too large",
        "в файле нет текста — возможно, это скан; загрузите PDF с текстовым слоем или DOCX": (
            "The file has no text and may be a scan; upload a text-based PDF or DOCX"
        ),
    },
    "unsafe_url": {
        "адрес модели должен начинаться с https://": "Model URL must start with https://",
        "нужен https:// (http разрешается только для локальной модели)": (
            "HTTPS is required (HTTP is allowed only for a local model)"
        ),
        "адрес указывает на внутренний сервис": "The URL points to an internal service",
    },
    "contacts_required": {
        "укажите в профиле хотя бы один контакт: телефон, Telegram или почту": (
            "Add at least one profile contact: phone, Telegram or email"
        ),
    },
    "invalid_slot": {
        "время собеседования — не раньше чем через час": (
            "Interview time must be at least an hour away"
        ),
        "время собеседования — не позже чем через 30 дней": "Interview time must be within 30 days",
        "выберите один из предложенных вариантов времени": "Choose one of the proposed times",
        "это время уже прошло — выберите другое": "This time has passed — choose another",
    },
    "invalid_answers": {
        "число ответов не совпадает с числом заданий": "Answer count does not match task count",
    },
    "unknown_category": {"неизвестная категория": "Unknown category"},
    "bad_request": {
        "salary_max должен быть не меньше salary_min": "salary_max must be at least salary_min",
        "выберите город из списка": "Choose a city from the list",
        "Не удалось подтвердить состояние операции": "Could not verify the operation state",
    },
}

_DEFAULT_CODES = frozenset(
    {
        "bad_request",
        "not_found",
        "forbidden",
        "unauthorized",
        "email_not_verified",
        "invalid_link",
        "conflict",
        "invalid_state",
        "rate_limited",
        "service_unavailable",
        "unsupported_file",
        "unsafe_url",
        "unknown_skills",
        "null_not_allowed",
        "unknown_category",
        "invalid_answers",
        "invalid_cursor",
        "contacts_required",
        "invalid_slot",
        "fsp_verification_failed",
    }
)

# Translate only the controlled template; capture groups retain the original values.
_TEMPLATES = {
    "conflict": [
        (
            r"кандидат отказался — пригласить снова можно с (\d{2}\.\d{2}\.\d{4})",
            "The candidate declined — you can invite again from {}",
        ),
        (
            r"кандидат отклонил ваш оффер — повторно можно с (\d{2}\.\d{2}\.\d{4})",
            "The candidate declined your offer — you can send another from {}",
        ),
        (
            r"следующую задачу можно решить с (\d{2}\.\d{2}\.\d{4})",
            "The next task is available from {}",
        ),
    ],
    "invalid_state": [
        (
            r"категория подтверждена недавно: сменить специализацию можно с (\d{2}\.\d{2}\.\d{4})",
            "The category was recently verified: you can change specialization from {}",
        ),
    ],
    "null_not_allowed": [(r"поле ([a-z_]+) не может быть пустым", "Field {} cannot be null")],
    "unknown_skills": [(r"неизвестные навыки: (.+)", "Unknown skills: {}")],
}


def http_error_message(code: str, message: str, locale: str) -> str:
    if locale != "en":
        return message
    if message == code and code in _DEFAULT_CODES:
        return localized_error_message(code, locale)
    if message in _REASONS.get(code, {}):
        return _REASONS[code][message]
    for pattern, template in _TEMPLATES.get(code, []):
        match = re.fullmatch(pattern, message)
        if match:
            return template.format(*match.groups())
    return message


_VALIDATION_FIXED = {
    "missing": "Required field",
    "string_pattern_mismatch": "Invalid value",
    "enum": "Choose a value from the list",
    "literal_error": "Choose a value from the list",
    "int_parsing": "An integer is required",
    "int_type": "An integer is required",
    "bool_parsing": "Yes or no is required",
    "uuid_parsing": "Invalid identifier",
    "json_invalid": "Invalid JSON",
    "url_parsing": "Invalid URL",
}
_VALIDATION_BOUNDS = {
    "string_too_short": "At least {min_length} characters",
    "string_too_long": "At most {max_length} characters",
    "too_short": "At least {min_length}",
    "too_long": "At most {max_length}",
    "greater_than_equal": "At least {ge}",
    "greater_than": "Greater than {gt}",
    "less_than_equal": "At most {le}",
    "less_than": "Less than {lt}",
}
_VALIDATION_REASONS = {
    "пароль должен содержать буквы и цифры/символы и не быть однообразным": (
        "Password must contain letters and numbers/symbols and must not be repetitive"
    ),
    "нужно согласие на обработку персональных данных": (
        "Consent to personal data processing is required"
    ),
    "salary_max должен быть не меньше salary_min": "salary_max must be at least salary_min",
    "выберите город из списка": "Choose a city from the list",
    "ожидается часовой пояс IANA": "An IANA time zone is required",
    "для онлайн-встречи нужна ссылка https://": "An online meeting requires an HTTPS URL",
    "Выберите хотя бы один формат работы": "Choose at least one work format",
    "слишком длинный ответ": "Answer is too long",
    "Нужен внутренний путь портала": "An internal portal path is required",
    "Укажите один исход авторизации": "Specify one authorization outcome",
    "Версия выходит за пределы BIGINT": "Version exceeds the BIGINT range",
    "Элемент или внешний источник выбран дважды": "Item or external source selected twice",
    "Ошибке источника должна соответствовать фаза": "Source error must match its phase",
    "Несогласованные источники или варианты в результате": "Inconsistent sources or result options",
    "Поле или вариант выбраны дважды": "Field or option selected twice",
}


def http_validation_message(error: dict[str, Any], locale: str) -> str:
    if locale != "en":
        return humanize(error)
    kind = error.get("type", "")
    if kind in _VALIDATION_FIXED:
        return _VALIDATION_FIXED[kind]
    if kind in _VALIDATION_BOUNDS:
        return _VALIDATION_BOUNDS[kind].format(**error.get("ctx", {}))
    if kind == "value_error":
        message = humanize(error)
        if "email address" in str(error.get("msg", "")):
            return "Invalid email"
        return _VALIDATION_REASONS.get(message, message)
    return "Invalid value"
