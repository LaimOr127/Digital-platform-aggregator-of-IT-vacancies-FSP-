"""Контакты через HTTP с настоящей авторизацией и сервисом каталога."""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.api.v1 import recruiter_contacts
from app.core.errors import ERROR_RESPONSES
from app.core.ratelimit import RateLimiter
from app.core.ratelimit_pg import PostgresRateLimiter
from app.services.recruiter_contacts import RecruiterContactsService
from tests.helpers import bearer, create_vacancy, register_candidate, register_employer

MANAGE = "/api/v1/employer/recruiter-contacts/recruiter"
QUOTA = "/api/v1/candidate/recruiter-contacts/quota"
DISPLAY = {"show_address": True, "relay_message": False, "notify": False}
ACCEPT = {"accepting": True, "visibility": "vacancy"}


@pytest.fixture(autouse=True)
def mount_contact_routes(app):
    if QUOTA not in app.openapi()["paths"]:
        app.include_router(recruiter_contacts.router, prefix="/api/v1", responses=ERROR_RESPONSES)
        app.openapi_schema = None


async def publish(client, employer):
    vacancy = await create_vacancy(client, employer)
    response = await client.post(
        f"/api/v1/employer/vacancies/{vacancy['id']}/publish", headers=bearer(employer)
    )
    assert response.status_code == 200, response.text
    return f"/api/v1/candidate/vacancies/{vacancy['id']}/recruiter-contacts"


async def configure_contact(client, employer, address):
    headers = bearer(employer)
    saved = await client.put(
        MANAGE + "/channels/email", json={"address": address, **DISPLAY}, headers=headers
    )
    assert saved.status_code == 200, saved.text
    saved = await client.put(MANAGE + "/consent", json=ACCEPT, headers=headers)
    assert saved.status_code == 200, saved.text
    return saved.json()["id"]


def test_contact_openapi(app):
    spec = app.openapi()
    paths = spec["paths"]
    directory = "/api/v1/candidate/vacancies/{vacancy_id}/recruiter-contacts"
    manage = "/api/v1/employer/recruiter-contacts/{kind}"
    reveal = directory + "/{recipient_id}/reveal"
    for method, path, operation in (
        ("get", manage, "getRecruiterContacts"),
        ("put", manage + "/consent", "setRecruiterContactConsent"),
        ("put", manage + "/channels/{channel}", "upsertRecruiterContactChannel"),
        ("delete", manage + "/channels/{channel}", "removeRecruiterContactChannel"),
        ("get", directory, "listVacancyRecruiterContacts"),
        ("post", reveal, "revealRecruiterContact"),
        ("get", QUOTA, "getRecruiterContactQuota"),
    ):
        assert paths[path][method]["operationId"] == operation
        assert paths[path][method]["security"] == [{"HTTPBearer": []}]
    schema = spec["components"]["schemas"]
    assert "address" not in schema["RecipientPreviewOut"]["properties"]
    assert "address" in schema["RevealedContactOut"]["required"]
    assert schema["ContactQuotaErrorBody"]["properties"]["quota"]["$ref"].endswith(
        "/ContactQuotaOut"
    )
    alternatives = paths[reveal]["post"]["responses"]["429"]["content"]["application/json"][
        "schema"
    ]["anyOf"]
    assert {item["$ref"].split("/")[-1] for item in alternatives} == {
        "ContactQuotaErrorOut",
        "ContactRateErrorOut",
    }
    technical = paths[directory]["get"]["responses"]["429"]["content"]["application/json"]["schema"]
    assert technical["$ref"].endswith("/ContactRateErrorOut")
    assert schema["RevealContactIn"]["additionalProperties"] is False
    assert set(schema["RevealContactIn"]["properties"]) == {"channel"}


async def test_open_repeat_and_revoke(client):
    address = "recruiter@example.org"
    employer = await register_employer(client)
    candidate = bearer(await register_candidate(client))
    directory = await publish(client, employer)
    empty = await client.get(directory, headers=candidate)
    assert empty.status_code == 200 and empty.json()["recipients"] == []
    assert empty.json()["quota"]["remaining"] == 10
    recipient = await configure_contact(client, employer, address)
    own = await client.get(MANAGE, headers=bearer(employer))
    assert own.json()["channels"][0]["address"] == address
    preview = await client.get(directory, headers=candidate)
    assert preview.status_code == 200 and address not in preview.text
    assert preview.json()["recipients"][0]["id"] == recipient
    assert preview.json()["recipients"][0]["display_name"]
    assert preview.json()["recipients"][0]["previously_opened"] is False
    reveal = f"{directory}/{recipient}/reveal"
    for first in (True, False):
        result = await client.post(reveal, json={"channel": "email"}, headers=candidate)
        assert result.status_code == 200, result.text
        assert result.headers["cache-control"] == "no-store"
        assert result.json()["address"] == address and result.json()["first_opening"] is first
        assert result.json()["quota"]["remaining"] == 9
    second_vacancy = await publish(client, employer)
    repeat = await client.post(
        f"{second_vacancy}/{recipient}/reveal", json={"channel": "email"}, headers=candidate
    )
    assert repeat.status_code == 200 and repeat.json()["quota"]["remaining"] == 9
    paused = await client.put(
        MANAGE + "/consent", json={**ACCEPT, "accepting": False}, headers=bearer(employer)
    )
    assert paused.status_code == 200, paused.text
    preview = await client.get(directory, headers=candidate)
    assert preview.json()["recipients"][0]["previously_opened"] is True
    repeat = await client.post(reveal, json={"channel": "email"}, headers=candidate)
    assert repeat.status_code == 200 and repeat.json()["first_opening"] is False
    stranger = bearer(await register_candidate(client))
    denied = await client.post(reveal, json={"channel": "email"}, headers=stranger)
    assert denied.status_code == 404 and address not in denied.text
    withdrawn = await client.put(
        MANAGE + "/channels/email",
        headers=bearer(employer),
        json={"address": address, "show_address": False, "relay_message": True, "notify": True},
    )
    assert withdrawn.status_code == 200, withdrawn.text
    denied = await client.post(reveal, json={"channel": "email"}, headers=candidate)
    assert denied.status_code == 404 and address not in denied.text
    assert "address" not in denied.text and "error" in denied.json()
    quota = (await client.get(QUOTA, headers=candidate)).json()
    assert quota["remaining"] == 9 and quota["limit"] == 10
    assert quota["unlimited"] is False and quota["window_timezone"] == "UTC"
    assert quota["reset_at"].endswith("Z")


async def test_cross_recipient_and_role_boundaries(client):
    address = "hidden@example.org"
    left = await register_employer(client)
    right = await register_employer(client)
    candidate = bearer(await register_candidate(client))
    recipient = await configure_contact(client, left, address)
    directory = await publish(client, right)
    reveal = f"{directory}/{recipient}/reveal"
    for headers, status in (({}, 401), (bearer(right), 403), (candidate, 404)):
        denied = await client.post(reveal, headers=headers, json={"channel": "email"})
        assert denied.status_code == status, denied.text
        assert address not in denied.text
    assert (await client.get(MANAGE, headers=candidate)).status_code == 403
    assert (await client.get(QUOTA, headers=bearer(right))).status_code == 403
    unknown = await client.get(
        f"/api/v1/candidate/vacancies/{uuid4()}/recruiter-contacts", headers=candidate
    )
    assert unknown.status_code == 404 and address not in unknown.text
    assert (await client.get(QUOTA, headers=candidate)).json()["remaining"] == 10


async def test_manage_separate_channel_permissions_and_remove(client):
    employer = bearer(await register_employer(client))
    assert (await client.get(MANAGE, headers=employer)).status_code == 404
    channel = MANAGE + "/channels/telegram"
    data = {"address": "@itmatch_qa", "show_address": False, "relay_message": True, "notify": False}
    invalid = await client.put(channel, headers=employer, json={**data, "verified": True})
    assert invalid.status_code == 422
    saved = await client.put(channel, headers=employer, json=data)
    assert saved.status_code == 200 and saved.headers["cache-control"] == "no-store"
    assert saved.json()["channels"] == [{"channel": "telegram", **data}]
    removed = await client.delete(channel, headers=employer)
    assert removed.status_code == 200 and removed.json()["channels"] == []
    assert (await client.get(MANAGE, headers=employer)).json()["channels"] == []


async def test_quota_limit_denial_and_already_opened(client):
    candidate = bearer(await register_candidate(client))
    reveals = []
    for i in range(11):
        employer = await register_employer(client)
        recipient = await configure_contact(client, employer, f"contact-{i}@example.org")
        reveal = f"{await publish(client, employer)}/{recipient}/reveal"
        reveals.append(reveal)
        result = await client.post(reveal, headers=candidate, json={"channel": "email"})
        if i < 10:
            assert result.status_code == 200, result.text
            assert result.json()["quota"]["remaining"] == 9 - i
        else:
            assert result.status_code == 429, result.text
            error = result.json()["error"]
            assert error["code"] == "contact_quota_exceeded"
            assert error["quota"] == (await client.get(QUOTA, headers=candidate)).json()
            assert error["quota"]["remaining"] == 0
            assert "address" not in result.text and "@example.org" not in result.text
    repeat = await client.post(reveals[0], headers=candidate, json={"channel": "email"})
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["first_opening"] is False and repeat.json()["quota"]["remaining"] == 0


async def test_concurrent_first_opening_has_one_charge(client, pg_app_url):
    if not pg_app_url:
        pytest.skip("Параллельные транзакции проверяются на изолированном PostgreSQL")
    employer = await register_employer(client)
    recipient = await configure_contact(client, employer, "concurrent@example.org")
    endpoint = f"{await publish(client, employer)}/{recipient}/reveal"
    candidate = bearer(await register_candidate(client))
    replies = await asyncio.gather(
        *(client.post(endpoint, json={"channel": "email"}, headers=candidate) for _ in range(2))
    )
    assert all(reply.status_code == 200 for reply in replies)
    assert sorted(reply.json()["first_opening"] for reply in replies) == [False, True]
    assert [reply.json()["quota"]["remaining"] for reply in replies] == [9, 9]


async def test_quota_reports_actual_local_day_reset(client, monkeypatch):
    candidate = bearer(await register_candidate(client))
    changed = await client.patch(
        "/api/v1/account/preferences", json={"timezone": "America/New_York"}, headers=candidate
    )
    assert changed.status_code == 200, changed.text

    async def spring_day(_self):
        return datetime(2026, 3, 8, 5, tzinfo=UTC)

    monkeypatch.setattr(RecruiterContactsService, "_now", spring_day)
    quota = (await client.get(QUOTA, headers=candidate)).json()
    assert quota["remaining"] == 10
    assert quota["window_timezone"] == "America/New_York"
    assert quota["reset_at"] == "2026-03-09T04:00:00Z"


async def exhaust_contact_rate(limiter, operation, account_id, limit):
    key = f"recruiter-contacts:{operation}:{account_id}"
    for _ in range(limit):
        assert await limiter.hit(key, limit, 60)


async def test_technical_rate_limits_are_per_account_and_operation(
    client, app, db, pg_app_url, monkeypatch
):
    token = await register_candidate(client)
    candidate = bearer(token)
    other = bearer(await register_candidate(client))
    account_id = app.state.tokens.decode_access(token).user_id
    employer = await register_employer(client)
    directory = await publish(client, employer)
    recipient = await configure_contact(client, employer, "limited@example.org")
    reveal = f"{directory}/{recipient}/reveal"
    limiter = (
        PostgresRateLimiter(db.engine, clock=lambda: 0.0)
        if pg_app_url
        else RateLimiter(clock=lambda: 0.0)
    )
    monkeypatch.setattr(app.state, "rate_limiter", limiter)
    await exhaust_contact_rate(limiter, "reveal", account_id, 30)
    assert (await client.get(directory, headers=candidate)).status_code == 200
    denied = await client.post(reveal, headers=candidate, json={"channel": "email"})
    assert denied.status_code == 429 and denied.json()["error"]["code"] == "rate_limited"
    assert "quota" not in denied.json()["error"] and "limited@example.org" not in denied.text
    assert (await client.get(QUOTA, headers=candidate)).json()["remaining"] == 10
    key = f"recruiter-contacts:list:{account_id}"
    for _ in range(59):
        assert await limiter.hit(key, 60, 60)
    directory_denied = await client.get(directory, headers=candidate)
    assert (
        directory_denied.status_code == 429
        and directory_denied.json()["error"]["code"] == "rate_limited"
    )
    assert (await client.get(directory, headers=other)).status_code == 200
    assert (await client.post(reveal, headers=other, json={"channel": "email"})).status_code == 200
