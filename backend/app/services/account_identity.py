"""One-use OAuth transactions and identity links for the existing local account."""

import hmac
import json
import re
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote, urlsplit

from argon2 import extract_parameters
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as insert_pg
from sqlalchemy.dialects.sqlite import insert as insert_sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import FieldCipher
from app.core.errors import (
    ConflictError,
    EmailNotVerifiedError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    WrongPasswordError,
)
from app.core.security import TokenService, hash_token, verify_password_async
from app.core.timeutil import as_aware
from app.db.identity_scope import identity_scope
from app.models import ExternalIdentity, OAuthIntent, User
from app.models.enums import UserRole
from app.repositories.audit import AuditRepository
from app.services.auth import AuthService, MfaChallenge, TokenPair
from app.services.profile_import_batch import ProviderGrantService

INTENT_TTL = timedelta(minutes=5)


class IdentityNotFound(NotFoundError):
    code = "external_identity_not_found"


class IdentityConflict(ConflictError):
    code = "external_identity_conflict"


class InvalidIdentityIntent(UnauthorizedError):
    code = "invalid_identity_intent"


class OwnershipRequired(ForbiddenError):
    code = "account_ownership_required"


class LastLoginMethod(ConflictError):
    code = "last_login_method"


@dataclass(frozen=True)
class IntentBinding:
    actor_id: uuid.UUID | None
    browser_binding: str = field(repr=False)
    provider: str
    purpose: str


@dataclass(frozen=True)
class OAuthIntentInput:
    transaction: dict = field(repr=False)
    completion_token: str = field(repr=False)
    next_path: str
    provider: str
    issuer: str


@dataclass(frozen=True, repr=False)
class VerifiedIdentityClaims:
    """Construct only from the transport's verified issuer and subject."""

    issuer: str
    subject: str


@dataclass(frozen=True)
class IdentityView:
    identity_id: uuid.UUID
    provider: str
    linked_at: datetime


@dataclass(frozen=True)
class IdentityLoginResult:
    user_id: uuid.UUID
    role: UserRole
    next_path: str
    result: TokenPair | MfaChallenge = field(repr=False)


def _local_next(path: str | None) -> str:
    if path is None:
        return "/"
    if len(path) > 2048:
        raise InvalidIdentityIntent()
    decoded = path
    for _ in range(4):
        if (
            not decoded.startswith("/")
            or decoded.startswith("//")
            or "\\" in decoded
            or any(ord(char) < 32 or ord(char) == 127 for char in decoded)
        ):
            raise InvalidIdentityIntent()
        next_decoding = unquote(decoded)
        if next_decoding == decoded:
            return path
        decoded = next_decoding
    raise InvalidIdentityIntent()


def _valid_issuer(issuer: str) -> bool:
    if not issuer.isascii() or not re.fullmatch(r"[!-~]{1,512}", issuer) or "\\" in issuer:
        return False
    try:
        parsed = urlsplit(issuer)
        return (
            parsed.scheme == "https"
            and parsed.hostname is not None
            and parsed.username is None
            and not parsed.query
            and not parsed.fragment
            and parsed.port != 0
        )
    except ValueError:
        return False


def _owner_stamp(user: User) -> str:
    return hash_token(
        json.dumps(
            [
                user.password_hash,
                user.role,
                user.email_verified,
                user.totp_enabled,
                user.totp_secret_enc,
            ]
        )
    )


def _password_login_works(user: User) -> bool:
    if not user.email_verified:
        return False
    try:
        extract_parameters(user.password_hash)
    except ValueError:
        return False
    return True


class AccountIdentityService:
    def __init__(self, session: AsyncSession, tokens: TokenService, cipher: FieldCipher) -> None:
        self.session = session
        self.auth = AuthService(session, tokens, cipher)
        self.cipher = cipher
        self.audit = AuditRepository(session)

    async def create_intent(
        self,
        *,
        binding: IntentBinding,
        issuer: str,
        state: str,
        next_path: str | None,
        transaction: dict,
        password: str | None = None,
    ) -> uuid.UUID:
        if not (
            binding.purpose in {"login", "link"}
            and (binding.actor_id is not None) == (binding.purpose == "link")
            and re.fullmatch(r"[a-z0-9_]{1,32}", binding.provider)
            and 16 <= len(binding.browser_binding) <= 512
            and 16 <= len(state) <= 512
            and _valid_issuer(issuer)
        ):
            raise InvalidIdentityIntent()
        safe_next = _local_next(next_path)
        owner_stamp = None
        if binding.actor_id is not None:
            user = await self._user(binding.actor_id)
            if password is None:
                raise OwnershipRequired()
            if not await verify_password_async(user.password_hash, password):
                raise WrongPasswordError()
            if user.role == UserRole.ADMIN and not user.totp_enabled:
                raise OwnershipRequired()
            owner_stamp = _owner_stamp(user)
        intent = OAuthIntent(
            id=uuid.uuid4(),
            actor_id=binding.actor_id,
            provider=binding.provider,
            purpose=binding.purpose,
            issuer=issuer,
            browser_hash=hash_token(binding.browser_binding),
            state_hash=hash_token(state),
            next_path=safe_next,
            owner_stamp=owner_stamp,
            expires_at=datetime.now(UTC) + INTENT_TTL,
        )
        intent.transaction_enc = self.cipher.encrypt(
            json.dumps(transaction, allow_nan=False), self._context(intent.id)
        )
        async with self._intent_scope(intent.id, binding.browser_binding):
            self.session.add(intent)
            await self.session.flush()
        return intent.id

    async def consume_intent(
        self,
        intent_id: uuid.UUID,
        *,
        actor_id: uuid.UUID | None,
        browser_binding: str,
        purpose: str,
        state: str,
    ) -> OAuthIntentInput:
        """Consume before transport I/O. Commit even if the provider later rejects the callback."""
        async with self._intent_scope(intent_id, browser_binding):
            intent = await self._intent(intent_id, actor_id, browser_binding, purpose)
            if (
                intent.consumed_at is not None
                or not hmac.compare_digest(intent.state_hash, hash_token(state))
                or intent.transaction_enc is None
            ):
                raise InvalidIdentityIntent()
            transaction = self.cipher.decrypt(intent.transaction_enc, self._context(intent.id))
            completion_token = secrets.token_urlsafe(32)
            intent.completion_hash = hash_token(completion_token)
            intent.consumed_at = datetime.now(UTC)
            intent.transaction_enc = None
            await self.session.flush()
        return OAuthIntentInput(
            json.loads(transaction),
            completion_token,
            intent.next_path,
            intent.provider,
            intent.issuer,
        )

    async def complete_login(
        self,
        intent_id: uuid.UUID,
        *,
        binding: IntentBinding,
        completion_token: str,
        claims: VerifiedIdentityClaims,
    ) -> IdentityLoginResult:
        intent = await self._complete_intent(intent_id, binding, completion_token, claims, "login")
        identity = await self._verified_lookup(claims)
        if identity is None or identity.provider != binding.provider:
            raise IdentityNotFound()
        user = await self._user(identity.user_id)
        linked = await self._verified_lookup(claims)
        if linked is None or linked.id != identity.id:
            raise IdentityNotFound()
        await self.audit.record("identity.login", user.id, "external_identity", linked.id)
        result = await self.auth.login_verified_user(user)
        return IdentityLoginResult(user.id, user.role, intent.next_path, result)

    async def complete_link(
        self,
        intent_id: uuid.UUID,
        *,
        binding: IntentBinding,
        completion_token: str,
        claims: VerifiedIdentityClaims,
    ) -> uuid.UUID:
        intent = await self._complete_intent(intent_id, binding, completion_token, claims, "link")
        user = await self._user(intent.actor_id)
        if intent.owner_stamp != _owner_stamp(user):
            raise OwnershipRequired()
        identity = await self._lookup(claims)
        if identity is None:
            insert = (
                insert_pg if self.session.get_bind().dialect.name == "postgresql" else insert_sqlite
            )
            inserted_id = await self.session.scalar(
                insert(ExternalIdentity)
                .values(
                    user_id=user.id,
                    provider=binding.provider,
                    issuer=claims.issuer,
                    subject=claims.subject,
                )
                .on_conflict_do_nothing(index_elements=["issuer", "subject"])
                .returning(ExternalIdentity.id)
            )
            if inserted_id is None:
                raise IdentityConflict()
            await self.audit.record("identity.linked", user.id, "external_identity", inserted_id)
            await self.session.flush()
            return inserted_id
        if identity.user_id != user.id or identity.provider != binding.provider:
            raise IdentityConflict()
        await self.session.flush()
        return identity.id

    async def list_identities(self, actor_id: uuid.UUID) -> tuple[IdentityView, ...]:
        rows = await self.session.scalars(
            select(ExternalIdentity)
            .where(ExternalIdentity.user_id == actor_id)
            .order_by(ExternalIdentity.linked_at, ExternalIdentity.id)
        )
        return tuple(IdentityView(row.id, row.provider, row.linked_at) for row in rows)

    async def unlink(
        self,
        actor_id: uuid.UUID,
        identity_id: uuid.UUID,
        *,
        password: str | None = None,
    ) -> None:
        user = await self._user(actor_id)
        identity = await self.session.scalar(
            select(ExternalIdentity).where(
                ExternalIdentity.id == identity_id,
                ExternalIdentity.user_id == actor_id,
            )
        )
        if identity is None:
            raise IdentityNotFound()
        password_works = _password_login_works(user)
        if not password_works and not await self.session.scalar(
            select(ExternalIdentity.id)
            .where(
                ExternalIdentity.user_id == actor_id,
                ExternalIdentity.id != identity.id,
            )
            .limit(1)
        ):
            raise LastLoginMethod()
        if password is not None and not await verify_password_async(user.password_hash, password):
            raise WrongPasswordError()
        await ProviderGrantService(self.session).revoke_for_identity(actor_id, identity.id)
        await self.audit.record("identity.unlinked", actor_id, "external_identity", identity.id)
        await self.session.delete(identity)
        await self.session.flush()

    async def _user(self, actor_id: uuid.UUID) -> User:
        user = await self.session.scalar(
            select(User)
            .where(User.id == actor_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if user is None or not user.is_active:
            raise OwnershipRequired()
        if not user.email_verified:
            raise EmailNotVerifiedError()
        return user

    async def _lookup(self, claims: VerifiedIdentityClaims) -> ExternalIdentity | None:
        return await self.session.scalar(
            select(ExternalIdentity)
            .where(
                ExternalIdentity.issuer == claims.issuer,
                ExternalIdentity.subject == claims.subject,
            )
            .execution_options(populate_existing=True)
        )

    async def _verified_lookup(self, claims: VerifiedIdentityClaims) -> ExternalIdentity | None:
        async with identity_scope(self.session, issuer=claims.issuer, subject=claims.subject):
            return await self._lookup(claims)

    def _intent_scope(self, intent_id: uuid.UUID, browser_binding: str):
        return identity_scope(
            self.session,
            intent_id=str(intent_id),
            browser_hash=hash_token(browser_binding),
        )

    async def _intent(
        self,
        intent_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        browser_binding: str,
        purpose: str,
        *,
        provider: str | None = None,
    ) -> OAuthIntent:
        statement = select(OAuthIntent).where(
            OAuthIntent.id == intent_id,
            OAuthIntent.actor_id == actor_id,
            OAuthIntent.purpose == purpose,
        )
        if provider is not None:
            statement = statement.where(OAuthIntent.provider == provider)
        intent = await self.session.scalar(
            statement.with_for_update().execution_options(populate_existing=True)
        )
        if (
            intent is None
            or as_aware(intent.expires_at) <= datetime.now(UTC)
            or not hmac.compare_digest(intent.browser_hash, hash_token(browser_binding))
        ):
            raise InvalidIdentityIntent()
        return intent

    async def _complete_intent(
        self,
        intent_id: uuid.UUID,
        binding: IntentBinding,
        token: str,
        claims: VerifiedIdentityClaims,
        purpose: str,
    ) -> OAuthIntent:
        if (
            binding.purpose != purpose
            or not isinstance(claims, VerifiedIdentityClaims)
            or not re.fullmatch(r"[!-~]{1,255}", claims.subject)
        ):
            raise InvalidIdentityIntent()
        async with self._intent_scope(intent_id, binding.browser_binding):
            intent = await self._intent(
                intent_id,
                binding.actor_id,
                binding.browser_binding,
                binding.purpose,
                provider=binding.provider,
            )
            if (
                intent.consumed_at is None
                or intent.completed_at is not None
                or intent.completion_hash is None
                or not hmac.compare_digest(intent.completion_hash, hash_token(token))
                or intent.issuer != claims.issuer
            ):
                raise InvalidIdentityIntent()
            intent.completed_at = datetime.now(UTC)
            intent.completion_hash = None
            await self.session.flush()
        return intent

    @staticmethod
    def _context(intent_id: uuid.UUID) -> bytes:
        return f"oauth_intent.transaction:{intent_id}".encode()
