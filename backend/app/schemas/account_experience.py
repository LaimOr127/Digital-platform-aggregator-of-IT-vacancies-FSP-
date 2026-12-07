"""HTTP-контракт настроек аккаунта и обучения по серверным фактам."""

from functools import cache
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import available_timezones

from pydantic import MISSING, AfterValidator, BaseModel, ConfigDict, Field

# ISO 3166-1 alpha-2, pycountry/databases/iso3166-1.json, 2026-12-07.
# fmt: off
Country = Literal[
    "AD", "AE", "AF", "AG", "AI", "AL", "AM", "AO", "AQ", "AR", "AS", "AT", "AU", "AW", "AX",
    "AZ", "BA", "BB", "BD", "BE", "BF", "BG", "BH", "BI", "BJ", "BL", "BM", "BN", "BO", "BQ",
    "BR", "BS", "BT", "BV", "BW", "BY", "BZ", "CA", "CC", "CD", "CF", "CG", "CH", "CI", "CK",
    "CL", "CM", "CN", "CO", "CR", "CU", "CV", "CW", "CX", "CY", "CZ", "DE", "DJ", "DK", "DM",
    "DO", "DZ", "EC", "EE", "EG", "EH", "ER", "ES", "ET", "FI", "FJ", "FK", "FM", "FO", "FR",
    "GA", "GB", "GD", "GE", "GF", "GG", "GH", "GI", "GL", "GM", "GN", "GP", "GQ", "GR", "GS",
    "GT", "GU", "GW", "GY", "HK", "HM", "HN", "HR", "HT", "HU", "ID", "IE", "IL", "IM", "IN",
    "IO", "IQ", "IR", "IS", "IT", "JE", "JM", "JO", "JP", "KE", "KG", "KH", "KI", "KM", "KN",
    "KP", "KR", "KW", "KY", "KZ", "LA", "LB", "LC", "LI", "LK", "LR", "LS", "LT", "LU", "LV",
    "LY", "MA", "MC", "MD", "ME", "MF", "MG", "MH", "MK", "ML", "MM", "MN", "MO", "MP", "MQ",
    "MR", "MS", "MT", "MU", "MV", "MW", "MX", "MY", "MZ", "NA", "NC", "NE", "NF", "NG", "NI",
    "NL", "NO", "NP", "NR", "NU", "NZ", "OM", "PA", "PE", "PF", "PG", "PH", "PK", "PL", "PM",
    "PN", "PR", "PS", "PT", "PW", "PY", "QA", "RE", "RO", "RS", "RU", "RW", "SA", "SB", "SC",
    "SD", "SE", "SG", "SH", "SI", "SJ", "SK", "SL", "SM", "SN", "SO", "SR", "SS", "ST", "SV",
    "SX", "SY", "SZ", "TC", "TD", "TF", "TG", "TH", "TJ", "TK", "TL", "TM", "TN", "TO", "TR",
    "TT", "TV", "TW", "TZ", "UA", "UG", "UM", "US", "UY", "UZ", "VA", "VC", "VE", "VG", "VI",
    "VN", "VU", "WF", "WS", "YE", "YT", "ZA", "ZM", "ZW",
]

# ISO 4217, SIX List One (list-one.xml), Pblshd="2026-09-17".
Currency = Literal[
    "AED", "AFN", "ALL", "AMD", "AOA", "ARS", "AUD", "AWG", "AZN", "BAM", "BBD", "BDT", "BHD",
    "BIF", "BMD", "BND", "BOB", "BOV", "BRL", "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF",
    "CHE", "CHF", "CHW", "CLF", "CLP", "CNY", "COP", "COU", "CRC", "CUP", "CVE", "CZK", "DJF",
    "DKK", "DOP", "DZD", "EGP", "ERN", "ETB", "EUR", "FJD", "FKP", "GBP", "GEL", "GHS", "GIP",
    "GMD", "GNF", "GTQ", "GYD", "HKD", "HNL", "HTG", "HUF", "IDR", "ILS", "INR", "IQD", "IRR",
    "ISK", "JMD", "JOD", "JPY", "KES", "KGS", "KHR", "KMF", "KPW", "KRW", "KWD", "KYD", "KZT",
    "LAK", "LBP", "LKR", "LRD", "LSL", "LYD", "MAD", "MDL", "MGA", "MKD", "MMK", "MNT", "MOP",
    "MRU", "MUR", "MVR", "MWK", "MXN", "MXV", "MYR", "MZN", "NAD", "NGN", "NIO", "NOK", "NPR",
    "NZD", "OMR", "PAB", "PEN", "PGK", "PHP", "PKR", "PLN", "PYG", "QAR", "RON", "RSD", "RUB",
    "RWF", "SAR", "SBD", "SCR", "SDG", "SEK", "SGD", "SHP", "SLE", "SOS", "SRD", "SSP", "STN",
    "SVC", "SYP", "SZL", "THB", "TJS", "TMT", "TND", "TOP", "TRY", "TTD", "TWD", "TZS", "UAH",
    "UGX", "USD", "USN", "UYI", "UYU", "UYW", "UZS", "VED", "VES", "VND", "VUV", "WST", "XAD",
    "XAF", "XAG", "XAU", "XBA", "XBB", "XBC", "XBD", "XCD", "XCG", "XDR", "XOF", "XPD", "XPF",
    "XPT", "XSU", "XTS", "XUA", "XXX", "YER", "ZAR", "ZMW", "ZWG",
]
# fmt: on


@cache
def _iana_names() -> set[str]:
    return available_timezones() - {"localtime", "posixrules"}


def _timezone(value: str) -> str:
    if value not in _iana_names():
        raise ValueError("ожидается часовой пояс IANA")
    return value


Locale = Literal["ru", "en"]
Timezone = Annotated[
    str, Field(max_length=128, description="IANA time zone"), AfterValidator(_timezone)
]


class PreferencesOut(BaseModel):
    locale: Locale | None = Field(description="Ручной выбор языка. null включает автовыбор.")
    country: Country | None
    currency: Currency = Field(description="Валюта аккаунта. Исходное значение RUB.")
    timezone: Timezone = Field(description="Зона аккаунта. До первого сохранения возвращается UTC.")


class PreferencesPatch(BaseModel):
    """Изменить только переданные поля. null сбрасывает язык или страну."""

    model_config = ConfigDict(extra="forbid")

    locale: Locale | None = None
    country: Country | None = None
    currency: Currency | MISSING = MISSING
    timezone: Timezone | MISSING = MISSING


class PreferencesInitialize(BaseModel):
    """Заполнить каждое переданное поле только при отсутствии сохранённого выбора."""

    model_config = ConfigDict(extra="forbid")

    locale: Locale | MISSING = MISSING
    timezone: Timezone | MISSING = MISSING


class PreferencesInitializePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    initialize: PreferencesInitialize


OnboardingStepId = Literal[
    "profile_filled",
    "vacancies_opened",
    "application_sent",
    "application_answered",
    "application_answer_opened",
    "vacancy_created",
    "vacancy_published",
    "vacancy_link_copied",
    "application_received",
    "applications_opened",
    "interview_proposed",
]


class OnboardingStep(BaseModel):
    id: OnboardingStepId
    completed: bool


class OnboardingOut(BaseModel):
    role: Literal["candidate", "employer"]
    status: Literal["active", "skipped", "completed"]
    steps: list[OnboardingStep] = Field(description="Шаги текущей роли в порядке прохождения.")


class OnboardingPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["skip", "resume"]


class VacancyLinkCopiedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["vacancy_link_copied"]
    source_id: UUID = Field(description="UUID опубликованной вакансии текущей компании.")


class ApplicationAnswerOpenedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["application_answer_opened"]
    source_id: UUID = Field(description="UUID своего отклика, на который получен ответ.")


OnboardingEventIn = Annotated[
    VacancyLinkCopiedIn | ApplicationAnswerOpenedIn, Field(discriminator="action")
]
