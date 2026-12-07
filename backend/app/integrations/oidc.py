"""Authorization-code OIDC RP using pinned httpx/PyJWT, with no identity persistence.

Only operator-configured endpoints are used; token-supplied jku/x5u are never fetched.
HTTP must bind and atomically consume the server transaction before complete(), then
pass (issuer, subject) to identity storage. Email is never an identity/linking key.
Reference: OpenID Connect Core 1.0 section 3.1.3.7; PyJWT 2.15.1 API.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import math
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import quote_plus, urlencode, urlsplit

import httpx
import jwt


class OidcFailure(Exception):
    def __init__(self, code: str, *, retryable: bool = False) -> None:
        self.code = code
        self.retryable = retryable
        super().__init__(code)


def _validate_url(value: str, allow_local_http: bool) -> None:
    parsed = urlsplit(value)
    local_http = (
        allow_local_http
        and parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    )
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or "?" in value
        or "#" in value
        or (parsed.scheme != "https" and not local_http)
    ):
        raise ValueError("OIDC requires fixed HTTPS URLs (explicit loopback only for tests)")


@dataclass(frozen=True)
class OidcProvider:
    issuer: str
    client_id: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    redirect_uri: str
    client_secret: str | None = field(default=None, repr=False)
    approved: bool = False
    allow_local_http: bool = False
    algorithm: str = "RS256"

    def __post_init__(self):
        for name in (
            "issuer",
            "authorization_endpoint",
            "token_endpoint",
            "jwks_uri",
            "redirect_uri",
        ):
            _validate_url(getattr(self, name), self.allow_local_http)
        if not self.client_id or self.algorithm not in {"RS256", "ES256"}:
            raise ValueError("Unsupported OIDC configuration")


@dataclass
class OidcTransaction:
    issuer: str
    client_id: str
    redirect_uri: str
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    code_verifier: str = field(repr=False)
    expires_at: float
    consumed: bool = False


@dataclass(frozen=True)
class OidcBegin:
    authorization_url: str = field(repr=False)
    transaction: OidcTransaction = field(repr=False)


@dataclass(frozen=True)
class OidcIdentity:
    issuer: str
    subject: str


class OidcRelyingParty:
    def __init__(
        self,
        provider: OidcProvider,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.provider = provider
        self.transport = transport

    def begin(self) -> OidcBegin:
        if not self.provider.approved:
            raise OidcFailure("oidc_not_configured")
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        transaction = OidcTransaction(
            self.provider.issuer,
            self.provider.client_id,
            self.provider.redirect_uri,
            state,
            nonce,
            verifier,
            time.time() + 600,
        )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.provider.client_id,
                "redirect_uri": self.provider.redirect_uri,
                "scope": "openid",
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge.rstrip(b"=").decode(),
                "code_challenge_method": "S256",
            }
        )
        return OidcBegin(f"{self.provider.authorization_endpoint}?{query}", transaction)

    async def _json(self, client: httpx.AsyncClient, method: str, url: str, **kwargs) -> dict:
        try:
            async with client.stream(method, url, **kwargs) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    raise OidcFailure("oidc_provider_unavailable", retryable=True)
                if response.status_code != 200:
                    raise OidcFailure("oidc_invalid_callback")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 1024 * 1024:
                        raise OidcFailure("oidc_invalid_callback")
                result = json.loads(body)
                if not isinstance(result, dict):
                    raise ValueError("Invalid provider response")
                return result
        except httpx.HTTPError:
            raise OidcFailure("oidc_provider_unavailable", retryable=True) from None
        except (ValueError, UnicodeError):
            raise OidcFailure("oidc_invalid_callback") from None

    async def complete(
        self,
        transaction: OidcTransaction,
        *,
        state: str,
        code: str | None = None,
        error: str | None = None,
    ) -> OidcIdentity:
        try:
            async with asyncio.timeout(30):
                return await self._complete(transaction, state=state, code=code, error=error)
        except TimeoutError:
            raise OidcFailure("oidc_provider_unavailable", retryable=True) from None

    async def _complete(
        self,
        transaction: OidcTransaction,
        *,
        state: str,
        code: str | None,
        error: str | None,
    ) -> OidcIdentity:
        if not self.provider.approved:
            raise OidcFailure("oidc_not_configured")
        if (
            transaction.consumed
            or transaction.expires_at <= time.time()
            or transaction.issuer != self.provider.issuer
            or transaction.client_id != self.provider.client_id
            or transaction.redirect_uri != self.provider.redirect_uri
            or not isinstance(state, str)
            or not state
            or not hmac.compare_digest(state.encode(), transaction.state.encode())
        ):
            raise OidcFailure("oidc_invalid_callback")
        # Also protect standalone/in-process callers. Durable one-use is the Data contract.
        transaction.consumed = True
        if error:
            if code:
                raise OidcFailure("oidc_invalid_callback")
            if error == "access_denied":
                raise OidcFailure("oidc_access_denied")
            if error in {"temporarily_unavailable", "server_error"}:
                raise OidcFailure("oidc_provider_unavailable", retryable=True)
            raise OidcFailure("oidc_invalid_callback")
        if not code or not transaction.nonce or not transaction.code_verifier:
            raise OidcFailure("oidc_invalid_callback")
        async with httpx.AsyncClient(
            transport=self.transport,
            timeout=10,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            token = await self._json(
                client,
                "POST",
                self.provider.token_endpoint,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.provider.redirect_uri,
                    "client_id": self.provider.client_id,
                    "code_verifier": transaction.code_verifier,
                },
                auth=(
                    httpx.BasicAuth(
                        quote_plus(self.provider.client_id),
                        quote_plus(self.provider.client_secret),
                    )
                    if self.provider.client_secret is not None
                    else None
                ),
            )
            id_token = token.get("id_token")
            if not isinstance(id_token, str) or len(id_token) > 16384:
                raise OidcFailure("oidc_invalid_callback")
            keys = await self._json(client, "GET", self.provider.jwks_uri)
        try:
            header = jwt.get_unverified_header(id_token)
            if header.get("alg") != self.provider.algorithm or header.get("crit"):
                raise ValueError("Unsupported ID token header")
            kid = header.get("kid")
            if not isinstance(kid, str) or not kid:
                raise ValueError("Missing signing key")
            jwks = keys.get("keys")
            if not isinstance(jwks, list):
                raise ValueError("Invalid signing keys")
            candidates = [
                key
                for key in jwks
                if isinstance(key, dict)
                and key.get("kid") == kid
                and key.get("use", "sig") == "sig"
                and key.get("alg", self.provider.algorithm) == self.provider.algorithm
                and "verify" in key.get("key_ops", ["verify"])
            ]
            if len(candidates) != 1:
                raise ValueError("Unknown or ambiguous signing key")
            key = jwt.PyJWK.from_dict(candidates[0], algorithm=self.provider.algorithm)
            claims = jwt.decode(
                id_token,
                key.key,
                algorithms=[self.provider.algorithm],
                issuer=self.provider.issuer,
                audience=self.provider.client_id,
                options={
                    "require": ["iss", "sub", "aud", "exp", "iat", "nonce"],
                    "enforce_minimum_key_length": True,
                },
            )
            if any(
                type(claims[name]) not in (int, float) or not math.isfinite(claims[name])
                for name in ("exp", "iat")
            ):
                raise ValueError("Invalid timestamps")
            subject, nonce = claims["sub"], claims["nonce"]
            if (
                not isinstance(subject, str)
                or not subject
                or len(subject) > 255
                or not subject.isascii()
                or "\x00" in subject
                or not isinstance(nonce, str)
                or not hmac.compare_digest(nonce.encode(), transaction.nonce.encode())
            ):
                raise ValueError("Invalid subject or nonce")
            audience, azp = claims["aud"], claims.get("azp")
            if audience not in (self.provider.client_id, [self.provider.client_id]):
                raise ValueError("Untrusted additional audience")
            if azp is not None and azp != self.provider.client_id:
                raise ValueError("Invalid authorized party")
            return OidcIdentity(self.provider.issuer, subject)
        except (jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError):
            raise OidcFailure("oidc_invalid_callback") from None
