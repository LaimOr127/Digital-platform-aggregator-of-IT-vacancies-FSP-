"""HTTP contract. The spy returns service decisions and never implements authorization."""

import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import create_autospec
from uuid import UUID, uuid4

import pytest

from app.api.v1 import client_api as api
from app.main import create_app
from app.models.enums import UserRole
from tests.helpers import bearer, company_id, register_candidate, register_employer

KEYS = "/api/v1/account/client-api/keys"
READ = "/api/v1/client-api"
S = api.ClientApiScope
OPERATIONS = {
    "/candidate/profile": S.CANDIDATE_PROFILE,
    "/candidate/applications": S.CANDIDATE_APPLICATIONS,
    "/company/vacancies": S.COMPANY_VACANCIES,
    "/company/applications": S.COMPANY_APPLICATIONS,
}
NOW = datetime(2026, 1, 1, tzinfo=UTC)
RESET = NOW + timedelta(days=1)


@pytest.fixture
def service(app):
    spy = create_autospec(api.ClientApiPort, instance=True, spec_set=True)
    app.dependency_overrides[api.get_client_api] = lambda: spy
    return spy


def test_openapi():
    spec = create_app().openapi()
    paths, components = spec["paths"], spec["components"]
    assert components["securitySchemes"]["ClientApiKey"] == {
        "type": "apiKey",
        "in": "header",
        "name": "X-API-Key",
    }
    for op in (*paths[KEYS].values(), *paths[KEYS + "/{key_id}"].values()):
        assert op["security"] == [{"HTTPBearer": []}]
        assert {"401", "403", "503"} <= op["responses"].keys()
    assert "Cache-Control" in paths[KEYS]["post"]["responses"]["201"]["headers"]
    assert "content" not in paths[KEYS + "/{key_id}"]["delete"]["responses"]["204"]
    schemas = components["schemas"]
    assert set(schemas["ClientKeyOut"]["properties"]) == {
        "id",
        "scopes",
        "created_at",
        "expires_at",
        "revoked_at",
    }
    assert set(schemas["IssueClientKeyIn"]["properties"]) == {"scopes"}
    assert schemas["IssueClientKeyIn"]["additionalProperties"] is False
    assert set(schemas["IssuedClientKeyOut"]["properties"]) == {"key", "secret"}
    assert set(schemas["ClientProfileOut"]["properties"]) == {"id", "version", "search_status"}
    for path in OPERATIONS:
        op = paths[READ + path]["get"]
        assert op["security"] == [{"ClientApiKey": []}]
        assert {p["name"] for p in op["parameters"]} == {"resource_id", "limit", "offset"}
        responses = op["responses"]
        assert {"200", "401", "403", "404", "422", "429", "503"} <= responses.keys()
        assert responses["429"]["content"]["application/json"]["schema"]["$ref"].endswith(
            "/ClientQuotaErrorOut"
        )
    assert paths["/api/v1/candidate/profile"]["get"]["security"] == [{"HTTPBearer": []}]


async def test_separate_credentials_and_default_closed_service(client):
    jwt = await register_candidate(client)
    headers = bearer(jwt)
    assert (await client.get("/api/v1/candidate/profile", headers=headers)).status_code == 200
    key = {"X-API-Key": secrets.token_urlsafe()}
    for method, path, kwargs in (
        ("GET", KEYS, {}),
        ("POST", KEYS, {"json": {"scopes": ["candidate.profile"]}}),
        ("DELETE", f"{KEYS}/{uuid4()}", {}),
    ):
        assert (await client.request(method, path, headers=key, **kwargs)).status_code == 401
        assert (await client.request(method, path, headers=headers, **kwargs)).status_code == 503
    for path in OPERATIONS:
        assert (await client.get(READ + path, headers=headers)).status_code == 401
        assert (await client.get(READ + path, headers=key)).status_code == 503


@pytest.mark.parametrize("organization", [False, True])
async def test_key_lifecycle_through_session(organization, client, app, service):
    if organization:
        jwt = await register_employer(client)
        owner = await company_id(client, jwt)
        scope, role = S.COMPANY_VACANCIES, UserRole.EMPLOYER
    else:
        jwt = await register_candidate(client)
        owner = app.state.tokens.decode_access(jwt).user_id
        scope, role = S.CANDIDATE_PROFILE, UserRole.CANDIDATE
    headers = bearer(jwt)
    secret = secrets.token_urlsafe()
    info = api.ApiKeyInfo(uuid4(), (scope,), NOW, RESET, None)
    service.issue.return_value = api.IssuedApiKey(info, secret)
    service.list_keys.return_value = (info,)
    body = {"scopes": [api.ClientScope[scope.name].value]}
    issued = await client.post(KEYS, headers=headers, json=body)
    assert issued.status_code == 201 and issued.headers["Cache-Control"] == "no-store"
    assert issued.json()["secret"] == secret
    principal = service.issue.await_args.args[0]
    assert principal.role == role
    assert str(service.issue.await_args.kwargs["owner_id"]) == str(owner)
    assert service.issue.await_args.kwargs["scopes"] == (scope,)

    # Lost acknowledgement: refresh lists safe metadata; no second issuance.
    listed = await client.get(KEYS, headers=headers)
    assert listed.json() == [issued.json()["key"]] and secret not in listed.text
    service.issue.assert_awaited_once()

    service.issue.side_effect = api.ClientApiForbidden(secret)
    refused = await client.post(KEYS, headers=headers, json=body)
    assert refused.status_code == 403 and secret not in refused.text
    assert (await client.get(KEYS, headers=headers)).json() == listed.json()
    for _ in range(2):
        revoked = await client.delete(f"{KEYS}/{info.id}", headers=headers)
        assert revoked.status_code == 204 and not revoked.content
    service.revoke.assert_awaited_with(
        principal, owner_id=service.issue.await_args.kwargs["owner_id"], key_id=info.id
    )
    service.list_keys.return_value = (replace(info, revoked_at=NOW),)
    revoked_meta = await client.get(KEYS, headers=headers)
    assert revoked_meta.json()[0]["revoked_at"] and secret not in revoked_meta.text
    service.revoke.side_effect = api.ClientApiNotFound(secret)
    other = await client.delete(f"{KEYS}/{uuid4()}", headers=headers)
    assert other.status_code == 404 and secret not in other.text
    bad = await client.post(KEYS, headers=headers, json={**body, secret: secret})
    assert bad.status_code == 422 and secret not in bad.text


@pytest.mark.parametrize("path,scope", OPERATIONS.items())
async def test_guard_and_visible_projection(client, service, path, scope):
    secret, untrusted_id = secrets.token_urlsafe(), uuid4()
    row = {"id": uuid4(), "created_at": NOW, "updated_at": NOW, "private_value": secret}
    if scope == S.CANDIDATE_PROFILE:
        row.update(version=1, search_status="open")
        fields = {"id", "version", "search_status"}
    elif scope == S.COMPANY_VACANCIES:
        row.update(title="Backend", status="active")
        fields = {"id", "title", "status", "created_at", "updated_at"}
    else:
        row.update(direction="response", status="sent", vacancy_id=None)
        fields = {"id", "direction", "status", "vacancy_id", "created_at", "updated_at"}

    headers = {"X-API-Key": secret, "X-Request-Id": str(untrusted_id)}
    url = READ + path
    # The provider has already removed foreign/partner/unattributed rows and masked a hidden link.
    service.read.return_value = api.ClientApiRead((row,), 1, 5, RESET)
    visible = await client.get(url, headers=headers, params={"limit": 1})
    assert visible.status_code == 200 and visible.headers["Cache-Control"] == "no-store"
    page = visible.json()
    assert page["total"] == 1 and page["remaining"] == 5 and page["resets_at"]
    assert len(page["items"]) == 1 and set(page["items"][0]) == fields
    assert page["items"][0]["id"] == str(row["id"]) and secret not in visible.text
    if "vacancy_id" in fields:
        assert page["items"][0]["vacancy_id"] is None
    internal_id = service.read.await_args.kwargs["request_id"]
    assert isinstance(internal_id, UUID) and internal_id != untrusted_id
    service.read.assert_awaited_once_with(
        secret, scope=scope, resource_id=None, limit=1, offset=0, request_id=internal_id
    )
    service.read.return_value = api.ClientApiRead((), 1, 4, RESET)
    empty = await client.get(url, headers=headers, params={"offset": 1})
    assert empty.json()["items"] == [] and empty.json()["total"] == 1
    service.read.return_value = api.ClientApiRead((), 0, 3, RESET)
    excluded = await client.get(url, headers=headers)
    assert excluded.json()["items"] == [] and excluded.json()["total"] == 0
    hidden = uuid4()
    service.read.side_effect = api.ClientApiNotFound(secret)
    denied = await client.get(url, headers=headers, params={"resource_id": str(hidden)})
    assert denied.status_code == 404 and secret not in denied.text
    assert denied.headers["Cache-Control"] == "no-store"
    service.read.assert_awaited_with(
        secret,
        scope=scope,
        resource_id=hidden,
        limit=50,
        offset=0,
        request_id=service.read.await_args.kwargs["request_id"],
    )


@pytest.mark.parametrize(
    ("reason", "error", "status"),
    [
        ("expired", api.InvalidApiKey, 401),
        ("revoked", api.InvalidApiKey, 401),
        ("scope", api.ClientApiForbidden, 403),
        ("entitlement", api.ClientApiForbidden, 403),
        ("provider", api.ClientApiUnavailable, 503),
    ],
)
async def test_service_denials_are_opaque(client, service, reason, error, status):
    secret = secrets.token_urlsafe()
    service.read.side_effect = error(f"{reason}: {secret}")
    response = await client.get(READ + "/candidate/profile", headers={"X-API-Key": secret})
    assert response.status_code == status and secret not in response.text
    assert set(response.json()["error"]) == {"code", "message"}


async def test_exhausted_quota_and_invalid_page(client, service):
    secret = secrets.token_urlsafe()
    service.read.side_effect = api.ClientApiQuotaExceeded(RESET)
    path = READ + "/company/applications"
    for invalid in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"resource_id": secret}):
        bad = await client.get(path, headers={"X-API-Key": secret}, params=invalid)
        assert bad.status_code == 422 and secret not in bad.text
    service.read.assert_not_awaited()
    response = await client.get(path, headers={"X-API-Key": secret})
    assert response.status_code == 429 and secret not in response.text
    assert response.json()["error"]["code"] == "client_api_quota_exceeded"
    assert datetime.fromisoformat(response.json()["error"]["resets_at"]) == RESET
    assert isinstance(service.read.await_args.kwargs["request_id"], UUID)


async def test_identical_http_reads_get_distinct_server_request_ids(client, service):
    supplied = uuid4()
    headers = {
        "X-API-Key": secrets.token_urlsafe(),
        "X-Request-ID": str(supplied),
        "Idempotency-Key": str(supplied),
    }
    service.read.return_value = api.ClientApiRead((), 0, 0, RESET)
    for _ in range(2):
        response = await client.get(READ + "/candidate/applications", headers=headers)
        assert response.status_code == 200
    ids = {call.kwargs["request_id"] for call in service.read.await_args_list}
    assert len(ids) == 2 and all(isinstance(value, UUID) for value in ids) and supplied not in ids
