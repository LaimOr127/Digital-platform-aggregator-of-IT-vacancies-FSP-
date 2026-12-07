"""HTTP locale contract through the real app, isolated SQLite and synthetic accounts."""

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError, register_error_handlers
from app.core.http_messages import http_error_message, http_validation_message
from app.db.session import get_session
from app.integrations.localization import resolve_request_locale
from tests.helpers import PASSWORD, bearer, register_candidate, register_employer


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, "ru"),
        ("", "ru"),
        (" Ru ", "ru"),
        (" EN ", "en"),
        ("en", "en"),
        ("en-US", "ru"),
        ("en,ru", "ru"),
        ("en;q=1", "ru"),
        ("auto", "ru"),
    ],
)
def test_request_locale_contract(header, expected):
    assert resolve_request_locale(header) == expected


@pytest.mark.parametrize(
    ("code", "message", "expected"),
    [
        ("conflict", "завершите начатый тест", "Complete the test you started"),
        (
            "conflict",
            "сначала настройте приложение-аутентификатор",
            "Set up your authenticator app first",
        ),
        (
            "conflict",
            "кандидат отказался — пригласить снова можно с 07.12.2026",
            "The candidate declined — you can invite again from 07.12.2026",
        ),
        ("unknown_skills", "неизвестные навыки: 技能, python", "Unknown skills: 技能, python"),
        (
            "null_not_allowed",
            "поле full_name не может быть пустым",
            "Field full_name cannot be null",
        ),
        ("wrong_password", "неверный пароль", "Incorrect password"),
        (
            "mfa_expired",
            "сессия входа истекла — войдите заново",
            "Sign-in session expired — sign in again",
        ),
        (
            "forbidden",
            "профиль компании меняет владелец",
            "Only the owner can edit the company profile",
        ),
        ("conflict", "custom text 原文", "custom text 原文"),
        ("new_code", "new_code", "new_code"),
        ("new_code", "неверный пароль", "неверный пароль"),
        ("not_found", "not_found", "Not found"),
    ],
)
def test_controlled_reasons_preserve_specific_meaning_and_source_values(code, message, expected):
    assert http_error_message(code, message, "en") == expected
    assert http_error_message(code, message, "ru") == message


def test_unknown_validation_reason_is_preserved_without_input():
    assert (
        http_validation_message({"type": "new_kind", "input": "private"}, "en") == "Invalid value"
    )
    assert (
        http_validation_message(
            {"type": "value_error", "msg": "Value error, custom 原文", "input": "private"},
            "en",
        )
        == "custom 原文"
    )


@pytest.mark.parametrize("locale", ["ru", "en"])
async def test_anonymous_login_and_registration(client, locale):
    headers = {"Accept-Language": locale}
    response = await client.post(
        "/api/v1/auth/login",
        headers=headers,
        json={"email": "synthetic@example.org", "password": PASSWORD},
    )
    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "unauthorized",
            "message": "Invalid email or password"
            if locale == "en"
            else "неверный email или пароль",
        }
    }
    for role, field in [("candidate", "full_name"), ("employer", "company_name")]:
        response = await client.post(
            f"/api/v1/auth/register/{role}",
            headers=headers,
            json={"email": "invalid", "password": "abcdefghijk", field: "X", "consent": False},
        )
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "validation_error"
        assert error["message"] == ("Invalid data" if locale == "en" else "Некорректные данные")
        details = {entry["loc"][-1]: entry["msg"] for entry in error["details"]}
        assert details["email"] == ("Invalid email" if locale == "en" else "Некорректный email")
        assert details[field] == ("At least 2 characters" if locale == "en" else "Минимум 2 симв.")
        assert details["consent"] == (
            "Consent to personal data processing is required"
            if locale == "en"
            else "нужно согласие на обработку персональных данных"
        )
        assert details["password"] == (
            "Password must contain letters and numbers/symbols and must not be repetitive"
            if locale == "en"
            else "пароль должен содержать буквы и цифры/символы и не быть однообразным"
        )


@pytest.mark.parametrize("locale", ["ru", "en"])
@pytest.mark.parametrize("role", ["candidate", "employer"])
async def test_unverified_account_login_keeps_safe_reason(client, locale, role):
    email = f"unverified-{role}@example.org"
    field = "full_name" if role == "candidate" else "company_name"
    headers = {"Accept-Language": locale}
    registered = await client.post(
        f"/api/v1/auth/register/{role}",
        headers=headers,
        json={"email": email, "password": PASSWORD, field: "Имя 原文", "consent": True},
    )
    assert registered.status_code == 202
    denied = await client.post(
        "/api/v1/auth/login",
        headers=headers,
        json={"email": email, "password": PASSWORD},
    )
    assert denied.status_code == 403
    assert denied.json()["error"] == {
        "code": "email_not_verified",
        "message": "Verify your email using the link sent after registration"
        if locale == "en"
        else "подтвердите почту — ссылка в письме после регистрации",
    }


@pytest.mark.parametrize("locale", ["ru", "en"])
async def test_expired_mfa_session_keeps_restart_code(client, locale):
    response = await client.post(
        "/api/v1/auth/2fa/verify",
        headers={"Accept-Language": locale},
        json={"mfa_token": "synthetic-invalid-mfa-token", "code": "123456"},
    )
    assert response.status_code == 401
    assert response.json()["error"] == {
        "code": "mfa_expired",
        "message": "Sign-in session expired — sign in again"
        if locale == "en"
        else "сессия входа истекла — войдите заново",
    }
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("locale", ["ru", "en"])
async def test_anonymous_invalid_link_and_rate_limit(client, app, locale):
    headers = {"Accept-Language": locale}
    response = await client.post(
        "/api/v1/auth/verify-email",
        headers=headers,
        json={"token": "synthetic-invalid-email-token"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == {
        "code": "invalid_link",
        "message": "Invalid or expired link — request a new one"
        if locale == "en"
        else "ссылка недействительна или устарела — запросите новую",
    }
    # verify-email already consumed one attempt from the shared anonymous auth limit.
    app.state.rate_limits["auth"] = (2, 60)
    payload = {"email": "synthetic@example.org", "password": PASSWORD}
    assert (
        await client.post("/api/v1/auth/login", headers=headers, json=payload)
    ).status_code == 401
    response = await client.post("/api/v1/auth/login", headers=headers, json=payload)
    assert response.status_code == 429
    assert response.json()["error"] == {
        "code": "rate_limited",
        "message": "Too many attempts — try again later"
        if locale == "en"
        else "слишком много попыток — попробуйте позже",
    }


@pytest.mark.parametrize("role", ["guest", "candidate", "employer"])
@pytest.mark.parametrize("locale", ["ru", "en"])
async def test_role_errors_use_header_over_profile(client, role, locale):
    headers = {"Accept-Language": locale}
    path = "/api/v1/employer/company"
    if role != "guest":
        register = register_candidate if role == "candidate" else register_employer
        client.headers["Accept-Language"] = locale
        token = await register(client, "Имя 原文")
        del client.headers["Accept-Language"]
        headers.update(bearer(token))
        own_path = "/api/v1/candidate/profile" if role == "candidate" else path
        source = await client.get(own_path, headers=headers)
        assert source.status_code == 200
        assert "Имя 原文" in source.text
        # The profile is deliberately opposite to the request header, including auto.
        for preference in ["ru" if locale == "en" else "en", None]:
            response = await client.patch(
                "/api/v1/account/preferences",
                headers=headers,
                json={"locale": preference},
            )
            assert response.status_code == 200, response.text
            assert response.json()["locale"] == preference
            path = "/api/v1/candidate/profile" if role == "employer" else path
            denied = await client.get(path, headers=headers)
            assert denied.status_code == 403
            assert denied.json()["error"] == {
                "code": "forbidden",
                "message": "Access denied" if locale == "en" else "access denied",
            }
            stored = await client.get("/api/v1/account/preferences", headers=headers)
            assert stored.json()["locale"] == preference
            invalid = await client.patch(
                "/api/v1/account/preferences",
                headers=headers,
                json={"timezone": "invalid"},
            )
            assert invalid.status_code == 422
            messages = [entry["msg"] for entry in invalid.json()["error"]["details"]]
            assert (
                "An IANA time zone is required" if locale == "en" else "ожидается часовой пояс IANA"
            ) in messages
            for fallback_headers in [
                {**headers, "Accept-Language": "unknown"},
                bearer(token),
            ]:
                fallback = await client.get(path, headers=fallback_headers)
                assert fallback.status_code == 403
                assert fallback.json()["error"]["message"] == "access denied"
        assert (await client.get(own_path, headers=headers)).json() == source.json()
    else:
        denied = await client.get(path, headers=headers)
        assert denied.status_code == 401
        assert denied.json()["error"] == {
            "code": "unauthorized",
            "message": "Sign in to continue" if locale == "en" else "authentication required",
        }
    missing = await client.get("/api/v1/no-such-resource", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["error"] == {"code": "http_error", "message": "Not Found"}


@pytest.mark.parametrize("language", [None, "", "fr", "auto", "en-US", "en,ru;q=0.9"])
async def test_unsupported_or_absent_header_preserves_ru(client, language):
    headers = {} if language is None else {"Accept-Language": language}
    response = await client.post("/api/v1/auth/login", headers=headers, json={})
    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "validation_error",
        "message": "Некорректные данные",
        "details": [
            {"loc": ["body", "email"], "msg": "Обязательное поле"},
            {"loc": ["body", "password"], "msg": "Обязательное поле"},
        ],
    }


async def test_header_normalization_and_method_headers(client):
    response = await client.post(
        "/api/v1/auth/login",
        headers={"Accept-Language": " EN "},
        json={},
    )
    assert response.json()["error"]["message"] == "Invalid data"
    response = await client.get("/api/v1/auth/login", headers={"Accept-Language": "en"})
    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert response.json()["error"]["message"] == "Method Not Allowed"


@pytest.mark.parametrize("locale", ["ru", "en"])
@pytest.mark.parametrize("integrity", [False, True])
async def test_safe_error_at_real_route(app, locale, integrity):
    private = "private-sql-password-and-user-data"

    async def broken_session():
        if integrity:
            raise IntegrityError(private, {"private": private}, ValueError(private))
        raise RuntimeError(private)
        yield  # pragma: no cover - dependency must be an async generator

    app.dependency_overrides[get_session] = broken_session
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/v1/auth/login",
            headers={"Accept-Language": locale},
            json={"email": "synthetic@example.org", "password": PASSWORD},
        )
    assert response.status_code == (409 if integrity else 500)
    assert private not in response.text
    expected = (
        ("Data conflict" if integrity else "Internal error")
        if locale == "en"
        else ("Конфликт данных" if integrity else "Внутренняя ошибка")
    )
    assert response.json() == {
        "error": {
            "code": "conflict" if integrity else "internal_error",
            "message": expected,
        }
    }


@pytest.mark.parametrize("locale", ["ru", "en"])
async def test_ambiguous_reason_and_exception_headers_are_preserved(locale):
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/conflict")
    def conflict():
        raise ConflictError("custom user text 原文")

    @app.get("/headers")
    def headers():
        raise HTTPException(401, "custom reason", headers={"WWW-Authenticate": "Bearer"})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/conflict", headers={"Accept-Language": locale})
        assert response.json()["error"] == {"code": "conflict", "message": "custom user text 原文"}
        response = await client.get("/headers", headers={"Accept-Language": locale})
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.json()["error"] == {"code": "http_error", "message": "custom reason"}
