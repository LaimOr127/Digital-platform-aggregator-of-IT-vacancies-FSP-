"""Synthetic local OIDC provider: generated keys, fake codes, no real accounts/network."""

import base64
import hashlib
import json
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.integrations.oidc import OidcFailure, OidcProvider, OidcRelyingParty


@pytest.fixture
def local_provider():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="synthetic-key", alg="RS256", use="sig")
    config = OidcProvider(
        issuer="http://127.0.0.1:9000",
        client_id="local-client",
        authorization_endpoint="http://127.0.0.1:9000/authorize",
        token_endpoint="http://127.0.0.1:9000/token",
        jwks_uri="http://127.0.0.1:9000/jwks",
        redirect_uri="http://127.0.0.1:8000/callback",
        approved=True,
        allow_local_http=True,
    )
    calls, changes = [], {}
    context = {}

    def respond(request):
        calls.append(request)
        if request.url.path == "/jwks":
            return httpx.Response(200, json={"keys": changes.get("keys", [jwk])})
        assert request.url.path == "/token"
        body = parse_qs(request.content.decode())
        assert body["code"] == ["synthetic-code"]
        assert body["redirect_uri"] == [config.redirect_uri]
        assert body["client_id"] == [config.client_id]
        actual = (
            base64.urlsafe_b64encode(hashlib.sha256(body["code_verifier"][0].encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        assert actual == context["challenge"]
        if "response" in changes:
            return changes["response"]
        claims = dict(
            iss=config.issuer,
            sub="local-subject",
            aud=config.client_id,
            exp=time.time() + 60,
            iat=time.time() - 1,
            nonce=context["nonce"],
            email="same@example.org",
            email_verified=True,
        )
        claims.update(changes.get("claims", {}))
        for name in changes.get("missing", []):
            claims.pop(name)
        token = jwt.encode(
            claims,
            changes.get("key", key),
            algorithm=changes.get("algorithm", "RS256"),
            headers=changes.get("headers", {"kid": "synthetic-key"}),
        )
        return httpx.Response(200, json={"id_token": token, "access_token": "do-not-log-me"})

    rp = OidcRelyingParty(config, transport=httpx.MockTransport(respond))
    begin = rp.begin()
    query = parse_qs(urlsplit(begin.authorization_url).query)
    context.update(nonce=query["nonce"][0], challenge=query["code_challenge"][0])
    return rp, begin, changes, calls


async def test_code_flow_pkce_identity_and_no_secrets(local_provider, caplog):
    rp, begin, _changes, calls = local_provider
    query = parse_qs(urlsplit(begin.authorization_url).query)
    assert query["scope"] == ["openid"] and query["code_challenge_method"] == ["S256"]
    identity = await rp.complete(begin.transaction, state=query["state"][0], code="synthetic-code")
    assert (identity.issuer, identity.subject) == (rp.provider.issuer, "local-subject")
    assert not hasattr(identity, "email")
    assert len(calls) == 2
    assert "do-not-log-me" not in caplog.text
    assert begin.transaction.state not in repr(begin)
    assert begin.transaction.nonce not in repr(begin.transaction)
    with pytest.raises(OidcFailure) as failure:
        await rp.complete(begin.transaction, state=query["state"][0], code="synthetic-code")
    assert failure.value.code == "oidc_invalid_callback" and len(calls) == 2


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://evil.example"},
        {"aud": "another-client"},
        {"exp": 1},
        {"nonce": "wrong"},
        {"nonce": "不匹配"},
        {"nonce": 123},
        {"sub": ""},
        {"sub": 1},
        {"sub": "x" * 256},
        {"iat": time.time() + 3600},
        {"exp": "99999999999"},
        {"exp": float("inf")},
        {"azp": "another-client"},
        {"aud": ["local-client", "other"]},
        {"aud": ["local-client", "other"], "azp": "wrong"},
        {"aud": ["local-client", "other"], "azp": "local-client"},
        {"aud": ["local-client", "local-client"], "azp": "local-client"},
        {"sub": "non-ascii-用户"},
        {"sub": "embedded\x00nul"},
    ],
)
async def test_reject_invalid_claims(local_provider, claims):
    rp, begin, changes, calls = local_provider
    changes["claims"] = claims
    with pytest.raises(OidcFailure) as failure:
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")
    assert failure.value.code == "oidc_invalid_callback" and not failure.value.retryable
    assert len(calls) == 2


@pytest.mark.parametrize("missing", ["iss", "aud", "exp", "iat", "sub", "nonce"])
async def test_required_claims(local_provider, missing):
    rp, begin, changes, _calls = local_provider
    changes["missing"] = [missing]
    with pytest.raises(OidcFailure, match="oidc_invalid_callback"):
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")


@pytest.mark.parametrize(
    "mutation", ["signature", "algorithm", "none", "kid", "ambiguous", "key_use"]
)
async def test_reject_signing_attacks(local_provider, mutation):
    rp, begin, changes, calls = local_provider
    if mutation == "signature":
        changes["key"] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    elif mutation == "algorithm":
        changes.update(algorithm="HS256", key="x" * 64)
    elif mutation == "none":
        changes.update(algorithm="none", key=None)
    elif mutation == "kid":
        changes["headers"] = {"kid": "unknown", "jku": "https://evil.example/keys"}
    else:
        jwk = json.loads(
            jwt.algorithms.RSAAlgorithm.to_jwk(
                rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
            )
        )
        jwk.update(kid="synthetic-key", use="enc" if mutation == "key_use" else "sig")
        changes["keys"] = [jwk, jwk] if mutation == "ambiguous" else [jwk]
    with pytest.raises(OidcFailure, match="oidc_invalid_callback"):
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")
    assert all(request.url.host == "127.0.0.1" for request in calls)


@pytest.mark.parametrize(
    "mutation", ["wrong_state", "unicode_state", "expired", "issuer", "client", "redirect"]
)
async def test_callback_context_rejected_before_network(local_provider, mutation):
    rp, begin, _changes, calls = local_provider
    state = begin.transaction.state
    if mutation == "wrong_state":
        state = "wrong"
    elif mutation == "unicode_state":
        state = "错误"
    elif mutation == "expired":
        begin.transaction.expires_at = time.time() - 1
    elif mutation == "issuer":
        begin.transaction.issuer = "https://other.example"
    elif mutation == "client":
        begin.transaction.client_id = "other-client"
    else:
        begin.transaction.redirect_uri = "https://other.example/callback"
    with pytest.raises(OidcFailure, match="oidc_invalid_callback"):
        await rp.complete(begin.transaction, state=state, code="synthetic-code")
    assert not calls


@pytest.mark.parametrize(
    "error,expected,retryable",
    [
        ("access_denied", "oidc_access_denied", False),
        ("temporarily_unavailable", "oidc_provider_unavailable", True),
        ("secret provider error", "oidc_invalid_callback", False),
    ],
)
async def test_provider_callback_errors(local_provider, error, expected, retryable):
    rp, begin, _changes, calls = local_provider
    with pytest.raises(OidcFailure) as failure:
        await rp.complete(begin.transaction, state=begin.transaction.state, error=error)
    assert failure.value.code == expected and failure.value.retryable == retryable
    assert not calls


@pytest.mark.parametrize(
    "response,code,retryable",
    [
        (httpx.Response(503, text="private"), "oidc_provider_unavailable", True),
        (httpx.Response(429), "oidc_provider_unavailable", True),
        (
            httpx.Response(302, headers={"Location": "https://evil.example"}),
            "oidc_invalid_callback",
            False,
        ),
        (httpx.Response(200, text="not-json"), "oidc_invalid_callback", False),
        (httpx.Response(200, json=[]), "oidc_invalid_callback", False),
        (httpx.Response(200, json={}), "oidc_invalid_callback", False),
        (httpx.Response(200, content=b"x" * (1024 * 1024 + 1)), "oidc_invalid_callback", False),
    ],
)
async def test_token_endpoint_failure_is_safe(local_provider, response, code, retryable):
    rp, begin, changes, calls = local_provider
    changes["response"] = response
    with pytest.raises(OidcFailure) as failure:
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")
    assert str(failure.value) == code and failure.value.retryable == retryable
    assert len(calls) == 1


async def test_equal_email_distinct_subjects_never_linked(local_provider):
    rp, begin, changes, _calls = local_provider
    identity1 = await rp.complete(
        begin.transaction, state=begin.transaction.state, code="synthetic-code"
    )
    # Same email, distinct stable subject. RP exposes no email-based identity resolution.
    txn = replace(begin.transaction, consumed=False)
    changes["claims"] = {"sub": "second-subject"}
    identity2 = await rp.complete(txn, state=txn.state, code="synthetic-code")
    assert identity1 != identity2


def test_unapproved_provider_and_http_safety(local_provider):
    rp, _begin, _changes, _calls = local_provider
    with pytest.raises(OidcFailure, match="oidc_not_configured"):
        OidcRelyingParty(replace(rp.provider, approved=False)).begin()
    for field, value in [
        ("issuer", "http://external.example"),
        ("jwks_uri", "https://user:password@provider.example/jwks"),
        ("token_endpoint", "https://provider.example/token?code=bad"),
    ]:
        with pytest.raises(ValueError):
            replace(rp.provider, **{field: value})
    with pytest.raises(ValueError):
        replace(rp.provider, allow_local_http=False)


async def test_confidential_client_auth(local_provider):
    rp, begin, _changes, _calls = local_provider
    secret = "synthetic:with space"
    config = replace(rp.provider, client_secret=secret)

    def respond(request):
        expected = base64.b64encode(b"local-client:synthetic%3Awith+space").decode()
        assert request.headers["Authorization"] == f"Basic {expected}"
        assert secret not in request.content.decode()
        return httpx.Response(503)

    rp = OidcRelyingParty(config, transport=httpx.MockTransport(respond))
    with pytest.raises(OidcFailure, match="oidc_provider_unavailable"):
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")
    assert secret not in repr(config)


async def test_transport_failure_and_cancel(local_provider):
    import asyncio

    rp, begin, _changes, _calls = local_provider

    def respond(request):
        raise httpx.ConnectError("private provider text with credentials")

    rp = OidcRelyingParty(rp.provider, transport=httpx.MockTransport(respond))
    with pytest.raises(OidcFailure) as failure:
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")
    assert str(failure.value) == "oidc_provider_unavailable" and failure.value.retryable

    async def blocked(request):
        await asyncio.Event().wait()

    txn = replace(begin.transaction, consumed=False)
    rp = OidcRelyingParty(rp.provider, transport=httpx.MockTransport(blocked))
    task = asyncio.create_task(rp.complete(txn, state=txn.state, code="synthetic-code"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_missing_code_and_error_code_ambiguity(local_provider):
    rp, begin, _changes, calls = local_provider
    with pytest.raises(OidcFailure, match="oidc_invalid_callback"):
        await rp.complete(begin.transaction, state=begin.transaction.state)
    txn = replace(begin.transaction, consumed=False)
    with pytest.raises(OidcFailure, match="oidc_invalid_callback"):
        await rp.complete(txn, state=txn.state, code="synthetic-code", error="access_denied")
    assert not calls


async def test_overall_timeout(local_provider, monkeypatch):
    import asyncio

    rp, begin, _changes, _calls = local_provider
    original_timeout = asyncio.timeout
    monkeypatch.setattr("app.integrations.oidc.asyncio.timeout", lambda _: original_timeout(0.01))

    async def blocked(request):
        await asyncio.Event().wait()

    rp = OidcRelyingParty(rp.provider, transport=httpx.MockTransport(blocked))
    with pytest.raises(OidcFailure) as failure:
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")
    assert failure.value.code == "oidc_provider_unavailable" and failure.value.retryable


async def test_es256_and_single_client_audience_list(local_provider):
    from cryptography.hazmat.primitives.asymmetric import ec

    rp, begin, changes, _calls = local_provider
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="synthetic-key", alg="ES256", use="sig")
    changes.update(
        key=key,
        algorithm="ES256",
        keys=[jwk],
        claims={"aud": ["local-client"], "azp": "local-client", "sub": "CaseSensitive.ID:42"},
    )
    rp = OidcRelyingParty(replace(rp.provider, algorithm="ES256"), transport=rp.transport)
    identity = await rp.complete(
        begin.transaction, state=begin.transaction.state, code="synthetic-code"
    )
    assert identity.subject == "CaseSensitive.ID:42"


async def test_reject_short_rsa_signing_key(local_provider):
    rp, begin, changes, _calls = local_provider
    key = rsa.generate_private_key(public_exponent=65537, key_size=1024)  # noqa: S505
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="synthetic-key", alg="RS256", use="sig")
    changes.update(key=key, keys=[jwk])
    with pytest.raises(OidcFailure, match="oidc_invalid_callback"):
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")


@pytest.mark.parametrize("keys", [{}, {"keys": None}, {"keys": []}])
async def test_invalid_jwks(local_provider, keys):
    rp, begin, _changes, _calls = local_provider
    original = rp.transport

    async def respond(request):
        if request.url.path == "/jwks":
            return httpx.Response(200, json=keys)
        return await original.handle_async_request(request)

    rp = OidcRelyingParty(rp.provider, transport=httpx.MockTransport(respond))
    with pytest.raises(OidcFailure, match="oidc_invalid_callback"):
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")


async def test_provider_disabled_between_begin_and_complete(local_provider):
    rp, begin, _changes, calls = local_provider
    rp = OidcRelyingParty(replace(rp.provider, approved=False), transport=rp.transport)
    with pytest.raises(OidcFailure, match="oidc_not_configured"):
        await rp.complete(begin.transaction, state=begin.transaction.state, code="synthetic-code")
    assert not calls
