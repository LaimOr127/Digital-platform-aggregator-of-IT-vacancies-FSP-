"""Versioned test checkouts and scoped rights projected from trusted transitions."""

import os
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
)
from app.core.timeutil import as_aware
from app.db.session import RLS_KEY, set_rls_context
from app.models import (
    CommercialCheckout,
    CommercialDelivery,
    CommercialPlanVersion,
    CommercialPrice,
    CommercialSubject,
    CommercialSubscription,
    CommercialTransition,
    CompanyMember,
    EmployerCompany,
    User,
)
from app.models.commercial import BillingEventKind, BillingScope, PlanCode
from app.models.enums import CompanyStatus, MemberRole, UserRole
from app.services.access import Action, Principal, policy
from app.services.recruiter_contacts import _lock_candidate

UNLIMITED_RECRUITER_CONTACTS = "unlimited_recruiter_contacts"
_CANDIDATE_RIGHTS = ("profile", "manual_applications", "company_replies", "recruiter_contacts")
_COMPANY_RIGHTS = ("vacancies", "applications", "interviews")


class SubscriptionStatus(StrEnum):
    FREE = "free"
    ACTIVE = "active"
    EXPIRED = "expired"


class CheckoutStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"


class BillingEventStatus(StrEnum):
    APPLIED = "applied"
    DUPLICATE = "duplicate"
    STALE = "stale"


@dataclass(frozen=True)
class CommercialConfig:
    version: int = 1
    candidate_plus_amount_minor: int = 100
    company_plus_amount_minor: int = 100
    price_version: int = 1

    def __post_init__(self) -> None:
        if not (0 < self.version < 2**31 and 0 < self.price_version < 2**31):
            raise ValueError("commercial versions must be positive integers")
        if not (
            0 < self.candidate_plus_amount_minor < 2**63
            and 0 < self.company_plus_amount_minor < 2**63
        ):
            raise ValueError("commercial prices must be positive minor units")

    @classmethod
    def from_environment(cls) -> "CommercialConfig":
        return cls(
            version=int(os.environ.get("ITMATCH_B_PLAN_VERSION", "1")),
            price_version=int(os.environ.get("ITMATCH_B_PRICE_VERSION", "1")),
            candidate_plus_amount_minor=int(
                os.environ.get("ITMATCH_B_CANDIDATE_PLUS_AMOUNT_MINOR", "100")
            ),
            company_plus_amount_minor=int(
                os.environ.get("ITMATCH_B_COMPANY_PLUS_AMOUNT_MINOR", "100")
            ),
        )


@dataclass(frozen=True)
class PlanVersionOut:
    scope: BillingScope
    plan: PlanCode
    version: int
    price_id: str | None
    amount_minor: int
    currency: str
    period_days: int | None
    rights: tuple[str, ...]


@dataclass(frozen=True)
class SubscriptionOut:
    scope: BillingScope
    scope_id: uuid.UUID
    plan: PlanCode
    version: int
    status: SubscriptionStatus
    period_end: datetime | None
    cancel_at_period_end: bool
    rights: tuple[str, ...]
    checkout_allowed: bool = False
    cancel_allowed: bool = False
    test_billing_enabled: bool = False


@dataclass(frozen=True)
class CheckoutOut:
    id: uuid.UUID
    scope: BillingScope
    scope_id: uuid.UUID
    plan: PlanCode
    version: int
    price_id: str
    amount_minor: int
    currency: str
    status: CheckoutStatus


@dataclass(frozen=True)
class TrustedBillingSnapshot:
    transition_id: str
    checkout_id: uuid.UUID
    sequence: int
    kind: BillingEventKind
    period_end: datetime | None = None


@dataclass(frozen=True)
class TrustedBillingEvent:
    event_id: str
    transition_id: str
    checkout_id: uuid.UUID
    sequence: int
    kind: BillingEventKind
    period_end: datetime | None = None


@dataclass(frozen=True)
class EventResult:
    status: BillingEventStatus
    subscription: SubscriptionOut


@dataclass(frozen=True)
class _Scope:
    kind: BillingScope
    id: uuid.UUID


@dataclass(frozen=True)
class _ActorScope:
    key: _Scope
    manages: bool
    checkout_eligible: bool

    def describe(self, subscription: SubscriptionOut) -> SubscriptionOut:
        enabled = _test_billing_enabled()
        active = subscription.status == SubscriptionStatus.ACTIVE
        return replace(
            subscription,
            checkout_allowed=enabled and self.manages and self.checkout_eligible and not active,
            cancel_allowed=enabled
            and self.manages
            and active
            and not subscription.cancel_at_period_end,
            test_billing_enabled=enabled,
        )


def _key(subject: CommercialSubject) -> _Scope:
    if subject.candidate_id is not None:
        return _Scope(BillingScope.CANDIDATE_ACCOUNT, subject.candidate_id)
    if subject.company_id is None:
        raise RuntimeError("commercial subject has no owner")
    return _Scope(BillingScope.COMPANY_ORG, subject.company_id)


def _plans(key: _Scope, config: CommercialConfig) -> tuple[PlanVersionOut, PlanVersionOut]:
    candidate = key.kind == BillingScope.CANDIDATE_ACCOUNT
    rights = _CANDIDATE_RIGHTS if candidate else _COMPANY_RIGHTS
    plus = UNLIMITED_RECRUITER_CONTACTS if candidate else "company_reporting"
    amount = config.candidate_plus_amount_minor if candidate else config.company_plus_amount_minor
    price_id = f"{key.kind}:plus:{config.version}:{config.price_version}"
    return (
        PlanVersionOut(key.kind, PlanCode.FREE, config.version, None, 0, "RUB", None, rights),
        PlanVersionOut(
            key.kind, PlanCode.PLUS, config.version, price_id, amount, "RUB", 30, (*rights, plus)
        ),
    )


def _test_billing_enabled() -> bool:
    return not get_settings().is_prod and os.environ.get("ITMATCH_B_TEST_BILLING") == "1"


def _require_test_billing() -> None:
    if not _test_billing_enabled():
        raise ServiceUnavailableError("local test billing is disabled")


def _insert(session: AsyncSession):
    return pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert


@asynccontextmanager
async def _billing_runtime(
    session: AsyncSession, actor_id: uuid.UUID | None
) -> AsyncIterator[None]:
    previous = session.info.get(RLS_KEY)
    await set_rls_context(session, actor_id, "billing_runtime")
    try:
        yield
    except BaseException:
        await session.rollback()
        if previous is None:
            session.info.pop(RLS_KEY, None)
        else:
            session.info[RLS_KEY] = previous
        raise
    else:
        await set_rls_context(session, *(previous or (None, "")))
        if previous is None:
            session.info.pop(RLS_KEY, None)


async def _scope_lock(session: AsyncSession, key: _Scope) -> None:
    if key.kind == BillingScope.CANDIDATE_ACCOUNT:
        await _lock_candidate(session, key.id)
    elif session.get_bind().dialect.name == "postgresql":
        await session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"itmatch:commercial:{key.kind}:{key.id}", 0)
                )
            )
        )


async def _subject(session: AsyncSession, key: _Scope) -> CommercialSubject | None:
    column = (
        CommercialSubject.candidate_id
        if key.kind == BillingScope.CANDIDATE_ACCOUNT
        else CommercialSubject.company_id
    )
    return await session.scalar(select(CommercialSubject).where(column == key.id))


def _free(
    key: _Scope, config: CommercialConfig, period_end: datetime | None = None
) -> SubscriptionOut:
    plan, _ = _plans(key, config)
    status = SubscriptionStatus.EXPIRED if period_end else SubscriptionStatus.FREE
    return SubscriptionOut(
        key.kind, key.id, plan.plan, plan.version, status, period_end, False, plan.rights
    )


async def _subscription(
    session: AsyncSession,
    key: _Scope,
    subject: CommercialSubject | None,
    config: CommercialConfig,
    now: datetime,
) -> SubscriptionOut:
    if subject is None:
        return _free(key, config)
    row = (
        await session.execute(
            select(
                CommercialSubscription.period_end,
                CommercialSubscription.cancel_at,
                CommercialPlanVersion.version,
                CommercialPlanVersion.rights,
            )
            .join_from(
                CommercialSubscription,
                CommercialTransition,
                CommercialTransition.id == CommercialSubscription.transition_id,
            )
            .join(CommercialCheckout, CommercialCheckout.id == CommercialTransition.checkout_id)
            .join(CommercialPrice, CommercialPrice.id == CommercialCheckout.price_id)
            .join(
                CommercialPlanVersion,
                (CommercialPlanVersion.scope == CommercialPrice.scope)
                & (CommercialPlanVersion.plan == CommercialPrice.plan)
                & (CommercialPlanVersion.version == CommercialPrice.plan_version),
            )
            .where(CommercialSubscription.subject_id == subject.id)
        )
    ).one_or_none()
    if row is None or row.period_end is None:
        return _free(key, config)
    end = as_aware(row.period_end)
    if end <= now:
        return _free(key, config, end)
    return SubscriptionOut(
        key.kind,
        key.id,
        PlanCode.PLUS,
        row.version,
        SubscriptionStatus.ACTIVE,
        end,
        row.cancel_at is not None,
        tuple(row.rights),
    )


async def candidate_plus_active(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Serialize the check with subscription changes until the caller commits."""
    key = _Scope(BillingScope.CANDIDATE_ACCOUNT, user_id)
    await _scope_lock(session, key)
    async with _billing_runtime(session, user_id):
        subject = await _subject(session, key)
        if subject is None:
            return False
        end = await session.scalar(
            select(CommercialSubscription.period_end)
            .where(CommercialSubscription.subject_id == subject.id)
        )
        return end is not None and as_aware(end) > datetime.now(UTC)


async def _projection(session: AsyncSession, subject: CommercialSubject) -> int | None:
    latest = (
        await session.execute(
            select(CommercialTransition, CommercialCheckout.cancel_at)
            .join(CommercialCheckout, CommercialCheckout.id == CommercialTransition.checkout_id)
            .where(CommercialTransition.subject_id == subject.id)
            .order_by(CommercialTransition.sequence.desc())
            .limit(1)
        )
    ).one_or_none()
    if latest is None:
        return None
    transition, cancel_at = latest
    end = as_aware(transition.period_end) if transition.period_end is not None else None
    if cancel_at is not None and end is not None:
        end = min(end, as_aware(cancel_at))
    values = {"transition_id": transition.id, "period_end": end, "cancel_at": cancel_at}
    statement = _insert(session)(CommercialSubscription).values(subject_id=subject.id, **values)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[CommercialSubscription.subject_id], set_=values
        )
    )
    return transition.sequence


def _checkout_out(row: CommercialCheckout, price: CommercialPrice, key: _Scope) -> CheckoutOut:
    status = CheckoutStatus.CONFIRMED if row.confirmed_at is not None else CheckoutStatus.PENDING
    return CheckoutOut(
        row.id,
        key.kind,
        key.id,
        price.plan,
        price.plan_version,
        price.id,
        price.amount_minor,
        price.currency,
        status,
    )


class CommercialService:
    def __init__(
        self, session: AsyncSession, principal: Principal, *, config: CommercialConfig | None = None
    ) -> None:
        self.session = session
        self.principal = principal
        self.config = config if config is not None else CommercialConfig.from_environment()

    async def _scope(self, *, lock_member: bool = False) -> _ActorScope:
        if self.principal.role == UserRole.CANDIDATE:
            return _ActorScope(
                _Scope(BillingScope.CANDIDATE_ACCOUNT, self.principal.user_id), True, True
            )
        policy.ensure(self.principal, Action.COMPANY_READ_OWN)
        statement = (
            select(CompanyMember.company_id, CompanyMember.role, EmployerCompany.status)
            .join(
                EmployerCompany,
                EmployerCompany.id == CompanyMember.company_id,
            )
            .join(User, User.id == CompanyMember.user_id)
            .where(
                CompanyMember.user_id == self.principal.user_id,
                CompanyMember.company_id == self.principal.company_id,
                User.is_active,
                User.role == UserRole.EMPLOYER,
            )
        )
        if lock_member:
            statement = statement.with_for_update(read=True)
        member = (await self.session.execute(statement)).one_or_none()
        if member is None:
            raise ForbiddenError("commercial scope is not available")
        return _ActorScope(
            _Scope(BillingScope.COMPANY_ORG, member.company_id),
            member.role == MemberRole.OWNER,
            member.status == CompanyStatus.APPROVED,
        )

    async def get_catalog(self) -> tuple[PlanVersionOut, ...]:
        return _plans((await self._scope()).key, self.config)

    async def get_subscription(self) -> SubscriptionOut:
        actor = await self._scope()
        key = actor.key
        async with _billing_runtime(self.session, self.principal.user_id):
            out = await _subscription(
                self.session, key, await _subject(self.session, key), self.config, datetime.now(UTC)
            )
        return actor.describe(out)

    async def _checkout(self, subject: CommercialSubject, *conditions):
        return (
            await self.session.execute(
                select(CommercialCheckout, CommercialPrice)
                .join(CommercialPrice, CommercialPrice.id == CommercialCheckout.price_id)
                .where(
                    CommercialCheckout.subject_id == subject.id,
                    CommercialCheckout.actor_id == self.principal.user_id,
                    *conditions,
                )
            )
        ).one_or_none()

    async def get_checkout(self, checkout_id: uuid.UUID) -> CheckoutOut:
        key = (await self._scope()).key
        async with _billing_runtime(self.session, self.principal.user_id):
            subject = await _subject(self.session, key)
            found = (
                await self._checkout(subject, CommercialCheckout.id == checkout_id)
                if subject
                else None
            )
            if found is None:
                raise NotFoundError("checkout not found")
            return _checkout_out(*found, key)

    async def _persist_price(self, key: _Scope) -> CommercialPrice:
        insert = _insert(self.session)
        free, plus = _plans(key, self.config)
        for plan in (free, plus):
            await self.session.execute(
                insert(CommercialPlanVersion)
                .values(
                    scope=plan.scope,
                    plan=plan.plan,
                    version=plan.version,
                    rights=list(plan.rights),
                )
                .on_conflict_do_nothing()
            )
            saved = await self.session.get(
                CommercialPlanVersion, (plan.scope, plan.plan, plan.version)
            )
            if tuple(saved.rights) != plan.rights:
                raise ConflictError("plan version already has a different definition")
        await self.session.execute(
            insert(CommercialPrice)
            .values(
                id=plus.price_id,
                scope=plus.scope,
                plan=plus.plan,
                plan_version=plus.version,
                price_version=self.config.price_version,
                amount_minor=plus.amount_minor,
                currency=plus.currency,
                period_days=plus.period_days,
            )
            .on_conflict_do_nothing()
        )
        price = await self.session.get(CommercialPrice, plus.price_id)
        if (price.amount_minor, price.currency, price.period_days) != (
            plus.amount_minor,
            plus.currency,
            plus.period_days,
        ):
            raise ConflictError("price version already has different terms")
        return price

    async def create_checkout(self, *, price_id: str, idempotency_key: str) -> CheckoutOut:
        actor = await self._scope(lock_member=True)
        if not actor.manages:
            raise ForbiddenError("commercial scope is not available")
        key = actor.key
        if not re.fullmatch(r"[\x21-\x7e]{1,128}", idempotency_key):
            raise AppError("invalid idempotency key")
        _require_test_billing()
        await _scope_lock(self.session, key)
        async with _billing_runtime(self.session, self.principal.user_id):
            subject = await _subject(self.session, key)
            existing = (
                await self._checkout(subject, CommercialCheckout.idempotency_key == idempotency_key)
                if subject
                else None
            )
            if existing is not None:
                checkout, price = existing
                if price.id != price_id:
                    raise ConflictError("idempotency key was used for different checkout terms")
            else:
                if not actor.checkout_eligible:
                    raise ForbiddenError("checkout is not available for this company")
                subscription = await _subscription(
                    self.session, key, subject, self.config, datetime.now(UTC)
                )
                if not actor.describe(subscription).checkout_allowed:
                    raise ConflictError("an active subscription already exists")
                _, plus = _plans(key, self.config)
                if price_id != plus.price_id:
                    raise ConflictError("checkout price changed")
                price = await self._persist_price(key)
                if subject is None:
                    owner = (
                        {"candidate_id": key.id}
                        if key.kind == BillingScope.CANDIDATE_ACCOUNT
                        else {"company_id": key.id}
                    )
                    subject = CommercialSubject(**owner)
                    self.session.add(subject)
                    await self.session.flush()
                checkout = CommercialCheckout(
                    subject_id=subject.id,
                    actor_id=self.principal.user_id,
                    price_id=price.id,
                    idempotency_key=idempotency_key,
                )
                self.session.add(checkout)
                await self.session.flush()
            out = _checkout_out(checkout, price, key)
        await self.session.commit()
        return out

    async def cancel_subscription(self) -> SubscriptionOut:
        actor = await self._scope(lock_member=True)
        if not actor.manages:
            raise ForbiddenError("commercial scope is not available")
        _require_test_billing()
        key = actor.key
        await _scope_lock(self.session, key)
        async with _billing_runtime(self.session, self.principal.user_id):
            subject = await _subject(self.session, key)
            now = datetime.now(UTC)
            out = await _subscription(self.session, key, subject, self.config, now)
            if subject is not None and actor.describe(out).cancel_allowed:
                checkout = await self.session.scalar(
                    select(CommercialCheckout)
                    .join(
                        CommercialTransition,
                        CommercialTransition.checkout_id == CommercialCheckout.id,
                    )
                    .join(
                        CommercialSubscription,
                        CommercialSubscription.transition_id == CommercialTransition.id,
                    )
                    .where(CommercialSubscription.subject_id == subject.id)
                )
                checkout.cancel_at = out.period_end
                await self.session.flush()
                await _projection(self.session, subject)
                out = await _subscription(self.session, key, subject, self.config, now)
        await self.session.commit()
        return actor.describe(out)


def _valid_id(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value))


def _validate_snapshot(snapshot: TrustedBillingSnapshot) -> None:
    if not _valid_id(snapshot.transition_id) or not 0 < snapshot.sequence < 2**63:
        raise AppError("invalid trusted transition identity")
    if snapshot.kind not in tuple(BillingEventKind):
        raise AppError("unknown trusted transition kind")
    end = snapshot.period_end
    if (snapshot.kind == BillingEventKind.DOWNGRADED) != (end is None):
        raise AppError("invalid trusted paid period")
    if end is not None and end.utcoffset() is None:
        raise AppError("trusted paid period requires a timezone")


class TrustedBillingService:
    """Internal test adapter. Only fresh or system sessions can ingest authoritative fixtures."""

    def __init__(self, session: AsyncSession, *, config: CommercialConfig | None = None) -> None:
        self.session = session
        self.config = config if config is not None else CommercialConfig.from_environment()

    def _ensure_trusted(self) -> None:
        _require_test_billing()
        if self.session.info.get(RLS_KEY) not in (None, (None, "system")):
            raise ForbiddenError("trusted billing requires a server session")

    async def _ingest(
        self, key: _Scope | None, snapshot: TrustedBillingSnapshot, event_id: str | None
    ) -> EventResult:
        _validate_snapshot(snapshot)
        if event_id is not None and not _valid_id(event_id):
            raise AppError("invalid trusted message identity")
        async with _billing_runtime(self.session, None):
            subject = await self.session.scalar(
                select(CommercialSubject)
                .join(
                    CommercialCheckout,
                    CommercialCheckout.subject_id == CommercialSubject.id,
                )
                .where(CommercialCheckout.id == snapshot.checkout_id)
            )
            if subject is None:
                raise NotFoundError("checkout not found")
            actual = _key(subject)
            if key is not None and key != actual:
                raise NotFoundError("checkout not found in the requested scope")
            await _scope_lock(self.session, actual)
            values = {
                "subject_id": subject.id,
                "checkout_id": snapshot.checkout_id,
                "sequence": snapshot.sequence,
                "kind": snapshot.kind,
                "period_end": snapshot.period_end,
            }
            inserted = await self.session.scalar(
                _insert(self.session)(CommercialTransition)
                .values(
                    id=snapshot.transition_id,
                    **values,
                )
                .on_conflict_do_nothing()
                .returning(CommercialTransition.id)
            )
            if inserted is None:
                saved = await self.session.get(CommercialTransition, snapshot.transition_id)
                if saved is None or any(
                    getattr(saved, name) != value
                    for name, value in values.items()
                    if name != "period_end"
                ):
                    raise ConflictError("trusted transition identity or sequence was reused")
                if (
                    as_aware(saved.period_end) if saved.period_end is not None else None
                ) != snapshot.period_end:
                    raise ConflictError("trusted transition identity or sequence was reused")
            if event_id is not None:
                await self.session.execute(
                    _insert(self.session)(CommercialDelivery)
                    .values(
                        id=event_id,
                        transition_id=snapshot.transition_id,
                    )
                    .on_conflict_do_nothing()
                )
                message = await self.session.get(CommercialDelivery, event_id)
                if message.transition_id != snapshot.transition_id:
                    raise ConflictError("trusted message identity was reused")
            now = datetime.now(UTC)
            if inserted is not None and snapshot.period_end is not None:
                checkout = await self.session.get(CommercialCheckout, snapshot.checkout_id)
                if checkout.confirmed_at is None:
                    checkout.confirmed_at = now
                    await self.session.flush()
            latest = await _projection(self.session, subject)
            subscription = await _subscription(self.session, actual, subject, self.config, now)
        await self.session.commit()
        if inserted is None:
            return EventResult(BillingEventStatus.DUPLICATE, subscription)
        status = (
            BillingEventStatus.APPLIED if latest == snapshot.sequence else BillingEventStatus.STALE
        )
        return EventResult(status, subscription)

    async def apply_event(self, event: TrustedBillingEvent) -> EventResult:
        self._ensure_trusted()
        snapshot = TrustedBillingSnapshot(
            event.transition_id, event.checkout_id, event.sequence, event.kind, event.period_end
        )
        return await self._ingest(None, snapshot, event.event_id)

    async def reconcile(
        self,
        scope: BillingScope,
        scope_id: uuid.UUID,
        *,
        snapshot: TrustedBillingSnapshot | None = None,
    ) -> SubscriptionOut:
        self._ensure_trusted()
        key = _Scope(scope, scope_id)
        if snapshot is not None:
            return (await self._ingest(key, snapshot, None)).subscription
        await _scope_lock(self.session, key)
        async with _billing_runtime(self.session, None):
            subject = await _subject(self.session, key)
            if subject is not None:
                await _projection(self.session, subject)
            out = await _subscription(self.session, key, subject, self.config, datetime.now(UTC))
        await self.session.commit()
        return out
