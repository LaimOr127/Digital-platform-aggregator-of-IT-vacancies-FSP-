"""The ordinary create_app path with explicit test-only config and synthetic providers."""

import base64
import hashlib
import json
import secrets
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.config import Settings
from app.db.session import get_database
from app.integrations.oidc import OidcProvider
from app.international import InternationalConfig
from app.main import create_app
from tests.helpers import PASSWORD, bearer, create_admin, link_fsp, register_candidate
from tests.resume_files import docx, pdf


def isolated_settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url_override="sqlite+aiosqlite:///:memory:",
        jwt_secret=secrets.token_hex(32),
        field_encryption_key=secrets.token_hex(32),
        passport_signing_key=secrets.token_hex(32),
        fsp_api_key=secrets.token_hex(16),
        fsp_base_url="https://fsp.synthetic.test",
        rate_limit_backend="memory",
    )


async def test_explicit_bootstrap_preserves_existing_create_app_call():
    first = create_app(isolated_settings())
    second = create_app(isolated_settings(), international=InternationalConfig())
    try:
        assert first.state.international.providers == {}
        assert second.state.international.providers == {}
        assert first.state.import_source_limits is not second.state.import_source_limits
    finally:
        await first.state.fsp_client.aclose()
        await second.state.fsp_client.aclose()


async def test_real_factories_are_sync_request_scoped_and_share_only_limits(composed, db):
    import inspect

    from app.core.errors import UnauthorizedError
    from app.models.enums import UserRole
    from app.services.access import Principal

    app, _client, _provider = composed
    assert not inspect.iscoroutinefunction(app.state.import_batch_operations)
    assert not inspect.iscoroutinefunction(app.state.external_identity_operations)
    principal = Principal(uuid4(), UserRole.CANDIDATE)
    async with db.sessionmaker() as first, db.sessionmaker() as second:
        with pytest.raises(UnauthorizedError):
            app.state.import_batch_operations(first, None, app.state.cipher)
        one = app.state.import_batch_operations(first, principal, app.state.cipher)
        two = app.state.import_batch_operations(second, principal, app.state.cipher)
        assert one.session is first and two.session is second
        assert one.sources.limits is two.sources.limits is app.state.import_source_limits
        anonymous = app.state.external_identity_operations(first, None, app.state.cipher)
        with pytest.raises(UnauthorizedError):
            await anonymous.list_methods()


async def test_ordinary_request_uses_application_database_role(composed, db):
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from tests.dbsetup import APP_ROLE

    _app, client, _provider = composed
    token = await register_candidate(client)
    roles = []

    def observe(_session, _transaction, connection):
        if connection.dialect.name == "postgresql":
            roles.append(connection.exec_driver_sql("SELECT current_user").scalar_one())

    event.listen(Session, "after_begin", observe)
    try:
        response = await client.get("/api/v1/auth/me", headers=bearer(token))
    finally:
        event.remove(Session, "after_begin", observe)
    assert response.status_code == 200, response.text
    if db.engine.dialect.name == "postgresql":
        assert roles and set(roles) == {APP_ROLE}


async def test_projection_failure_rolls_back_database_mutation(composed, db):
    from pydantic import ValidationError
    from sqlalchemy import func, select

    from app.db.session import set_rls_context
    from app.models import ProfileImportBatch
    from app.models.enums import UserRole
    from app.schemas.import_batches import ImportBatchOut
    from app.services.access import Principal
    from app.services.profile_import_batch import ImportItemSpec

    app, client, _provider = composed
    token = await register_candidate(client)
    actor = app.state.tokens.decode_access(token).user_id
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor, UserRole.CANDIDATE)
        operations = app.state.import_batch_operations(
            session,
            Principal(actor, UserRole.CANDIDATE),
            app.state.cipher,
        )
        with pytest.raises(ValidationError):
            await operations._mutate(
                operations.service.create(
                    actor,
                    [ImportItemSpec(uuid4(), "file")],
                    idempotency_key="bad-projection",
                    available_kinds={"file"},
                ),
                lambda _view: ImportBatchOut.model_validate({}),
            )
        count = await session.scalar(select(func.count()).select_from(ProfileImportBatch))
        assert count == 0


async def test_fsp_transport_uses_regular_configured_client():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"id": "LOCAL-1", "full_name": "Synthetic Candidate"})

    config = InternationalConfig(fsp_transport=httpx.MockTransport(respond))
    app = create_app(isolated_settings(), international=config)
    try:
        athlete = await app.state.fsp_client.get_athlete("LOCAL-1")
        assert athlete.full_name == "Synthetic Candidate"
        assert str(calls[0].url) == "https://fsp.synthetic.test/api/v1/athletes/LOCAL-1"
    finally:
        await app.state.fsp_client.aclose()


def test_provider_registry_is_fixed_at_bootstrap():
    source = {}
    config = InternationalConfig(providers=source)
    source["user_supplied"] = object()
    assert config.providers == {}
    with pytest.raises(TypeError):
        config.providers["dynamic"] = object()
    with pytest.raises(ValueError, match="provider key"):
        InternationalConfig(providers={"https://user-supplied.example": object()})
    with pytest.raises(ValueError, match="configured OIDC provider"):
        InternationalConfig(providers={"synthetic": object()})


async def test_unknown_provider_is_unavailable_in_ordinary_application(db):
    app = create_app(isolated_settings())
    app.dependency_overrides[get_database] = lambda: db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v1/auth/login/external/start", json={"provider": "unknown"}
            )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "service_unavailable"
        assert "set-cookie" not in response.headers
    finally:
        await app.state.fsp_client.aclose()


class SyntheticOidc:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.provider = OidcProvider(
            issuer="https://127.0.0.1:9000",
            client_id="synthetic-client",
            authorization_endpoint="https://127.0.0.1:9000/authorize",
            token_endpoint="https://127.0.0.1:9000/token",
            jwks_uri="https://127.0.0.1:9000/jwks",
            redirect_uri="https://127.0.0.1:8000/callback",
            approved=True,
            allow_local_http=True,
        )
        self.codes = {}
        self.calls = []

    def authorize(self, challenge, *, subject="synthetic-subject", email="synthetic@example.org"):
        query = parse_qs(urlsplit(challenge["authorization_url"]).query)
        code = uuid4().hex
        self.codes[code] = (query, subject, email)
        return {"operation_id": challenge["operation_id"], "state": query["state"][0], "code": code}

    def respond(self, request):
        self.calls.append(request)
        if request.url.path == "/jwks":
            key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            key.update(kid="synthetic-key", alg="RS256", use="sig")
            return httpx.Response(200, json={"keys": [key]})
        assert request.url.path == "/token"
        form = parse_qs(request.content.decode())
        query, subject, email = self.codes.pop(form["code"][0])
        verifier = form["code_verifier"][0]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        assert query["code_challenge"] == [challenge.rstrip(b"=").decode()]
        assert form["redirect_uri"] == [self.provider.redirect_uri]
        token = jwt.encode(
            {
                "iss": self.provider.issuer,
                "sub": subject,
                "aud": self.provider.client_id,
                "iat": time.time() - 1,
                "exp": time.time() + 60,
                "nonce": query["nonce"][0],
                "email": email,
                "email_verified": True,
            },
            self.key,
            algorithm="RS256",
            headers={"kid": "synthetic-key"},
        )
        return httpx.Response(200, json={"id_token": token})


class SyntheticFsp:
    def __init__(self):
        self.unavailable = False
        self.calls = []

    def respond(self, request):
        self.calls.append(request)
        path = request.url.path
        if path.endswith("/verification/start"):
            return httpx.Response(
                200,
                json={
                    "request_id": "synthetic-verify",
                    "email_masked": "s***@example.org",
                    "expires_in": 600,
                },
            )
        if path.endswith("/verification/confirm"):
            assert json.loads(request.content)["code"] == "424242"
            return httpx.Response(200, json={"athlete_id": "LOCAL-1"})
        if self.unavailable:
            return httpx.Response(503, text="synthetic provider is offline")
        if path.endswith("/results"):
            return httpx.Response(200, json=[])
        if path.endswith("/questionnaire"):
            return httpx.Response(
                200,
                json={
                    "specialization": "FSP Developer",
                    "city": "Казань",
                    "experience_years": 3,
                    "stack": ["Python"],
                },
            )
        assert path.endswith("/athletes/LOCAL-1")
        return httpx.Response(200, json={"id": "LOCAL-1", "full_name": "Synthetic FSP Candidate"})


def test_bootstrap_rejects_unsupported_storage_keys_and_multiple_issuers():
    provider = SyntheticOidc().provider
    for key in ["_configured", "with-hyphen", "a" * 33]:
        with pytest.raises(ValueError, match="provider key"):
            InternationalConfig(providers={key: provider})
    with pytest.raises(ValueError, match="one trusted OIDC issuer"):
        InternationalConfig(
            providers={
                "synthetic": provider,
                "other": replace(provider, issuer="https://other.example"),
            }
        )
    with pytest.raises(ValueError, match="HTTPS issuer"):
        InternationalConfig(
            providers={"synthetic": replace(provider, issuer="http://127.0.0.1:9000")}
        )


@pytest.fixture
async def composed(db):
    provider = SyntheticOidc()
    fsp = SyntheticFsp()
    config = InternationalConfig(
        providers={"synthetic": provider.provider},
        oidc_transport=httpx.MockTransport(provider.respond),
        fsp_transport=httpx.MockTransport(fsp.respond),
    )
    app = create_app(isolated_settings(), international=config)
    app.dependency_overrides[get_database] = lambda: db
    app.state.rate_limits["auth"] = (1000, 60)
    app.state.rate_limits["email"] = (1000, 3600)
    app.state.synthetic_fsp = fsp
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        try:
            yield app, client, provider
        finally:
            await app.state.fsp_client.aclose()


LINK = "/api/v1/account/identities"
LOGIN = "/api/v1/auth/login/external"


async def link_synthetic(client, provider, token, *, subject="synthetic-subject"):
    start = await client.post(
        LINK + "/start",
        headers=bearer(token),
        json={
            "provider": "synthetic",
            "current_password": PASSWORD,
            "next": "/app/vacancies/demo",
        },
    )
    assert start.status_code == 200, start.text
    proof = provider.authorize(start.json(), subject=subject)
    result = await client.post(LINK + "/complete", headers=bearer(token), json=proof)
    assert result.status_code == 200, result.text
    return result.json(), proof


async def test_ordinary_create_app_link_login_cookies_and_one_token(composed, db):
    from sqlalchemy import func, select

    from app.models import RefreshToken

    app, client, provider = composed
    token = await register_candidate(client)
    owner = app.state.tokens.decode_access(token).user_id
    linked, _link_proof = await link_synthetic(client, provider, token)
    assert linked["provider"] == "synthetic" and linked["next"] == "/app/vacancies/demo"
    assert (await client.get(LINK, headers=bearer(token))).json() == [
        {
            "identity_id": linked["identity_id"],
            "provider": "synthetic",
        }
    ]
    async with db.sessionmaker() as session:
        before = await session.scalar(select(func.count()).select_from(RefreshToken))
    client.cookies.clear()
    start = await client.post(
        LOGIN + "/start",
        json={
            "provider": "synthetic",
            "next": "/app/vacancies/demo",
        },
    )
    assert start.status_code == 200, start.text
    proof = provider.authorize(start.json())
    result = await client.post(LOGIN + "/complete", json=proof)
    assert result.status_code == 200, result.text
    assert result.json()["next"] == "/app/vacancies/demo"
    claims = app.state.tokens.decode_access(result.json()["result"]["access_token"])
    assert claims.user_id == owner and claims.role == "candidate"
    cookies = result.headers.get_list("set-cookie")
    assert sum(cookie.startswith("refresh_token=") for cookie in cookies) == 1
    assert any(
        "HttpOnly" in cookie and "SameSite=strict" in cookie
        for cookie in cookies
        if cookie.startswith("refresh_token=")
    )
    async with db.sessionmaker() as session:
        after = await session.scalar(select(func.count()).select_from(RefreshToken))
    assert after == before + 1
    refreshed = await client.post(
        "/api/v1/auth/refresh",
        headers={
            "X-CSRF-Token": client.cookies["csrf_token"],
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    calls = len(provider.calls)
    replay = await client.post(LOGIN + "/complete", json=proof)
    assert replay.status_code >= 400 and len(provider.calls) == calls


async def test_same_email_unlinked_subject_never_logs_into_existing_account(composed, db):
    from app.models import User

    app, client, provider = composed
    token = await register_candidate(client)
    await link_synthetic(client, provider, token)
    async with db.sessionmaker() as session:
        user = await session.get(User, app.state.tokens.decode_access(token).user_id)
        email = user.email
    client.cookies.clear()
    start = await client.post(LOGIN + "/start", json={"provider": "synthetic"})
    proof = provider.authorize(start.json(), subject="unlinked-subject", email=email)
    response = await client.post(LOGIN + "/complete", json=proof)
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "external_identity_not_found"
    assert not any(c.startswith("refresh_token=") for c in response.headers.get_list("set-cookie"))


async def test_admin_external_login_keeps_local_mfa_without_session_cookie(composed, db):
    app, client, provider = composed
    token = await create_admin(db, app)
    await link_synthetic(client, provider, token, subject="synthetic-admin")
    client.cookies.clear()
    start = await client.post(
        LOGIN + "/start", json={"provider": "synthetic", "next": "/app/wrong-role"}
    )
    proof = provider.authorize(start.json(), subject="synthetic-admin")
    response = await client.post(LOGIN + "/complete", json=proof)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["next"] == "/admin" and body["result"]["mfa_required"]
    assert app.state.tokens.decode_mfa(body["result"]["mfa_token"]).user_id == (
        app.state.tokens.decode_access(token).user_id
    )
    assert not any(
        c.startswith(("refresh_token=", "csrf_token="))
        for c in response.headers.get_list("set-cookie")
    )


async def test_link_callback_survives_new_app_and_uses_durable_provider(composed, db):
    app, client, provider = composed
    token = await register_candidate(client)
    start = await client.post(
        LINK + "/start",
        headers=bearer(token),
        json={
            "provider": "synthetic",
            "current_password": PASSWORD,
        },
    )
    proof = provider.authorize(start.json())
    restarted = create_app(app.state.settings, international=app.state.international)
    restarted.dependency_overrides[get_database] = lambda: db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted),
            base_url="http://test",
            cookies=client.cookies,
        ) as other:
            result = await other.post(LINK + "/complete", headers=bearer(token), json=proof)
        assert result.status_code == 200, result.text
        assert result.json()["provider"] == "synthetic"
    finally:
        await restarted.state.fsp_client.aclose()


async def test_changed_issuer_after_restart_is_rejected_before_any_provider_io(composed, db):
    app, client, provider = composed
    token = await register_candidate(client)
    start = await client.post(
        LINK + "/start",
        headers=bearer(token),
        json={
            "provider": "synthetic",
            "current_password": PASSWORD,
        },
    )
    proof = provider.authorize(start.json())
    changed = InternationalConfig(
        providers={"synthetic": replace(provider.provider, issuer="https://other.example")},
        oidc_transport=httpx.MockTransport(provider.respond),
    )
    restarted = create_app(app.state.settings, international=changed)
    restarted.dependency_overrides[get_database] = lambda: db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted),
            base_url="http://test",
            cookies=client.cookies,
        ) as other:
            result = await other.post(LINK + "/complete", headers=bearer(token), json=proof)
        assert (
            result.status_code == 400 and result.json()["error"]["code"] == "oidc_invalid_callback"
        )
        assert not provider.calls
    finally:
        await restarted.state.fsp_client.aclose()


async def test_denied_callback_consumes_flow_and_returns_only_safe_next(composed):
    _app, client, provider = composed
    start = await client.post(
        LOGIN + "/start",
        json={
            "provider": "synthetic",
            "next": "/app/vacancies/demo",
        },
    )
    proof = provider.authorize(start.json())
    proof.pop("code")
    denied = await client.post(LOGIN + "/complete", json=proof | {"error": "access_denied"})
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "external_authorization_denied"
    assert denied.json()["error"]["next"] == "/app/vacancies/demo"
    assert not provider.calls
    replay = await client.post(LOGIN + "/complete", json=proof | {"error": "access_denied"})
    assert replay.status_code >= 400 and not provider.calls


async def test_oidc_sign_in_never_enables_external_profile_import(composed):
    _app, client, provider = composed
    token = await register_candidate(client)
    response = await client.post(
        "/api/v1/candidate/import/batches/grants/start",
        headers=bearer(token),
        json={"provider": "synthetic"},
    )
    assert response.status_code == 503 and not provider.calls
    assert "set-cookie" not in response.headers


async def test_import_revoke_cannot_revoke_notification_scope(composed, db):
    from app.db.session import set_rls_context
    from app.models.enums import UserRole
    from app.services.profile_import_batch import NOTIFICATION_SCOPE, ProviderGrantService

    app, client, _provider = composed
    token = await register_candidate(client)
    actor = app.state.tokens.decode_access(token).user_id
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor, UserRole.CANDIDATE)
        notification = await ProviderGrantService(session).grant(actor, "file", NOTIFICATION_SCOPE)
        await session.commit()
    response = await client.delete(
        BATCH + f"/grants/{notification.grant_id}", headers=bearer(token)
    )
    assert response.status_code == 404, response.text
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor, UserRole.CANDIDATE)
        assert await ProviderGrantService(session).check_grant(
            actor,
            notification.grant_id,
            NOTIFICATION_SCOPE,
        )


async def test_link_wrong_password_and_cross_browser_do_not_touch_provider(composed):
    _app, client, provider = composed
    token = await register_candidate(client)
    wrong = await client.post(
        LINK + "/start",
        headers=bearer(token),
        json={
            "provider": "synthetic",
            "current_password": "wrong-synthetic-password",
        },
    )
    assert wrong.status_code == 403 and wrong.json()["error"]["code"] == "wrong_password"
    assert "set-cookie" not in wrong.headers and not provider.calls
    start = await client.post(
        LINK + "/start",
        headers=bearer(token),
        json={
            "provider": "synthetic",
            "current_password": PASSWORD,
        },
    )
    proof = provider.authorize(start.json())
    client.cookies.clear()
    response = await client.post(LINK + "/complete", headers=bearer(token), json=proof)
    assert response.status_code == 400 and not provider.calls


BATCH = "/api/v1/candidate/import/batches"


async def drain_owned_attempts(app, db, actor, *, claim_ready=None):
    """Exercise the real durable queue seam with actor sessions, never a system bypass."""
    from app.db.session import set_rls_context
    from app.integrations.sources import SourceFailure
    from app.international import make_import_sources
    from app.models.enums import UserRole
    from app.services.access import Principal
    from app.services.profile_import_batch import ProfileImportBatchService

    def paused(kind):
        return kind != "file" and (
            kind != "fsp" or not app.state.settings.fsp_enabled or app.state.fsp_client is None
        )

    async with db.sessionmaker() as scan_session:
        await set_rls_context(scan_session, actor, UserRole.CANDIDATE)
        queued = await ProfileImportBatchService(
            scan_session, app.state.cipher
        ).list_queued_attempts()
        await scan_session.commit()
    for queued_item in queued:
        ids = (
            queued_item.actor_id,
            queued_item.batch_id,
            queued_item.item_id,
            queued_item.attempt_id,
        )
        async with db.sessionmaker() as claim_session:
            await set_rls_context(claim_session, actor, UserRole.CANDIDATE)
            claim = await ProfileImportBatchService(claim_session, app.state.cipher).start_attempt(
                *ids,
                paused=paused(queued_item.kind),
            )
            await claim_session.commit()
        if claim is None:
            continue
        if claim_ready is not None:
            claim_ready.set()

        async def guard(ids=ids, token=claim.claim_token, kind=claim.kind):
            async with db.sessionmaker() as guard_session:
                await set_rls_context(guard_session, actor, UserRole.CANDIDATE)
                admitted = await ProfileImportBatchService(
                    guard_session,
                    app.state.cipher,
                ).check_attempt(*ids, token, paused=paused(kind))
                await guard_session.commit()
                return admitted

        async with db.sessionmaker() as parser_session:
            await set_rls_context(parser_session, actor, UserRole.CANDIDATE)
            sources = make_import_sources(
                parser_session,
                Principal(actor, UserRole.CANDIDATE),
                settings=app.state.settings,
                fsp=app.state.fsp_client,
                limits=app.state.import_source_limits,
                before_io=guard,
            )
            try:
                if claim.kind == "file":
                    name = "resume.pdf" if claim.media_type == "application/pdf" else "resume.docx"
                    result = await sources.run_file(claim.content, name, claim.media_type)
                else:
                    result = await sources.run_fsp()
                outcome = {"data": result.data, "attribution": result.attribution}
            except SourceFailure as failure:
                outcome = {"error_code": failure.code, "retryable": failure.retryable}
        async with db.sessionmaker() as finish_session:
            await set_rls_context(finish_session, actor, UserRole.CANDIDATE)
            await ProfileImportBatchService(
                finish_session,
                app.state.cipher,
            ).finish_attempt(*ids, claim.claim_token, paused=paused(claim.kind), **outcome)
            await finish_session.commit()


async def test_revoke_waiting_attempt_commits_denial_without_parsing(composed, db):
    import asyncio

    from sqlalchemy import func, select

    from app.db.session import set_rls_context
    from app.models import AuditLog, ProfileImportAttempt
    from app.models.enums import UserRole

    app, client, _provider = composed
    token = await register_candidate(client)
    actor = app.state.tokens.decode_access(token).user_id
    headers = bearer(token)
    grant = await client.post(BATCH + "/grants", headers=headers, json={"provider": "file"})
    grant_id, item_id = grant.json()["grant_id"], str(uuid4())
    created = await client.post(
        BATCH,
        headers=headers | {"Idempotency-Key": "queued-revoke"},
        json={
            "items": [{"item_id": item_id, "kind": "file", "consent_id": grant_id}],
        },
    )
    batch = created.json()
    batch_id = batch["batch_id"]
    uploaded = await client.put(
        BATCH + f"/{batch_id}/items/{item_id}/file",
        headers=headers,
        data={"expected_attempt_id": batch["items"][0]["attempt_id"]},
        files={"file": ("resume.docx", docx(), "application/octet-stream")},
    )
    assert uploaded.status_code == 200, uploaded.text
    semaphore = app.state.import_source_limits.file
    await semaphore.acquire()
    await semaphore.acquire()
    ready = asyncio.Event()
    task = asyncio.create_task(drain_owned_attempts(app, db, actor, claim_ready=ready))
    released = False
    try:
        await asyncio.wait_for(ready.wait(), 15)
        revoked = await client.delete(BATCH + f"/grants/{grant_id}", headers=headers)
        assert revoked.status_code == 204, revoked.text
        semaphore.release()
        semaphore.release()
        released = True
        await asyncio.wait_for(task, 15)
    finally:
        if not released:
            semaphore.release()
            semaphore.release()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    final = (await client.get(BATCH + f"/{batch_id}", headers=headers)).json()
    assert final["items"][0]["error"] == {"code": "consent_revoked", "retryable": False}
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor, UserRole.CANDIDATE)
        assert await session.scalar(select(ProfileImportAttempt.status)) == "revoked"
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.action == "profile.resume_parsed",
                )
            )
            == 0
        )


async def test_real_batch_files_fsp_partial_failure_retry_and_apply_replay(composed, db):
    app, client, _provider = composed
    token = await register_candidate(client)
    headers = bearer(token)
    actor = app.state.tokens.decode_access(token).user_id
    before_caps = (await client.get(BATCH + "/capabilities", headers=headers)).json()
    assert {c["kind"]: c for c in before_caps["sources"]}["file"]["reason"] == "consent_required"
    await link_fsp(client, token, "LOCAL-1")
    grants = {}
    for kind in ["file", "fsp"]:
        response = await client.post(BATCH + "/grants", headers=headers, json={"provider": kind})
        assert response.status_code == 201, response.text
        grants[kind] = response.json()["grant_id"]
    capabilities = (await client.get(BATCH + "/capabilities", headers=headers)).json()
    caps = {c["kind"]: c for c in capabilities["sources"]}
    assert caps["file"]["available"] and caps["fsp"]["available"]
    assert (
        not caps["linkedin"]["available"]
        and caps["linkedin"]["reason"] == "provider_access_unconfirmed"
    )
    file1, file2, fsp_id, external_id = (str(uuid4()) for _ in range(4))
    created = await client.post(
        BATCH,
        headers=headers | {"Idempotency-Key": "create-batch"},
        json={
            "items": [
                {"item_id": file1, "kind": "file", "consent_id": grants["file"]},
                {"item_id": file2, "kind": "file", "consent_id": grants["file"]},
                {"item_id": fsp_id, "kind": "fsp", "consent_id": grants["fsp"]},
                {"item_id": external_id, "kind": "linkedin"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    batch = created.json()
    assert batch["base_profile_version"] is None
    batch_id = batch["batch_id"]
    attempts = {i["item_id"]: i["attempt_id"] for i in batch["items"]}
    for item_id, content, name, media in [
        (
            file1,
            docx(),
            "resume.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        (
            file2,
            pdf(["Jane Smith", "Senior Python developer, six years experience"]),
            "resume.pdf",
            "application/pdf",
        ),
    ]:
        uploaded = await client.put(
            BATCH + f"/{batch_id}/items/{item_id}/file",
            headers=headers,
            data={"expected_attempt_id": attempts[item_id]},
            files={"file": (name, content, media)},
        )
        assert uploaded.status_code == 200, uploaded.text
    app.state.synthetic_fsp.unavailable = True
    await drain_owned_attempts(app, db, actor)
    partial = (await client.get(BATCH + f"/{batch_id}", headers=headers)).json()
    states = {i["item_id"]: i for i in partial["items"]}
    assert states[file1]["state"] == states[file2]["state"] == "succeeded"
    assert states[fsp_id]["error"] == {"code": "upstream_unavailable", "retryable": True}
    assert states[external_id]["state"] == "unavailable"
    assert any(f["field"] == "title" and f["variants"] for f in partial["fields"])
    retried = await client.post(
        BATCH + f"/{batch_id}/items/{fsp_id}/retry",
        headers=headers | {"Idempotency-Key": "retry-fsp"},
        json={"expected_attempt_id": attempts[fsp_id]},
    )
    assert retried.status_code == 200, retried.text
    assert {i["item_id"]: i for i in retried.json()["items"]}[file1]["attempt_id"] == attempts[
        file1
    ]
    app.state.synthetic_fsp.unavailable = False
    await drain_owned_attempts(app, db, actor)
    current = (await client.get(BATCH + f"/{batch_id}", headers=headers)).json()
    states = {i["item_id"]: i for i in current["items"]}
    assert states[fsp_id]["state"] == "succeeded"
    title = next(f for f in current["fields"] if f["field"] == "title")
    grade = next(f for f in current["fields"] if f["field"] == "grade")
    specialization = next(f for f in current["fields"] if f["field"] == "specialization")
    assert grade["variants"] and specialization["variants"]
    assert not grade["locked"] and not specialization["locked"]
    payload = {
        "expected_profile_version": current["profile_version"],
        "expected_batch_version": current["batch_version"],
        "selections": [{"field": "title", "option_id": title["variants"][0]["option_id"]}],
    }
    apply_headers = headers | {"Idempotency-Key": "apply-once"}
    applied = await client.post(BATCH + f"/{batch_id}/apply", headers=apply_headers, json=payload)
    assert applied.status_code == 200, applied.text
    receipt = applied.json()
    assert set(receipt) == {"batch_id", "profile_version", "changed_fields"}
    edited = await client.patch(
        "/api/v1/candidate/profile", headers=headers, json={"title": "Manual after apply"}
    )
    assert edited.status_code == 200, edited.text
    replay = await client.post(BATCH + f"/{batch_id}/apply", headers=apply_headers, json=payload)
    assert replay.status_code == 200 and replay.json() == receipt
    read_profile = await client.get("/api/v1/candidate/profile", headers=headers)
    assert read_profile.json()["title"] == "Manual after apply"
    changed = await client.post(
        BATCH + f"/{batch_id}/apply",
        headers=apply_headers,
        json=payload | {"expected_profile_version": "0"},
    )
    assert changed.status_code == 409 and changed.json()["error"]["code"] == "idempotency_conflict"
    stale = await client.post(
        BATCH + f"/{batch_id}/apply",
        headers=headers | {"Idempotency-Key": "stale-profile"},
        json=payload,
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "profile_version_conflict"
    fresh = (await client.get(BATCH + f"/{batch_id}", headers=headers)).json()
    stale_batch = await client.post(
        BATCH + f"/{batch_id}/apply",
        headers=headers | {"Idempotency-Key": "stale-batch"},
        json=payload
        | {
            "expected_profile_version": fresh["profile_version"],
            "expected_batch_version": "0",
        },
    )
    assert (
        stale_batch.status_code == 409
        and stale_batch.json()["error"]["code"] == "batch_version_conflict"
    )
    level_payload = payload | {
        "expected_profile_version": fresh["profile_version"],
        "expected_batch_version": fresh["batch_version"],
        "selections": [
            {"field": "grade", "option_id": grade["variants"][0]["option_id"]},
            {"field": "specialization", "option_id": specialization["variants"][0]["option_id"]},
        ],
    }
    levels = await client.post(
        BATCH + f"/{batch_id}/apply",
        headers=headers | {"Idempotency-Key": "apply-levels"},
        json=level_payload,
    )
    assert levels.status_code == 200, levels.text
    assert set(levels.json()["changed_fields"]) == {"grade", "specialization"}
