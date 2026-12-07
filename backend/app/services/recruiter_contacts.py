"""Shared candidate contact disclosure and employer consent service."""

import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.crypto import FieldCipher
from app.core.errors import AppError, ConflictError, ForbiddenError, NotFoundError, RateLimitedError
from app.core.timeutil import as_aware
from app.db.session import RLS_KEY, set_rls_context
from app.models import (
    AccountPreferences,
    Application,
    AuditLog,
    CandidateProfile,
    CompanyMember,
    ContactQuotaWindow,
    ContactRecipient,
    ContactTimezoneChange,
    EmployerCompany,
    RecruiterContactChannel,
    RecruiterContactOpening,
    User,
    Vacancy,
)
from app.models.account_experience import DEFAULT_TIMEZONE
from app.models.enums import (
    ApplicationDirection,
    ApplicationStatus,
    CompanyStatus,
    MemberRole,
    UserRole,
    VacancyStatus,
)
from app.models.recruiter_contacts import ContactChannelKind, ContactVisibility, RecipientKind
from app.services.access import Action, Principal, policy

FREE_CONTACT_LIMIT = 10


@dataclass(frozen=True)
class ChannelOut:
    channel: ContactChannelKind
    address: str
    show_address: bool
    relay_message: bool
    notify: bool


@dataclass(frozen=True)
class RecipientOut:
    id: uuid.UUID
    kind: RecipientKind
    accepting: bool
    visibility: ContactVisibility
    channels: tuple[ChannelOut, ...]


@dataclass(frozen=True)
class RecipientSummary:
    id: uuid.UUID
    kind: RecipientKind
    channels: tuple[ContactChannelKind, ...]
    display_name: str
    previously_opened: bool


@dataclass(frozen=True)
class ContactQuota:
    limit: int | None
    remaining: int | None
    reset_at: datetime
    timezone: str


@dataclass(frozen=True)
class OpenContactResult:
    recipient_id: uuid.UUID
    channel: ContactChannelKind
    address: str
    quota: ContactQuota
    first_opening: bool


class ContactQuotaExceededError(RateLimitedError):
    code = "contact_quota_exceeded"

    def __init__(self, quota: ContactQuota) -> None:
        super().__init__()
        self.quota = quota


def _postgres(session: AsyncSession) -> bool:
    return session.get_bind().dialect.name == "postgresql"


@asynccontextmanager
async def _contact_runtime(session: AsyncSession, user_id: uuid.UUID | None) -> AsyncIterator[None]:
    previous = session.info.get(RLS_KEY)
    await set_rls_context(session, user_id, "contact_runtime")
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


async def _lock_candidate(session: AsyncSession, candidate_id: uuid.UUID) -> None:
    if _postgres(session):
        await session.execute(
            text(
                "SELECT pg_advisory_xact_lock("
                "hashtextextended('itmatch:contact-quota:' || :key, 0))"
            ),
            {"key": str(candidate_id)},
        )


async def _lock_registry(session: AsyncSession, *, exclusive: bool = False) -> None:
    if not _postgres(session):
        return
    key = func.hashtextextended("itmatch:contact-registry", 0)
    lock = func.pg_advisory_xact_lock if exclusive else func.pg_advisory_xact_lock_shared
    await session.execute(select(lock(key)))


def _midnight(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, zone).astimezone(UTC)


def _day_window(instant: datetime, timezone: str) -> tuple[datetime, datetime]:
    zone = ZoneInfo(timezone)
    day = instant.astimezone(zone).date()
    return _midnight(day, zone), _midnight(day + timedelta(days=1), zone)


def _next_reset(window: ContactQuotaWindow) -> datetime:
    boundary = as_aware(window.ends_at)
    if window.requested_timezone == window.timezone:
        return boundary
    start, end = _day_window(boundary, window.requested_timezone)
    return boundary if start == boundary else end


def _advance(window: ContactQuotaWindow, instant: datetime) -> None:
    boundary = as_aware(window.ends_at)
    if instant < boundary:
        return
    reset = _next_reset(window)
    window.timezone = window.requested_timezone
    if instant < reset:
        window.ends_at = reset
    else:
        window.starts_at, window.ends_at = _day_window(instant, window.timezone)


def _address_context(recipient_id: uuid.UUID, channel: ContactChannelKind) -> bytes:
    return f"recruiter_contact_channels.{channel}:{recipient_id}".encode()


def _normalize_address(channel: ContactChannelKind, address: str) -> str:
    address = address.strip()
    if channel == ContactChannelKind.EMAIL:
        try:
            return validate_email(
                address, check_deliverability=False, test_environment=True
            ).normalized
        except EmailNotValidError:
            raise AppError("invalid contact email") from None
    if channel == ContactChannelKind.TELEGRAM and re.fullmatch(
        r"@?[A-Za-z][A-Za-z0-9_]{4,31}", address
    ):
        return "@" + address.lstrip("@").lower()
    if channel == ContactChannelKind.PHONE and re.fullmatch(
        r"\+?[0-9][0-9 ()-]{5,24}[0-9]", address
    ):
        return address
    raise AppError("invalid contact address")


def _recipient_missing() -> NotFoundError:
    return NotFoundError("contact not available")


def _published_vacancy(vacancy_id: uuid.UUID, now: datetime):
    return (
        Vacancy.id == vacancy_id,
        Vacancy.status == VacancyStatus.ACTIVE,
        or_(Vacancy.expires_at.is_(None), Vacancy.expires_at > now),
        EmployerCompany.status == CompanyStatus.APPROVED,
    )


class RecruiterContactsService:
    def __init__(self, session: AsyncSession, principal: Principal, cipher: FieldCipher) -> None:
        self.session = session
        self.principal = principal
        self.cipher = cipher

    async def _now(self) -> datetime:
        if _postgres(self.session):
            return await self.session.scalar(select(func.clock_timestamp()))
        return datetime.now(UTC)

    async def _owner(self, kind: RecipientKind) -> uuid.UUID:
        policy.ensure(self.principal, Action.CATALOG_READ)
        row = (
            await self.session.execute(
                select(CompanyMember.company_id, CompanyMember.role)
                .join(User, User.id == CompanyMember.user_id)
                .join(EmployerCompany, EmployerCompany.id == CompanyMember.company_id)
                .where(
                    CompanyMember.user_id == self.principal.user_id,
                    CompanyMember.company_id == self.principal.company_id,
                    EmployerCompany.status == CompanyStatus.APPROVED,
                    User.is_active,
                    User.email_verified,
                    User.role == UserRole.EMPLOYER,
                )
                .with_for_update(read=True)
            )
        ).one_or_none()
        if row is None or (kind == RecipientKind.COMPANY_INBOX and row.role != MemberRole.OWNER):
            raise ForbiddenError("contact management requires a verified owner")
        return row.company_id

    def _owned_query(self, company_id: uuid.UUID, kind: RecipientKind):
        owner = (
            ContactRecipient.user_id == self.principal.user_id
            if kind == RecipientKind.RECRUITER
            else ContactRecipient.user_id.is_(None)
        )
        return select(ContactRecipient).where(
            ContactRecipient.company_id == company_id,
            ContactRecipient.kind == kind,
            ContactRecipient.canonical_id.is_(None),
            owner,
        )

    async def _channels(self, recipient_id: uuid.UUID) -> list[RecruiterContactChannel]:
        return list(
            await self.session.scalars(
                select(RecruiterContactChannel)
                .where(
                    RecruiterContactChannel.recipient_id == recipient_id,
                )
                .order_by(RecruiterContactChannel.channel)
            )
        )

    def _address(self, channel: RecruiterContactChannel) -> str:
        address = self.cipher.decrypt(
            channel.address_enc, _address_context(channel.recipient_id, channel.channel)
        )
        if address is None:
            raise _recipient_missing()
        return address

    async def _owner_output(self, recipient: ContactRecipient) -> RecipientOut:
        return RecipientOut(
            recipient.id,
            recipient.kind,
            recipient.accepting,
            recipient.visibility,
            tuple(
                ChannelOut(c.channel, self._address(c), c.show_address, c.relay_message, c.notify)
                for c in await self._channels(recipient.id)
            ),
        )

    async def get_recipient(self, kind: RecipientKind) -> RecipientOut | None:
        company_id = await self._owner(kind)
        recipient = await self.session.scalar(self._owned_query(company_id, kind))
        return await self._owner_output(recipient) if recipient else None

    async def _ensure_recipient(
        self, company_id: uuid.UUID, kind: RecipientKind
    ) -> ContactRecipient:
        insert = pg_insert if _postgres(self.session) else sqlite_insert
        await self.session.execute(
            insert(ContactRecipient)
            .values(
                company_id=company_id,
                kind=kind,
                user_id=self.principal.user_id if kind == RecipientKind.RECRUITER else None,
            )
            .on_conflict_do_nothing()
        )
        recipient = await self.session.scalar(self._owned_query(company_id, kind).with_for_update())
        if recipient is None:
            raise ConflictError(
                "recipient requires an administrator to resolve its existing registration"
            )
        return recipient

    async def set_channel(
        self,
        kind: RecipientKind,
        channel: ContactChannelKind,
        *,
        address: str,
        show_address: bool,
        relay_message: bool = False,
        notify: bool = False,
    ) -> RecipientOut:
        company_id = await self._owner(kind)
        address = _normalize_address(channel, address)
        async with _contact_runtime(self.session, self.principal.user_id):
            recipient = await self._ensure_recipient(company_id, kind)
            existing = await self.session.get(RecruiterContactChannel, (recipient.id, channel))
            if existing is None:
                existing = RecruiterContactChannel(recipient_id=recipient.id, channel=channel)
                self.session.add(existing)
            existing.address_enc = self.cipher.encrypt(
                address, _address_context(recipient.id, channel)
            )
            existing.show_address = show_address
            existing.relay_message = relay_message
            existing.notify = notify
            await self.session.flush()
            result = await self._owner_output(recipient)
        await self.session.commit()
        return result

    async def set_consent(
        self,
        kind: RecipientKind,
        *,
        accepting: bool,
        visibility: ContactVisibility,
    ) -> RecipientOut:
        company_id = await self._owner(kind)
        async with _contact_runtime(self.session, self.principal.user_id):
            recipient = await self._ensure_recipient(company_id, kind)
            recipient.accepting = accepting
            recipient.visibility = visibility
            await self.session.flush()
            result = await self._owner_output(recipient)
        await self.session.commit()
        return result

    async def remove_channel(
        self, kind: RecipientKind, channel: ContactChannelKind
    ) -> RecipientOut:
        company_id = await self._owner(kind)
        async with _contact_runtime(self.session, self.principal.user_id):
            recipient = await self.session.scalar(
                self._owned_query(company_id, kind).with_for_update()
            )
            if recipient is None:
                raise _recipient_missing()
            await self.session.execute(
                delete(RecruiterContactChannel).where(
                    RecruiterContactChannel.recipient_id == recipient.id,
                    RecruiterContactChannel.channel == channel,
                )
            )
            result = await self._owner_output(recipient)
        await self.session.commit()
        return result

    async def _context(self, vacancy_id: uuid.UUID, now: datetime):
        context = (
            await self.session.execute(
                select(
                    Vacancy.company_id,
                    EmployerCompany.name,
                )
                .join(EmployerCompany, EmployerCompany.id == Vacancy.company_id)
                .where(*_published_vacancy(vacancy_id, now))
            )
        ).one_or_none()
        if context is None:
            raise _recipient_missing()
        approved = await self.session.scalar(
            select(EmployerCompany.id)
            .where(
                EmployerCompany.id == context.company_id,
                EmployerCompany.status == CompanyStatus.APPROVED,
            )
            .with_for_update(read=True)
        )
        if approved is None:
            raise _recipient_missing()
        return context

    def _applications(self):
        return (
            select(Application)
            .join(CandidateProfile, CandidateProfile.id == Application.profile_id)
            .where(
                CandidateProfile.user_id == self.principal.user_id,
            )
        )

    def _candidate_recipients(self, vacancy_id: uuid.UUID, now: datetime):
        related = (
            self._applications()
            .where(
                Application.vacancy_id == Vacancy.id,
                Application.company_id == Vacancy.company_id,
                or_(
                    Application.status == ApplicationStatus.ACCEPTED,
                    and_(
                        Application.status.in_((ApplicationStatus.SENT, ApplicationStatus.VIEWED)),
                        Application.expires_at > now,
                    ),
                ),
            )
            .exists()
        )
        alias = aliased(ContactRecipient)
        owns_alias = (
            select(alias.id)
            .where(
                alias.canonical_id == ContactRecipient.id,
                alias.user_id == Vacancy.created_by,
            )
            .exists()
        )
        recruiter = (
            select(CompanyMember.user_id)
            .join(User, User.id == CompanyMember.user_id)
            .where(
                CompanyMember.company_id == Vacancy.company_id,
                User.role == UserRole.EMPLOYER,
                User.is_active,
                User.email_verified,
            )
        )
        return (
            select(ContactRecipient)
            .join(Vacancy, Vacancy.company_id == ContactRecipient.company_id)
            .join(EmployerCompany, EmployerCompany.id == Vacancy.company_id)
            .where(
                *_published_vacancy(vacancy_id, now),
                ContactRecipient.canonical_id.is_(None),
                or_(
                    ContactRecipient.kind == RecipientKind.COMPANY_INBOX,
                    and_(
                        ContactRecipient.user_id.in_(recruiter),
                        or_(ContactRecipient.user_id == Vacancy.created_by, owns_alias),
                    ),
                ),
                or_(ContactRecipient.visibility == ContactVisibility.VACANCY, related),
            )
        )

    def _openings(self):
        canonical_id = func.coalesce(ContactRecipient.canonical_id, ContactRecipient.id)
        return (
            select(
                canonical_id.label("canonical_id"),
                RecruiterContactOpening.opened_at,
                RecruiterContactOpening.chargeable,
                func.row_number()
                .over(
                    partition_by=canonical_id,
                    order_by=(
                        RecruiterContactOpening.opened_at,
                        RecruiterContactOpening.chargeable,
                    ),
                )
                .label("rank"),
            )
            .join(ContactRecipient, ContactRecipient.id == RecruiterContactOpening.recipient_id)
            .where(
                RecruiterContactOpening.candidate_id == self.principal.user_id,
            )
            .subquery()
        )

    async def _legacy_time(
        self, recipient: ContactRecipient, addresses: set[str]
    ) -> datetime | None:
        invitation = Application.direction == ApplicationDirection.INVITATION
        accepted = and_(
            Application.direction == ApplicationDirection.RESPONSE,
            Application.status == ApplicationStatus.ACCEPTED,
        )
        if recipient.user_id is not None:
            own_response = (
                select(AuditLog.id)
                .where(
                    AuditLog.actor_id == recipient.user_id,
                    AuditLog.action == "application.accepted",
                    AuditLog.target_type == "application",
                    AuditLog.target_id == Application.id,
                )
                .exists()
            )
            invitation = and_(invitation, Application.created_by == recipient.user_id)
            accepted = and_(accepted, own_response)
        rows = (
            await self.session.execute(
                self._applications()
                .with_only_columns(
                    Application.contact_method,
                    Application.direction,
                    Application.created_at,
                    Application.responded_at,
                )
                .where(
                    Application.company_id == recipient.company_id,
                    Application.contact_method.is_not(None),
                    or_(invitation, accepted),
                )
            )
        ).all()
        return min(
            (
                as_aware(
                    row.created_at
                    if row.direction == ApplicationDirection.INVITATION
                    else row.responded_at or row.created_at
                )
                for row in rows
                if row.contact_method.strip().casefold() in addresses
            ),
            default=None,
        )

    async def list_recipients(self, vacancy_id: uuid.UUID) -> tuple[RecipientSummary, ...]:
        policy.ensure(self.principal, Action.PROFILE_MANAGE_OWN)
        # The router reads quota next in the same transaction.
        await _lock_candidate(self.session, self.principal.user_id)
        await _lock_registry(self.session)
        now = await self._now()
        context = await self._context(vacancy_id, now)
        async with _contact_runtime(self.session, self.principal.user_id):
            openings = self._openings()
            previously_open = (
                select(openings.c.canonical_id)
                .where(openings.c.canonical_id == ContactRecipient.id)
                .exists()
            )
            rows = (
                await self.session.execute(
                    self._candidate_recipients(vacancy_id, now)
                    .add_columns(previously_open.label("opened"))
                    .order_by(ContactRecipient.kind)
                )
            ).all()
            entries = [
                (recipient, opened, await self._channels(recipient.id))
                for recipient, opened in rows
            ]
        result = []
        for recipient, opened, channels in entries:
            visible = tuple(c.channel for c in channels if c.show_address)
            if not visible:
                continue
            if not opened:
                opened = (
                    await self._legacy_time(
                        recipient, {self._address(c).casefold() for c in channels}
                    )
                    is not None
                )
            if recipient.accepting or opened:
                result.append(
                    RecipientSummary(recipient.id, recipient.kind, visible, context.name, opened)
                )
        return tuple(result)

    async def _window(self, now: datetime, preferred: str) -> ContactQuotaWindow:
        candidate_id = self.principal.user_id
        window = await self.session.get(ContactQuotaWindow, candidate_id)
        if window is None:
            starts_at, ends_at = _day_window(now, preferred)
            window = ContactQuotaWindow(
                candidate_id=candidate_id,
                starts_at=starts_at,
                ends_at=ends_at,
                timezone=preferred,
                requested_timezone=preferred,
            )
            self.session.add(window)
        else:
            pending = list(
                await self.session.scalars(
                    select(ContactTimezoneChange)
                    .where(
                        ContactTimezoneChange.candidate_id == candidate_id,
                        ContactTimezoneChange.changed_at <= now,
                    )
                    .order_by(ContactTimezoneChange.changed_at, ContactTimezoneChange.id)
                )
            )
            for change in pending:
                _advance(window, as_aware(change.changed_at))
                window.requested_timezone = change.timezone
            if pending:
                await self.session.execute(
                    delete(ContactTimezoneChange).where(
                        ContactTimezoneChange.candidate_id == candidate_id,
                        ContactTimezoneChange.changed_at <= now,
                    )
                )
            if not _postgres(self.session) and preferred != window.requested_timezone:
                window.requested_timezone = preferred
            _advance(window, now)
        await self.session.flush()
        return window

    async def _preferred_timezone(self) -> str:
        return (
            await self.session.scalar(
                select(AccountPreferences.timezone).where(
                    AccountPreferences.user_id == self.principal.user_id,
                )
            )
            or DEFAULT_TIMEZONE
        )

    async def _contact_limit(self) -> int | None:
        from app.services.commercial import UNLIMITED_RECRUITER_CONTACTS, CommercialService

        subscription = await CommercialService(self.session, self.principal).get_subscription()
        return None if UNLIMITED_RECRUITER_CONTACTS in subscription.rights else FREE_CONTACT_LIMIT

    async def _quota(self, window: ContactQuotaWindow, limit: int | None) -> ContactQuota:
        if limit is None:
            return ContactQuota(None, None, _next_reset(window), window.timezone)
        openings = self._openings()
        spent = await self.session.scalar(
            select(func.count())
            .select_from(openings)
            .where(
                openings.c.rank == 1,
                openings.c.chargeable,
                openings.c.opened_at >= window.starts_at,
            )
        )
        return ContactQuota(
            limit,
            max(0, limit - spent),
            _next_reset(window),
            window.timezone,
        )

    async def get_quota(self) -> ContactQuota:
        policy.ensure(self.principal, Action.PROFILE_MANAGE_OWN)
        await _lock_candidate(self.session, self.principal.user_id)
        await _lock_registry(self.session)
        now, preferred = await self._now(), await self._preferred_timezone()
        limit = await self._contact_limit()
        async with _contact_runtime(self.session, self.principal.user_id):
            result = await self._quota(await self._window(now, preferred), limit)
        await self.session.commit()
        return result

    async def open_contact(
        self,
        recipient_id: uuid.UUID,
        channel: ContactChannelKind,
        *,
        vacancy_id: uuid.UUID,
    ) -> OpenContactResult:
        policy.ensure(self.principal, Action.PROFILE_MANAGE_OWN)
        candidate_id = self.principal.user_id
        await _lock_candidate(self.session, candidate_id)
        await _lock_registry(self.session)
        await self._context(vacancy_id, await self._now())
        preferred = await self._preferred_timezone()
        async with _contact_runtime(self.session, candidate_id):
            canonical_id = await self.session.scalar(
                select(func.coalesce(ContactRecipient.canonical_id, ContactRecipient.id)).where(
                    ContactRecipient.id == recipient_id
                )
            )
            recipient = await self.session.scalar(
                select(ContactRecipient)
                .where(
                    ContactRecipient.id == canonical_id,
                )
                .with_for_update(read=True)
            )
            now = await self._now()
            eligible = await self.session.scalar(
                self._candidate_recipients(vacancy_id, now)
                .where(ContactRecipient.id == canonical_id)
                .with_only_columns(ContactRecipient.id)
            )
            if recipient is None or eligible is None:
                raise _recipient_missing()
            channels = await self._channels(recipient.id)
            selected = next((c for c in channels if c.channel == channel and c.show_address), None)
            if selected is None:
                raise _recipient_missing()
            address = self._address(selected)
            openings = self._openings()
            previous = await self.session.scalar(
                select(openings.c.canonical_id)
                .where(
                    openings.c.canonical_id == recipient.id,
                )
                .limit(1)
            )
            limit = await self._contact_limit()
            window = await self._window(now, preferred)
            quota = await self._quota(window, limit)
        legacy = None
        if previous is None:
            legacy = await self._legacy_time(
                recipient, {self._address(c).casefold() for c in channels}
            )
        first = previous is None and legacy is None
        if first and not recipient.accepting:
            await self.session.rollback()
            raise _recipient_missing()
        if first and quota.remaining == 0:
            await self.session.commit()
            raise ContactQuotaExceededError(quota)
        if previous is None:
            async with _contact_runtime(self.session, candidate_id):
                self.session.add(
                    RecruiterContactOpening(
                        candidate_id=candidate_id,
                        recipient_id=recipient.id,
                        opened_at=legacy or now,
                        chargeable=first,
                    )
                )
                await self.session.flush()
                quota = await self._quota(window, limit)
        await self.session.commit()
        return OpenContactResult(recipient.id, channel, address, quota, first)


async def merge_recipients(
    session: AsyncSession, source_id: uuid.UUID, target_id: uuid.UUID
) -> None:
    """Keep both original facts for audit and count the earliest opening."""
    if source_id == target_id:
        raise AppError("recipient merge requires two IDs")
    await _lock_registry(session, exclusive=True)
    async with _contact_runtime(session, None):
        recipients = {
            row.id: row
            for row in await session.scalars(
                select(ContactRecipient)
                .where(
                    ContactRecipient.id.in_((source_id, target_id)),
                )
                .order_by(ContactRecipient.id)
                .with_for_update()
            )
        }
        source, target = recipients.get(source_id), recipients.get(target_id)
        if source is None or target is None:
            raise _recipient_missing()
        if (
            source.kind != target.kind
            or source.company_id != target.company_id
            or target.canonical_id is not None
        ):
            raise ConflictError("incompatible canonical recipient")
        if source.canonical_id not in (None, target.id):
            raise ConflictError("source already belongs to another canonical recipient")
        await session.execute(
            update(ContactRecipient)
            .where(
                or_(ContactRecipient.id == source.id, ContactRecipient.canonical_id == source.id),
            )
            .values(canonical_id=target.id)
        )
    await session.commit()
