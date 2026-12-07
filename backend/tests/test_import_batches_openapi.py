"""Контракт штатного приложения и HTTP-границы на синтетических данных, без provider HTTP."""

import time
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr

from app.api.deps import PrincipalDep
from app.api.v1.external_identity import VerifiedLogin, get_account_operations, get_login_operations
from app.api.v1.import_batches import get_batch_operations
from app.core import totp
from app.core.errors import WrongPasswordError
from app.models.enums import UserRole
from app.schemas.candidate import ProfileUpdateIn
from app.schemas.external_identity import (
    ExternalChallengeOut,
    ExternalFlowDenied,
    ExternalFlowDeniedOut,
    ExternalLinkStartIn,
)
from app.schemas.import_batches import (
    ImportApplyOut,
    ImportBatchOut,
    ImportConflict,
    ImportConflictOut,
    ProfileVersionConflict,
)
from app.services.auth import AuthService, MfaChallenge, TokenPair
from app.services.candidates import CandidateService
from tests.helpers import PASSWORD, bearer, new_admin, register_candidate, register_employer

API = "/api/v1"
BATCH = API + "/candidate/import/batches"
LINK = API + "/account/identities"
LOGIN = API + "/auth/login/external"
GRANT = BATCH + "/grants"
REF = "#/components/schemas/"


def test_registered_operations_and_errors(make_client):
    response = make_client().get("/api/openapi.json")
    assert response.status_code == 200
    doc = response.json()
    paths = doc["paths"]
    operations = (
        (BATCH + "/capabilities", "get", "getImportBatchCapabilities", 200, "ImportCapabilities"),
        (BATCH, "post", "createImportBatch", 201, "ImportBatchOut"),
        (BATCH + "/{batch_id}", "get", "getImportBatch", 200, "ImportBatchOut"),
        (
            BATCH + "/{batch_id}/items/{item_id}/file",
            "put",
            "uploadImportBatchFile",
            200,
            "ImportBatchOut",
        ),
        (
            BATCH + "/{batch_id}/items/{item_id}/retry",
            "post",
            "retryImportBatchItem",
            200,
            "ImportBatchOut",
        ),
        (BATCH + "/{batch_id}/apply", "post", "applyImportBatch", 200, "ImportApplyOut"),
        (LOGIN + "/start", "post", "startExternalLogin", 200, "ExternalChallengeOut"),
        (LOGIN + "/complete", "post", "completeExternalLogin", 200, "ExternalLoginOut"),
        (LINK, "get", "listExternalIdentities", 200, "ExternalIdentityOut"),
        (LINK + "/start", "post", "startExternalLink", 200, "ExternalChallengeOut"),
        (LINK + "/complete", "post", "completeExternalLink", 200, "ExternalLinkCompleteOut"),
        (LINK + "/{identity_id}", "delete", "unlinkExternalIdentity", 204, None),
        (GRANT, "get", "listImportGrants", 200, "ImportGrantOut"),
        (GRANT, "post", "createLocalImportGrant", 201, "ImportGrantOut"),
        (GRANT + "/start", "post", "startImportGrant", 200, "ExternalChallengeOut"),
        (GRANT + "/complete", "post", "completeImportGrant", 200, "ImportGrantCompleteOut"),
        (GRANT + "/{grant_id}", "delete", "revokeImportGrant", 204, None),
    )
    for path, method, name, status, model in operations:
        operation = paths[path][method]
        assert operation["operationId"] == name
        assert operation.get("security", []) == (
            [] if path.startswith(LOGIN) else [{"HTTPBearer": []}]
        )
        responses = operation["responses"]
        assert responses["503"]["content"]["application/json"]["schema"]["$ref"] == REF + "ErrorOut"
        assert {"401", "403", "422"} <= responses.keys()
        if model:
            schema = responses[str(status)]["content"]["application/json"]["schema"]
            assert schema.get("items", schema)["$ref"] == REF + model
        if name in {
            "createImportBatch",
            "uploadImportBatchFile",
            "retryImportBatchItem",
            "applyImportBatch",
        }:
            conflict = responses["409"]["content"]["application/json"]["schema"]
            assert conflict["$ref"] == REF + "ImportConflictOut"
            if method == "post":
                assert any(
                    p["name"] == "Idempotency-Key" and p["required"]
                    for p in operation["parameters"]
                )
    upload = paths[BATCH + "/{batch_id}/items/{item_id}/file"]["put"]["requestBody"]
    name = upload["content"]["multipart/form-data"]["schema"]["$ref"].split("/")[-1]
    schemas = doc["components"]["schemas"]
    assert set(schemas[name]["required"]) == {"file", "expected_attempt_id"}
    batch = schemas["ImportBatchOut"]
    assert "base_profile_version" not in batch["required"]
    base = batch["properties"]["base_profile_version"]["anyOf"]
    assert {variant["type"] for variant in base} == {"string", "null"}
    receipt = schemas["ImportApplyOut"]
    receipt_fields = {"batch_id", "profile_version", "changed_fields"}
    assert set(receipt["required"]) == set(receipt["properties"]) == receipt_fields
    assert set(schemas["ImportApplyIn"]["required"]) == {
        "expected_profile_version",
        "expected_batch_version",
        "selections",
    }
    assert schemas["ImportApplyIn"]["properties"]["expected_profile_version"]["type"] == "string"
    assert schemas["ExternalProofIn"]["additionalProperties"] is False
    for path, model in (
        (LINK + "/start", "ExternalLinkStartIn"),
        (LOGIN + "/start", "ExternalLoginIn"),
        (GRANT + "/start", "ExternalStartIn"),
        (GRANT, "LocalImportGrantIn"),
        *((path + "/complete", "ExternalProofIn") for path in (LOGIN, LINK, GRANT)),
    ):
        body = paths[path]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert body["$ref"] == REF + model
        assert schemas[model]["additionalProperties"] is False
        assert ("current_password" in schemas[model]["properties"]) == (path == LINK + "/start")
    link_start = schemas["ExternalLinkStartIn"]
    assert set(link_start["required"]) == {"provider", "current_password"}
    password = link_start["properties"]["current_password"]
    assert password["writeOnly"] and password["format"] == "password"
    assert (password["minLength"], password["maxLength"]) == (1, 128)
    assert "requestBody" not in paths[LINK + "/{identity_id}"]["delete"]
    for suffix, method, original, model in (
        ("candidate/import/capabilities", "get", "capabilities", "ImportCapabilitiesOut"),
        ("candidate/import/resume", "post", "from_resume", "ProfileDraftOut"),
        ("candidate/import/fsp", "get", "from_fsp", "ProfileDraftOut"),
        ("auth/me", "get", "me", "MeOut"),
        ("auth/refresh", "post", "refresh", "TokenOut"),
        ("auth/2fa/verify", "post", "mfa_verify", "TokenOut"),
    ):
        op = paths[f"{API}/{suffix}"][method]
        assert op["operationId"] == f"{original}_api_v1_{suffix.replace('/', '_')}_{method}"
        assert (
            op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == REF + model
        )
        if suffix.startswith("candidate/") or suffix == "auth/me":
            assert op["security"] == [{"HTTPBearer": []}]
    assert set(schemas["ImportCapabilitiesOut"]["properties"]) == {
        "ai_available",
        "ai_provider",
        "max_file_mb",
    }
    login = paths[API + "/auth/login"]["post"]["responses"]["200"]["content"]["application/json"]
    assert {s["$ref"] for s in login["schema"]["anyOf"]} == {
        REF + "TokenOut",
        REF + "MfaChallengeOut",
    }


def _unavailable_for_principal(_principal: PrincipalDep) -> None:
    return None


async def test_scoped_contract_and_unavailable_services(client, app, monkeypatch):
    assert (await client.get(BATCH + "/capabilities")).status_code == 401
    employer = bearer(await register_employer(client))
    assert (await client.get(BATCH + "/capabilities", headers=employer)).status_code == 403
    headers = bearer(await register_candidate(client))
    with monkeypatch.context() as unavailable:
        overrides = app.dependency_overrides
        unavailable.setitem(overrides, get_batch_operations, _unavailable_for_principal)
        unavailable.setitem(overrides, get_account_operations, _unavailable_for_principal)
        unavailable.setitem(overrides, get_login_operations, lambda: None)
        caps = await client.get(BATCH + "/capabilities", headers=headers)
        for path in [GRANT, LINK, f"{BATCH}/{uuid4()}"]:
            res = await client.get(path, headers=headers)
            assert res.status_code == 503
            assert res.json()["error"]["code"] == "service_unavailable"
        res = await client.post(LOGIN + "/start", json={"provider": "test"})
        assert res.status_code == 503
        assert "set-cookie" not in res.headers
    assert caps.status_code == 200
    sources = {v["kind"]: v for v in caps.json()["sources"]}
    assert set(sources) == {
        "file",
        "fsp",
        "hh",
        "linkedin",
        "indeed",
        "boss_zhipin",
        "zhaopin",
        "51job",
    }
    assert not any(v["available"] for v in sources.values())
    assert sources["file"]["max_bytes"] == 5242880
    assert sources["file"]["formats"] == ["pdf", "docx"]
    assert sources["linkedin"]["reason"] == "provider_access_unconfirmed"
    assert (await client.post(GRANT, headers=headers, json={"provider": "hh"})).status_code == 422


async def test_selection_boundaries_and_version_conflict(client, app, monkeypatch):
    headers = {**bearer(await register_candidate(client)), "Idempotency-Key": "local-example"}
    item = {"kind": "file", "item_id": str(uuid4())}
    for items in (
        [],
        [item, item],
        [{"kind": "fsp", "item_id": str(uuid4())}, {"kind": "fsp", "item_id": str(uuid4())}],
    ):
        assert (await client.post(BATCH, json={"items": items}, headers=headers)).status_code == 422
    with monkeypatch.context() as unavailable:
        unavailable.setitem(
            app.dependency_overrides, get_batch_operations, _unavailable_for_principal
        )
        assert (
            await client.post(
                BATCH, json={"items": [item, {**item, "item_id": str(uuid4())}]}, headers=headers
            )
        ).status_code == 503
    batch_id, option_id = uuid4(), uuid4()
    url = f"{BATCH}/{batch_id}/apply"
    payload = {
        "expected_profile_version": "9007199254740993",
        "expected_batch_version": "4",
        "selections": [{"field": "contacts.email", "option_id": str(option_id)}],
    }
    for patch in (
        {"selections": []},
        {"expected_profile_version": 1},
        {"selections": payload["selections"] * 2},
        {"user_id": str(uuid4())},
        {"selections": [{"field": "title", "value": "client input"}]},
    ):
        assert (await client.post(url, json=payload | patch, headers=headers)).status_code == 422
    port = AsyncMock()
    app.dependency_overrides[get_batch_operations] = lambda: port
    port.apply.return_value = ImportConflictOut(
        error=ProfileVersionConflict(
            code="profile_version_conflict",
            message="Перечитайте пакет",
            current_profile_version="9007199254740994",
        )
    )
    res = await client.post(url, json=payload, headers=headers)
    assert res.status_code == 409
    assert res.json()["error"]["current_profile_version"] == "9007199254740994"


async def test_upload_attempt_and_limit(client, app):
    headers = bearer(await register_candidate(client))
    batch, item, attempt = uuid4(), uuid4(), uuid4()
    port = AsyncMock()
    app.dependency_overrides[get_batch_operations] = lambda: port
    port.upload.return_value = ImportConflictOut(
        error=ImportConflict(code="import_source_state_conflict", message="Попытка сменилась")
    )
    url = f"{BATCH}/{batch}/items/{item}/file"
    files = {"file": ("resume.pdf", b"%PDF-test", "application/pdf")}
    assert (await client.put(url, files=files, headers=headers)).status_code == 422
    data = {"expected_attempt_id": str(attempt)}
    res = await client.put(url, files=files, data=data, headers=headers)
    assert res.status_code == 409 and res.json()["error"]["code"] == "import_source_state_conflict"
    port.upload.assert_awaited_once_with(batch, item, attempt, b"%PDF-test", "application/pdf")
    oversized = {"file": ("resume.pdf", bytes(5242881), "application/pdf")}
    res = await client.put(url, files=oversized, data=data, headers=headers)
    assert res.status_code == 422 and port.upload.await_count == 1


@pytest.mark.parametrize("next_path", ["//other.test/app", "/app/../admin", "/app/%2fadmin"])
async def test_reject_untrusted_next(client, next_path):
    res = await client.post(LOGIN + "/start", json={"provider": "test", "next": next_path})
    assert res.status_code == 422 and "set-cookie" not in res.headers


async def test_external_login_browser_binding_and_admin_mfa(client, app, db):
    admin = await new_admin(db, app)
    port = AsyncMock()
    app.dependency_overrides[get_login_operations] = lambda: port
    ids = [uuid4(), uuid4()]
    port.begin.side_effect = [
        ExternalChallengeOut(
            operation_id=i, authorization_url="https://oidc.example.test/authorize"
        )
        for i in ids
    ]
    dest = "/app/imports/" + str(uuid4())
    for operation_id in ids:
        res = await client.post(LOGIN + "/start", json={"provider": "example", "next": dest})
        assert UUID(res.json()["operation_id"]) == operation_id
        assert "HttpOnly" in res.headers["set-cookie"]
        assert "SameSite=strict" in res.headers["set-cookie"]
    bindings = [call.args[2] for call in port.begin.await_args_list]
    assert bindings[0] != bindings[1]
    async with db.sessionmaker() as session:
        result = await AuthService(session, app.state.tokens, app.state.cipher).login(
            admin.email, PASSWORD
        )
    assert isinstance(result, MfaChallenge)
    port.login.return_value = VerifiedLogin(UserRole.ADMIN, dest, result)
    body = {"operation_id": str(ids[0]), "state": "synthetic-state", "code": "synthetic-code"}
    res = await client.post(LOGIN + "/complete", json={**body, "issuer": "spoofed"})
    assert res.status_code == 422 and "synthetic-code" not in res.text
    port.login.assert_not_awaited()
    for operation_id, binding in zip(ids, bindings, strict=True):
        body["operation_id"] = str(operation_id)
        res = await client.post(LOGIN + "/complete", json=body)
        assert res.status_code == 200
        assert res.json()["next"] == "/admin" and res.json()["result"]["mfa_required"]
        assert res.json()["result"]["mfa_token"] == result.mfa_token
        assert "access_token" not in res.text
        assert all(
            cookie.startswith("external_flow_") for cookie in res.headers.get_list("set-cookie")
        )
        assert port.login.await_args.args[1] == binding
        assert (await client.post(LOGIN + "/complete", json=body)).status_code == 400
    assert port.login.await_count == len(ids)
    challenge = res.json()["result"]["mfa_token"]
    setup = await client.post(
        API + "/auth/2fa/setup",
        json={
            "mfa_token": challenge,
            "enrollment_code": admin.enrollment_code,
        },
    )
    assert setup.status_code == 200
    code = totp.code_at(setup.json()["secret"], int(time.time()) // totp.STEP_SECONDS)
    proof = {"mfa_token": challenge, "code": code}
    verified = await client.post(API + "/auth/2fa/verify", json=proof)
    assert verified.status_code == 200
    assert "refresh_token=" in verified.headers["set-cookie"]
    me = await client.get(API + "/auth/me", headers=bearer(verified.json()["access_token"]))
    assert me.json()["role"] == "admin"
    assert (await client.post(API + "/auth/2fa/verify", json=proof)).status_code == 401


async def test_candidate_external_session_refresh_and_original_destination(client, app, db):
    user = await client.get(API + "/auth/me", headers=bearer(await register_candidate(client)))
    client.cookies.clear()
    dest = f"/app/imports/{uuid4()}"
    port = AsyncMock()
    op = uuid4()
    port.begin.return_value = ExternalChallengeOut(
        operation_id=op, authorization_url="https://oidc.example.test/authorize"
    )
    async with db.sessionmaker() as session:
        result = await AuthService(session, app.state.tokens, app.state.cipher).login(
            user.json()["email"], PASSWORD
        )
    assert isinstance(result, TokenPair)
    port.login.return_value = VerifiedLogin(UserRole.CANDIDATE, dest, result)
    app.dependency_overrides[get_login_operations] = lambda: port
    start = await client.post(LOGIN + "/start", json={"provider": "test", "next": dest})
    assert start.status_code == 200
    complete = await client.post(
        LOGIN + "/complete",
        json={"operation_id": str(op), "state": "synthetic", "code": "synthetic"},
    )
    assert complete.status_code == 200 and complete.json()["next"] == dest
    port.login.assert_awaited_once()
    assert complete.json()["result"]["access_token"] == result.access_token
    assert client.cookies["refresh_token"] == result.refresh_token
    assert result.refresh_token not in complete.text
    cookies = complete.headers.get_list("set-cookie")
    assert any(
        v.startswith("refresh_token=") and "HttpOnly" in v and "Path=/api/v1/auth" in v
        for v in cookies
    )
    refresh = await client.post(
        API + "/auth/refresh", headers={"X-CSRF-Token": client.cookies["csrf_token"]}
    )
    assert refresh.status_code == 200
    me = await client.get(API + "/auth/me", headers=bearer(refresh.json()["access_token"]))
    assert me.json() == user.json()


async def test_partial_batch_retry_read_and_apply_replay(client, app):
    headers = {**bearer(await register_candidate(client)), "Idempotency-Key": "two-files"}
    batch, pdf, docx, fsp, option = (uuid4() for _ in range(5))
    items = [
        {
            "item_id": pdf,
            "kind": "file",
            "attempt_id": uuid4(),
            "label": "PDF",
            "done": 1,
            "state": "succeeded",
            "phase": "finished",
            "error": None,
            "next_action": "none",
        },
        {
            "item_id": docx,
            "kind": "file",
            "attempt_id": uuid4(),
            "label": "DOCX",
            "done": 0,
            "state": "failed",
            "phase": "finished",
            "error": {"code": "invalid_file", "retryable": True},
            "next_action": "retry",
        },
        {
            "item_id": fsp,
            "kind": "fsp",
            "attempt_id": uuid4(),
            "label": "ФСП",
            "done": 0,
            "state": "failed",
            "phase": "finished",
            "error": {"code": "upstream_unavailable", "retryable": True},
            "next_action": "retry",
        },
    ]
    snapshot = ImportBatchOut.model_validate(
        {
            "batch_id": batch,
            "profile_version": "9007199254740994",
            "batch_version": "3",
            "items": items,
            "fields": [
                {
                    "field": "title",
                    "locked": False,
                    "current_value": "Analyst",
                    "current_source": "manual",
                    "current_updated_at": "2026-01-02T12:00:00Z",
                    "variants": [
                        {
                            "option_id": option,
                            "item_id": pdf,
                            "value": "Developer",
                            "source_updated_at": None,
                            "imported_at": "2026-01-01T12:00:00Z",
                        }
                    ],
                }
            ],
        }
    )
    port = AsyncMock()
    port.create.return_value = port.read.return_value = port.retry.return_value = snapshot
    app.dependency_overrides[get_batch_operations] = lambda: port
    created = await client.post(
        BATCH,
        json={"items": [{"item_id": str(i["item_id"]), "kind": i["kind"]} for i in items]},
        headers=headers,
    )
    assert created.status_code == 201
    res = await client.post(
        f"{BATCH}/{batch}/items/{fsp}/retry",
        headers=headers,
        json={"expected_attempt_id": str(items[2]["attempt_id"])},
    )
    assert res.status_code == 200
    args = port.retry.await_args.args
    assert args[:2] == (batch, fsp) and args[2].expected_attempt_id == items[2]["attempt_id"]
    read = await client.get(f"{BATCH}/{batch}", headers=headers)
    assert read.status_code == 200 and created.json() == read.json() == snapshot.model_dump(
        mode="json"
    )
    shown = read.json()
    assert shown["base_profile_version"] is None
    field = shown["fields"][0]
    payload = {
        "expected_profile_version": shown["profile_version"],
        "expected_batch_version": shown["batch_version"],
        "selections": [{"field": field["field"], "option_id": field["variants"][0]["option_id"]}],
    }
    apply_url = f"{BATCH}/{batch}/apply"
    apply_headers = {**headers, "Idempotency-Key": "apply-title"}
    port.apply.return_value = ImportApplyOut(
        batch_id=batch, profile_version="9007199254740995", changed_fields=["title"]
    )
    first, replay = [
        await client.post(apply_url, json=payload, headers=apply_headers) for _ in range(2)
    ]
    assert first.status_code == replay.status_code == 200
    expected_receipt = {
        "batch_id": str(batch),
        "profile_version": "9007199254740995",
        "changed_fields": ["title"],
    }
    assert first.json() == replay.json() == expected_receipt
    assert port.apply.await_count == 2
    for call in port.apply.await_args_list:
        batch_id, data, key = call.args
        assert (batch_id, data.model_dump(mode="json"), key) == (batch, payload, "apply-title")
    port.apply.return_value = ImportConflictOut(
        error=ImportConflict(code="idempotency_conflict", message="Тело запроса изменилось")
    )
    res = await client.post(
        apply_url,
        json=payload | {"expected_profile_version": first.json()["profile_version"]},
        headers=apply_headers,
    )
    assert res.status_code == 409 and res.json()["error"]["code"] == "idempotency_conflict"


async def test_apply_receipt_for_grade_and_specialization(client, app):
    headers = {**bearer(await register_candidate(client)), "Idempotency-Key": "apply-category"}
    batch_id = uuid4()
    options = {uuid4(): ("grade", "middle"), uuid4(): ("specialization", "backend")}

    def batch_operations(session, principal, cipher):
        profiles = CandidateService(session, principal, cipher)

        async def apply(batch, data, key):
            changes = {}
            for selection in data.selections:
                field, value = options[selection.option_id]
                assert field == selection.field
                changes[field] = value
            await profiles.update_profile(ProfileUpdateIn.model_validate(changes))
            return {"batch_id": batch, "profile_version": "1", "changed_fields": list(changes)}

        return Mock(apply=apply)

    app.state.import_batch_operations = batch_operations
    payload = {
        "expected_profile_version": "0",
        "expected_batch_version": "1",
        "selections": [
            {"field": field, "option_id": str(option)} for option, (field, _) in options.items()
        ],
    }
    response = await client.post(f"{BATCH}/{batch_id}/apply", headers=headers, json=payload)
    assert response.status_code == 200
    assert set(response.json()["changed_fields"]) == {"grade", "specialization"}
    profile = await client.get(API + "/candidate/profile", headers=headers)
    assert profile.status_code == 200
    assert (profile.json()["grade"], profile.json()["specialization"]) == ("middle", "backend")


async def test_current_password_is_private_to_authenticated_link_start(client, app, caplog):
    port = AsyncMock()
    factory = Mock(return_value=port)
    app.state.external_identity_operations = factory
    secret = uuid4().hex
    credentials = {"provider": "example", "current_password": secret}
    res = await client.post(LINK + "/start", json=credentials)
    assert res.status_code == 401 and secret not in res.text
    factory.assert_not_called()

    headers = bearer(await register_candidate(client))
    user = (await client.get(API + "/auth/me", headers=headers)).json()
    proof = {"operation_id": str(uuid4()), "state": "synthetic", "code": "synthetic"}
    for path, body in (
        (LINK + "/start", {"provider": "example"}),
        (LINK + "/start", credentials | {"current_password": ""}),
        (LINK + "/start", credentials | {"current_password": secret * 4 + "x"}),
        (LOGIN + "/start", credentials),
        (GRANT + "/start", credentials),
        (GRANT, credentials | {"provider": "file"}),
        *(
            (path + "/complete", proof | {"current_password": secret})
            for path in (LOGIN, LINK, GRANT)
        ),
    ):
        res = await client.post(path, headers=headers, json=body)
        assert res.status_code == 422 and secret not in res.text
        assert res.json()["error"]["details"][0]["loc"] == ["body", "current_password"]
    assert port.mock_calls == []
    port.begin.side_effect = WrongPasswordError()
    res = await client.post(LINK + "/start", headers=headers, json=credentials)
    assert res.status_code == 403
    assert res.json() == {"error": {"code": "wrong_password", "message": "неверный пароль"}}
    assert "set-cookie" not in res.headers
    port.begin.assert_awaited_once()
    purpose, data, binding = port.begin.await_args.args
    assert purpose == "link" and binding and binding != secret
    assert factory.call_args.args[1].user_id == UUID(user["id"])
    assert isinstance(data, ExternalLinkStartIn) and isinstance(data.current_password, SecretStr)
    assert data.current_password.get_secret_value() == secret
    assert "current_password" not in data.model_dump() and secret not in repr(data)

    port.begin.side_effect = None
    port.begin.return_value = ExternalChallengeOut(
        operation_id=uuid4(), authorization_url="https://oidc.example.test/authorize"
    )
    res = await client.post(LINK + "/start", headers=headers, json=credentials)
    assert res.status_code == 200 and res.json() == port.begin.return_value.model_dump(mode="json")
    assert secret not in res.text and secret not in str(res.headers) and secret not in caplog.text


async def test_link_start_rate_limited_per_account_before_begin(client, app):
    headers = bearer(await register_candidate(client))
    other_headers = bearer(await register_candidate(client))
    app.state.rate_limits["login_email"] = (1, 3600)
    port = AsyncMock()
    port.begin.side_effect = WrongPasswordError()
    app.state.external_identity_operations = Mock(return_value=port)
    credentials = {"provider": "example", "current_password": uuid4().hex}

    res = await client.post(LINK + "/start", headers=headers, json=credentials)
    assert res.status_code == 403 and res.json()["error"]["code"] == "wrong_password"
    port.begin.assert_awaited_once()

    retry = {"provider": "another", "current_password": uuid4().hex}
    res = await client.post(LINK + "/start", headers=headers, json=retry)
    assert res.status_code == 429 and res.json()["error"]["code"] == "rate_limited"
    assert retry["current_password"] not in res.text and "set-cookie" not in res.headers
    port.begin.assert_awaited_once()

    res = await client.post(
        API + "/candidate/account/delete", headers=headers, json={"password": uuid4().hex}
    )
    assert res.status_code == 429 and res.json()["error"]["code"] == "rate_limited"

    res = await client.post(LINK + "/start", headers=other_headers, json=retry)
    assert res.status_code == 403 and res.json()["error"]["code"] == "wrong_password"
    assert port.begin.await_count == 2


async def test_link_requires_session_before_denied_exchange(client, app):
    headers = bearer(await register_candidate(client))
    operation_id = uuid4()
    port = AsyncMock()
    app.state.external_identity_operations = lambda session, principal, cipher: port
    port.begin.return_value = ExternalChallengeOut(
        operation_id=operation_id, authorization_url="https://oidc.example.test/authorize"
    )
    next_path = f"/app/imports/{uuid4()}"
    start = await client.post(
        LINK + "/start",
        headers=headers,
        json={"provider": "example", "next": next_path, "current_password": PASSWORD},
    )
    assert start.status_code == 200
    body = {"operation_id": str(operation_id), "state": "synthetic", "error": "access_denied"}
    assert (await client.post(LINK + "/complete", json=body)).status_code == 401
    port.link.assert_not_awaited()
    port.link.return_value = ExternalFlowDeniedOut(
        error=ExternalFlowDenied(code="external_authorization_denied", next=next_path)
    )
    res = await client.post(LINK + "/complete", headers=headers, json=body)
    assert res.status_code == 403 and res.json()["error"]["next"] == next_path
    assert "synthetic" not in res.text
    res = await client.post(LINK + "/complete", headers=headers, json=body)
    assert res.status_code == 400 and "next" not in res.json()["error"]
    port.link.assert_awaited_once()
