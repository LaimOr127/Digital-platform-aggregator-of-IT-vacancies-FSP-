import uuid
from datetime import date, datetime
from enum import IntEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin


class ClientApiScope(IntEnum):
    CANDIDATE_PROFILE = 1
    CANDIDATE_APPLICATIONS = 2
    COMPANY_VACANCIES = 4
    COMPANY_APPLICATIONS = 8


class ClientApiEntitlement(Base):
    __tablename__ = "client_api_entitlements"
    __table_args__ = (
        CheckConstraint("generation > 0 AND version >= generation", name="valid_version"),
    )

    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("commercial_subjects.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(BigInteger)
    generation: Mapped[int] = mapped_column(BigInteger)
    billing_transition_id: Mapped[str | None] = mapped_column(
        ForeignKey("commercial_transitions.id", ondelete="SET NULL"), index=True
    )
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClientApiKey(IdMixin, Base):
    __tablename__ = "client_api_keys"
    __table_args__ = (
        UniqueConstraint("id", "subject_id"),
        CheckConstraint("scopes BETWEEN 1 AND 15", name="valid_scopes"),
        CheckConstraint("grant_generation > 0", name="valid_generation"),
        CheckConstraint("expires_at > created_at", name="valid_lifetime"),
    )

    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("commercial_subjects.id", ondelete="CASCADE"), index=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("company_members.id", ondelete="SET NULL"), index=True
    )
    secret_hash: Mapped[str] = mapped_column(String(64), deferred=True, deferred_raiseload=True)
    scopes: Mapped[int] = mapped_column(SmallInteger)
    grant_generation: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClientApiDailyUsage(Base):
    __tablename__ = "client_api_daily_usage"
    __table_args__ = (CheckConstraint("used > 0", name="positive_usage"),)

    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("commercial_subjects.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(primary_key=True)
    used: Mapped[int]


class ClientApiReadReceipt(Base):
    __tablename__ = "client_api_read_receipts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["key_id", "subject_id"],
            ["client_api_keys.id", "client_api_keys.subject_id"],
            ondelete="CASCADE",
        ),
        Index("ix_client_api_read_receipts_subject_expiry", "subject_id", "expires_at"),
        CheckConstraint("scope IN (1, 2, 4, 8)", name="valid_scope"),
        CheckConstraint("page_limit BETWEEN 1 AND 100 AND page_offset >= 0", name="valid_page"),
        CheckConstraint("remaining >= 0", name="valid_remaining"),
    )

    key_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    request_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    subject_id: Mapped[uuid.UUID]
    scope: Mapped[int] = mapped_column(SmallInteger)
    resource_id: Mapped[uuid.UUID | None]
    page_limit: Mapped[int]
    page_offset: Mapped[int] = mapped_column(BigInteger)
    remaining: Mapped[int]
    resets_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
