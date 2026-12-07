"""Transactional data access for IT Match client API keys."""

import re
import secrets
import uuid
from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256

from sqlalchemy import Select, and_, delete, func, select, text, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.db.session import RLS_KEY, set_rls_context
from app.models.application import Application
from app.models.candidate import CandidateProfile
from app.models.client_api import (
    ClientApiDailyUsage,
    ClientApiEntitlement,
    ClientApiKey,
    ClientApiReadReceipt,
    ClientApiScope,
)
from app.models.commercial import BillingScope, CommercialSubject, CommercialSubscription
from app.models.company import CompanyMember, EmployerCompany
from app.models.enums import CompanyStatus, MemberRole, UserRole
from app.models.user import User
from app.models.vacancy import Vacancy
from app.repositories.audit import AuditRepository
from app.services.access import Principal
from app.services.commercial import (
    _billing_runtime,
    _key,
    _Scope,
    _scope_lock,
    _subject,
    _test_billing_enabled,
)


class ClientApiError(Exception):
    """The HTTP layer owns public error mappings."""


class InvalidApiKey(ClientApiError):
    pass


class ClientApiForbidden(ClientApiError):
    pass


class ClientApiNotFound(ClientApiError):
    pass


class ClientApiQuotaExceeded(ClientApiError):
    def __init__(self, resets_at: datetime) -> None:
        super().__init__("client API quota exhausted")
        self.resets_at = resets_at


class ClientApiUnavailable(ClientApiError):
    pass


@dataclass(frozen=True)
class ClientApiPolicy:
    daily_limit: int
    key_ttl: timedelta
    company_manager_roles: frozenset[MemberRole]
    company_reader_roles: frozenset[MemberRole]

    def __post_init__(self) -> None:
        if not 0 < self.daily_limit < 2**31 or self.key_ttl <= timedelta(0):
            raise ValueError("invalid client API policy")


@dataclass(frozen=True)
class ApiKeyInfo:
    id: uuid.UUID
    scopes: tuple[ClientApiScope, ...]
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class IssuedApiKey:
    key: ApiKeyInfo
    secret: str = field(repr=False)


@dataclass(frozen=True)
class ClientApiRead:
    items: tuple[Mapping[str, object], ...]
    total: int
    remaining: int
    resets_at: datetime


@dataclass(frozen=True)
class ClientApiEntitlementEvent:
    scope: BillingScope
    owner_id: uuid.UUID
    version: int
    valid_until: datetime | None


@dataclass(frozen=True)
class _Actor:
    id: uuid.UUID
    membership_id: uuid.UUID | None = None
    company_status: CompanyStatus | None = None


_SCOPES = {
    BillingScope.CANDIDATE_ACCOUNT: frozenset(
        (ClientApiScope.CANDIDATE_PROFILE, ClientApiScope.CANDIDATE_APPLICATIONS)
    ),
    BillingScope.COMPANY_ORG: frozenset(
        (ClientApiScope.COMPANY_VACANCIES, ClientApiScope.COMPANY_APPLICATIONS)
    ),
}
_SECRET_FORMAT = re.compile(r"([0-9a-f]{32})\.[A-Za-z0-9_-]{43}")
_SET_CONTEXT = text(
    "SELECT set_config('app.client_api_key_id', :key_id, true), "
    "set_config('app.client_api_subject_id', :subject_id, true), "
    "set_config('app.client_api_operation', :operation, true), "
    "set_config('app.client_api_owner_id', :owner_id, true)"
)


@asynccontextmanager
async def _transaction(session: AsyncSession) -> AsyncIterator[None]:
    previous = session.info.get(RLS_KEY)
    try:
        if session.get_bind().dialect.name != "postgresql":
            raise ClientApiUnavailable("client API requires PostgreSQL")
        yield
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise ClientApiUnavailable("client API data unavailable") from None
    except BaseException:
        await session.rollback()
        raise
    finally:
        if previous is None:
            session.info.pop(RLS_KEY, None)
        else:
            session.info[RLS_KEY] = previous


async def _context(
    session: AsyncSession,
    *,
    key_id: uuid.UUID | None = None,
    subject_id: uuid.UUID | None = None,
    operation: ClientApiScope | None = None,
    owner_id: uuid.UUID | None = None,
) -> None:
    await session.execute(
        _SET_CONTEXT,
        {
            "key_id": str(key_id or ""),
            "subject_id": str(subject_id or ""),
            "operation": str(operation.value) if operation is not None else "",
            "owner_id": str(owner_id or ""),
        },
    )


async def _database_time(session: AsyncSession) -> datetime:
    return await session.scalar(select(func.clock_timestamp()))


def _management_scope(principal: Principal, owner_id: uuid.UUID) -> _Scope:
    if principal.role == UserRole.CANDIDATE and principal.user_id == owner_id:
        return _Scope(BillingScope.CANDIDATE_ACCOUNT, owner_id)
    if principal.role == UserRole.EMPLOYER and principal.company_id == owner_id:
        return _Scope(BillingScope.COMPANY_ORG, owner_id)
    raise ClientApiForbidden("client API owner is unavailable")


async def _actor(
    session: AsyncSession,
    owner: _Scope,
    actor_id: uuid.UUID | None,
    company_roles: frozenset[MemberRole],
) -> _Actor:
    if actor_id is None:
        raise ClientApiForbidden("client API actor is unavailable")
    expected_role = (
        UserRole.CANDIDATE if owner.kind == BillingScope.CANDIDATE_ACCOUNT else UserRole.EMPLOYER
    )
    user_id = await session.scalar(
        select(User.id)
        .where(User.id == actor_id, User.is_active, User.role == expected_role)
        .with_for_update(read=True)
    )
    if user_id is None:
        raise ClientApiForbidden("client API actor is unavailable")
    if expected_role == UserRole.CANDIDATE:
        if owner.id != actor_id:
            raise ClientApiForbidden("client API owner is unavailable")
        return _Actor(actor_id)

    status = await session.scalar(
        select(EmployerCompany.status)
        .where(EmployerCompany.id == owner.id)
        .with_for_update(read=True)
    )
    membership_id = await session.scalar(
        select(CompanyMember.id)
        .where(
            CompanyMember.company_id == owner.id,
            CompanyMember.user_id == actor_id,
            CompanyMember.role.in_(company_roles),
        )
        .with_for_update(read=True)
    )
    if status is None or membership_id is None:
        raise ClientApiForbidden("client API membership is unavailable")
    return _Actor(actor_id, membership_id, status)


async def _active_entitlement(session: AsyncSession, subject_id: uuid.UUID, now: datetime) -> int:
    generation = await session.scalar(
        select(ClientApiEntitlement.generation)
        .join(CommercialSubscription, CommercialSubscription.subject_id == subject_id)
        .where(
            ClientApiEntitlement.subject_id == subject_id,
            ClientApiEntitlement.billing_transition_id == CommercialSubscription.transition_id,
            ClientApiEntitlement.valid_until > now,
            CommercialSubscription.period_end > now,
        )
    )
    if generation is None:
        raise ClientApiForbidden("client API entitlement is unavailable")
    return generation


def _key_info(row: ClientApiKey) -> ApiKeyInfo:
    return ApiKeyInfo(
        row.id,
        tuple(scope for scope in ClientApiScope if row.scopes & scope.value),
        row.created_at,
        row.expires_at,
        row.revoked_at,
    )


def _projection(owner: _Scope, operation: ClientApiScope) -> Select:
    profile = CandidateProfile
    application = Application
    vacancy = Vacancy
    if operation == ClientApiScope.CANDIDATE_PROFILE:
        return select(profile.id, profile.version, profile.search_status).where(
            profile.user_id == owner.id
        )
    if operation == ClientApiScope.COMPANY_VACANCIES:
        return select(
            vacancy.id, vacancy.title, vacancy.status, vacancy.created_at, vacancy.updated_at
        ).where(vacancy.company_id == owner.id, vacancy.is_itmatch_native.is_(True))

    applications = (
        select(
            application.id,
            application.direction,
            application.status,
            application.created_at,
            application.updated_at,
            vacancy.id.label("vacancy_id"),
        )
        .outerjoin(
            vacancy,
            and_(
                vacancy.id == application.vacancy_id,
                vacancy.company_id == application.company_id,
                vacancy.is_itmatch_native.is_(True),
            ),
        )
        .where(application.is_itmatch_native.is_(True))
    )
    if operation == ClientApiScope.COMPANY_APPLICATIONS:
        return applications.where(application.company_id == owner.id)
    return applications.join(profile, profile.id == application.profile_id).where(
        profile.user_id == owner.id
    )


async def _read_page(
    session: AsyncSession,
    owner: _Scope,
    scope: ClientApiScope,
    resource_id: uuid.UUID | None,
    limit: int,
    offset: int,
) -> tuple[tuple[Mapping[str, object], ...], int]:
    matching = _projection(owner, scope).cte()
    filtered = select(matching)
    if resource_id is not None:
        filtered = filtered.where(matching.c.id == resource_id)
    rows = filtered.cte()
    total = select(func.count().label("total")).select_from(rows).subquery()
    page = select(rows).order_by(rows.c.id).limit(limit).offset(offset).subquery()
    result = await session.execute(
        select(total.c.total, *page.c)
        .select_from(total.outerjoin(page, true()))
        .order_by(page.c.id)
    )
    first, *other = result.mappings().all()
    if resource_id is not None and first["total"] == 0:
        raise ClientApiNotFound("client API resource is unavailable")
    items = tuple(
        {column.key: row[column.key] for column in page.c} for row in (first, *other) if row["id"]
    )
    return items, first["total"]


class ClientApiService:
    def __init__(self, session: AsyncSession, *, policy: ClientApiPolicy) -> None:
        self.session = session
        self.policy = policy
        self.audit = AuditRepository(session)

    async def _manage(
        self, principal: Principal, owner_id: uuid.UUID
    ) -> tuple[_Scope, _Actor, CommercialSubject | None]:
        owner = _management_scope(principal, owner_id)
        await _scope_lock(self.session, owner)
        actor = await _actor(
            self.session, owner, principal.user_id, self.policy.company_manager_roles
        )
        await set_rls_context(self.session, actor.id, principal.role)
        subject = await _subject(self.session, owner)
        if subject is not None:
            await _context(self.session, subject_id=subject.id)
            await self.session.execute(
                delete(ClientApiReadReceipt).where(
                    ClientApiReadReceipt.subject_id == subject.id,
                    ClientApiReadReceipt.expires_at <= func.clock_timestamp(),
                )
            )
        return owner, actor, subject

    async def issue(
        self, principal: Principal, *, owner_id: uuid.UUID, scopes: Collection[ClientApiScope]
    ) -> IssuedApiKey:
        async with _transaction(self.session):
            owner, actor, subject = await self._manage(principal, owner_id)
            if (
                not scopes
                or any(not isinstance(scope, ClientApiScope) for scope in scopes)
                or not _SCOPES[owner.kind].issuperset(scopes)
            ):
                raise ClientApiForbidden("client API scope is unavailable")
            if subject is None or actor.company_status not in (None, CompanyStatus.APPROVED):
                raise ClientApiForbidden("client API entitlement is unavailable")
            now = await _database_time(self.session)
            generation = await _active_entitlement(self.session, subject.id, now)
            key_id = uuid.uuid4()
            secret = f"{key_id.hex}.{secrets.token_urlsafe(32)}"
            row = ClientApiKey(
                id=key_id,
                subject_id=subject.id,
                actor_id=actor.id,
                membership_id=actor.membership_id,
                secret_hash=sha256(secret.encode("ascii")).hexdigest(),
                scopes=sum(scope.value for scope in set(scopes)),
                grant_generation=generation,
                created_at=now,
                expires_at=now + self.policy.key_ttl,
            )
            self.session.add(row)
            await self.audit.record("client_api.key_issued", actor.id, "client_api_key", key_id)
            result = IssuedApiKey(_key_info(row), secret)
        return result

    async def list_keys(
        self, principal: Principal, *, owner_id: uuid.UUID
    ) -> tuple[ApiKeyInfo, ...]:
        async with _transaction(self.session):
            _, _, subject = await self._manage(principal, owner_id)
            if subject is None:
                return ()
            rows = await self.session.scalars(
                select(ClientApiKey)
                .where(ClientApiKey.subject_id == subject.id)
                .order_by(ClientApiKey.created_at.desc(), ClientApiKey.id)
            )
            return tuple(_key_info(row) for row in rows)

    async def revoke(self, principal: Principal, *, owner_id: uuid.UUID, key_id: uuid.UUID) -> None:
        async with _transaction(self.session):
            _, actor, subject = await self._manage(principal, owner_id)
            row = None
            if subject is not None:
                row = await self.session.scalar(
                    select(ClientApiKey)
                    .where(ClientApiKey.subject_id == subject.id, ClientApiKey.id == key_id)
                    .execution_options(populate_existing=True)
                    .with_for_update()
                )
            if row is None:
                raise ClientApiNotFound("client API key is unavailable")
            if row.revoked_at is None:
                row.revoked_at = await _database_time(self.session)
                await self.session.flush()
                await self.session.execute(
                    delete(ClientApiReadReceipt).where(ClientApiReadReceipt.key_id == row.id)
                )
                await self.audit.record(
                    "client_api.key_revoked", actor.id, "client_api_key", row.id
                )

    async def _lookup(self, key_id: uuid.UUID, *, lock: bool = False) -> ClientApiKey | None:
        statement = (
            select(ClientApiKey)
            .where(ClientApiKey.id == key_id)
            .options(undefer(ClientApiKey.secret_hash))
            .execution_options(populate_existing=True)
        )
        if lock:
            statement = statement.with_for_update(read=True)
        return await self.session.scalar(statement)

    async def read(
        self,
        secret: str,
        *,
        scope: ClientApiScope,
        resource_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
        request_id: uuid.UUID | None = None,
    ) -> ClientApiRead:
        async with _transaction(self.session):
            match = _SECRET_FORMAT.fullmatch(secret) if isinstance(secret, str) else None
            if match is None:
                raise InvalidApiKey("invalid client API key")
            key_id = uuid.UUID(hex=match[1])
            digest = sha256(secret.encode("ascii")).hexdigest()
            await set_rls_context(self.session, None, "client_api_lookup")
            await _context(self.session, key_id=key_id)
            key = await self._lookup(key_id)
            if (
                key is None
                or not secrets.compare_digest(key.secret_hash, digest)
                or key.revoked_at is not None
            ):
                raise InvalidApiKey("invalid client API key")
            async with _billing_runtime(self.session, None):
                subject = await self.session.get(CommercialSubject, key.subject_id)
            if subject is None:
                raise InvalidApiKey("invalid client API key")
            owner = _key(subject)
            await _scope_lock(self.session, owner)
            actor = await _actor(
                self.session, owner, key.actor_id, self.policy.company_reader_roles
            )
            bound = (key.subject_id, key.actor_id, key.membership_id)
            key = await self._lookup(key_id, lock=True)
            now = await _database_time(self.session)
            if (
                key is None
                or not secrets.compare_digest(key.secret_hash, digest)
                or bound != (key.subject_id, key.actor_id, key.membership_id)
                or key.revoked_at is not None
                or key.expires_at <= now
            ):
                raise InvalidApiKey("invalid client API key")
            if (
                actor.membership_id != key.membership_id
                or actor.company_status not in (None, CompanyStatus.APPROVED)
                or not isinstance(scope, ClientApiScope)
                or scope not in _SCOPES[owner.kind]
                or not key.scopes & scope.value
                or not 1 <= limit <= 100
                or not 0 <= offset < 2**63
                or (request_id is not None and not isinstance(request_id, uuid.UUID))
            ):
                raise ClientApiForbidden("client API operation is unavailable")
            role = UserRole.CANDIDATE if actor.membership_id is None else UserRole.EMPLOYER
            await set_rls_context(self.session, actor.id, role)
            await _context(
                self.session,
                key_id=key_id,
                subject_id=subject.id,
                operation=scope,
                owner_id=owner.id,
            )
            generation = await _active_entitlement(self.session, subject.id, now)
            if key.grant_generation != generation:
                raise ClientApiForbidden("client API entitlement is unavailable")

            receipt = None
            if request_id is not None:
                receipt = await self.session.get(
                    ClientApiReadReceipt, (key_id, request_id), populate_existing=True
                )
            if receipt is not None and (
                receipt.scope,
                receipt.resource_id,
                receipt.page_limit,
                receipt.page_offset,
            ) != (scope.value, resource_id, limit, offset):
                raise ClientApiForbidden("client API request identity was reused")

            items, total = await _read_page(self.session, owner, scope, resource_id, limit, offset)
            if receipt is not None:
                return ClientApiRead(items, total, receipt.remaining, receipt.resets_at)

            day = now.astimezone(UTC).date()
            resets_at = datetime.combine(day + timedelta(days=1), time.min, tzinfo=UTC)
            used = await self._consume(subject.id, day, resets_at)
            remaining = self.policy.daily_limit - used
            if request_id is not None:
                self.session.add(
                    ClientApiReadReceipt(
                        key_id=key_id,
                        request_id=request_id,
                        subject_id=subject.id,
                        scope=scope.value,
                        resource_id=resource_id,
                        page_limit=limit,
                        page_offset=offset,
                        remaining=remaining,
                        resets_at=resets_at,
                        expires_at=key.expires_at,
                    )
                )
            await self.audit.record(
                "client_api.read",
                actor.id,
                "client_api_key",
                key_id,
                {"scope": scope.name, "request_id": str(request_id or uuid.uuid4())},
            )
            result = ClientApiRead(items, total, remaining, resets_at)
        return result

    async def _consume(self, subject_id: uuid.UUID, day: date, resets_at: datetime) -> int:
        usage = ClientApiDailyUsage
        statement = insert(usage).values(subject_id=subject_id, day=day, used=1)
        used = await self.session.scalar(
            statement.on_conflict_do_update(
                index_elements=[usage.subject_id, usage.day],
                set_={"used": usage.used + 1},
                where=usage.used < self.policy.daily_limit,
            ).returning(usage.used)
        )
        if used is None:
            raise ClientApiQuotaExceeded(resets_at)
        return used


class TrustedClientApiBilling:
    """Apply versioned synthetic add-on transitions through the server-only B test adapter."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def apply_event(self, event: ClientApiEntitlementEvent) -> bool:
        async with _transaction(self.session):
            if not _test_billing_enabled():
                raise ClientApiUnavailable("local test billing is disabled")
            if self.session.info.get(RLS_KEY) not in (None, (None, "system")):
                raise ClientApiForbidden("client API billing requires a server session")
            if (
                not isinstance(event.scope, BillingScope)
                or not 0 < event.version < 2**63
                or (event.valid_until is not None and event.valid_until.utcoffset() is None)
            ):
                raise ClientApiForbidden("invalid client API billing transition")
            owner = _Scope(event.scope, event.owner_id)
            await _scope_lock(self.session, owner)
            async with _billing_runtime(self.session, None):
                subject = await _subject(self.session, owner)
                if subject is None:
                    raise ClientApiNotFound("commercial subject is unavailable")
                await _context(self.session, subject_id=subject.id)
                current = await self.session.get(
                    ClientApiEntitlement, subject.id, populate_existing=True
                )
                if current is not None and event.version <= current.version:
                    if (
                        event.version == current.version
                        and event.valid_until != current.valid_until
                    ):
                        raise ClientApiForbidden("client API billing version was reused")
                    return False
                now = await _database_time(self.session)
                subscription = await self.session.get(
                    CommercialSubscription, subject.id, populate_existing=True
                )
                transition_id = None
                if event.valid_until is not None:
                    if (
                        subscription is None
                        or subscription.period_end is None
                        or subscription.period_end <= now
                    ):
                        raise ClientApiForbidden("active commercial subscription is required")
                    transition_id = subscription.transition_id
                generation = event.version
                if (
                    current is not None
                    and transition_id is not None
                    and current.billing_transition_id == transition_id
                    and current.valid_until is not None
                    and current.valid_until > now
                    and event.valid_until > now
                ):
                    generation = current.generation
                values = {
                    "version": event.version,
                    "generation": generation,
                    "billing_transition_id": transition_id,
                    "valid_until": event.valid_until,
                }
                if current is None:
                    self.session.add(ClientApiEntitlement(subject_id=subject.id, **values))
                else:
                    for name, value in values.items():
                        setattr(current, name, value)
                await self.session.flush()
        return True
