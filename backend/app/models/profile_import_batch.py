import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, utcnow


class ProviderGrant(IdMixin, Base):
    __tablename__ = "provider_grants"
    __table_args__ = (Index("ix_provider_grants_owner_scope", "user_id", "source_code", "scope"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source_code: Mapped[str] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(32))
    identity_id: Mapped[uuid.UUID | None]
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProfileImportBatch(IdMixin, Base):
    __tablename__ = "profile_import_batches"

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(BigInteger, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProfileImportItem(Base):
    __tablename__ = "profile_import_items"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profile_import_batches.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))


class ProfileImportAttempt(IdMixin, Base):
    __tablename__ = "profile_import_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ("batch_id", "item_id"),
            ("profile_import_items.batch_id", "profile_import_items.item_id"),
            ondelete="CASCADE",
        ),
        Index("ix_profile_import_attempts_item", "batch_id", "item_id"),
        Index(
            "uq_profile_import_attempts_current",
            "batch_id",
            "item_id",
            unique=True,
            postgresql_where=text("is_current"),
            sqlite_where=text("is_current"),
        ),
        Index(
            "ix_profile_import_attempts_queued",
            "created_at",
            "id",
            postgresql_where=text("is_current AND status = 'queued'"),
            sqlite_where=text("is_current AND status = 'queued'"),
        ),
        Index(
            "ix_profile_import_attempts_expired",
            "lease_expires_at",
            postgresql_where=text("is_current AND status = 'running'"),
            sqlite_where=text("is_current AND status = 'running'"),
        ),
    )

    batch_id: Mapped[uuid.UUID]
    item_id: Mapped[uuid.UUID]
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("provider_grants.id"), index=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(24))
    error_code: Mapped[str | None] = mapped_column(String(64))
    retryable: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[uuid.UUID | None]
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    admitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    upload_digest: Mapped[str | None] = mapped_column(String(64))
    upload_media_type: Mapped[str | None] = mapped_column(String(80))
    upload_enc: Mapped[str | None] = mapped_column(Text, deferred=True)
    options_enc: Mapped[str | None] = mapped_column(Text)


class ProfileImportRequest(Base):
    __tablename__ = "profile_import_requests"

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    operation: Mapped[str] = mapped_column(String(16), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSON)
