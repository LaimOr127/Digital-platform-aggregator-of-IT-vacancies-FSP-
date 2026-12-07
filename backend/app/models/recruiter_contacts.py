import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, str_enum


class RecipientKind(StrEnum):
    RECRUITER = "recruiter"
    COMPANY_INBOX = "company_inbox"


class ContactChannelKind(StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    TELEGRAM = "telegram"


class ContactVisibility(StrEnum):
    VACANCY = "vacancy"
    APPLICATION = "application"


class ContactRecipient(IdMixin, Base):
    __tablename__ = "contact_recipients"
    __table_args__ = (
        CheckConstraint("(kind = 'recruiter') = (user_id IS NOT NULL)", name="owner_kind"),
        CheckConstraint("canonical_id IS NULL OR canonical_id <> id", name="canonical_not_self"),
        UniqueConstraint("user_id"),
        Index(
            "uq_contact_recipients_inbox",
            "company_id",
            unique=True,
            postgresql_where=text("kind = 'company_inbox' AND canonical_id IS NULL"),
            sqlite_where=text("kind = 'company_inbox' AND canonical_id IS NULL"),
        ),
    )

    kind: Mapped[RecipientKind] = mapped_column(str_enum(RecipientKind, "kind"))
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("employer_companies.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    canonical_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("contact_recipients.id", ondelete="CASCADE"), index=True
    )
    accepting: Mapped[bool] = mapped_column(server_default=false())
    visibility: Mapped[ContactVisibility] = mapped_column(
        str_enum(ContactVisibility, "visibility"), server_default="application"
    )


class RecruiterContactChannel(Base):
    __tablename__ = "recruiter_contact_channels"

    recipient_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("contact_recipients.id", ondelete="CASCADE"), primary_key=True
    )
    channel: Mapped[ContactChannelKind] = mapped_column(
        str_enum(ContactChannelKind, "channel"), primary_key=True
    )
    address_enc: Mapped[str] = mapped_column(Text)
    show_address: Mapped[bool] = mapped_column(server_default=false())
    relay_message: Mapped[bool] = mapped_column(server_default=false())
    notify: Mapped[bool] = mapped_column(server_default=false())


class RecruiterContactOpening(Base):
    __tablename__ = "recruiter_contact_openings"

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("contact_recipients.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    chargeable: Mapped[bool]


class ContactQuotaWindow(Base):
    __tablename__ = "contact_quota_windows"
    __table_args__ = (CheckConstraint("ends_at > starts_at", name="ordered"),)

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(String(128))
    requested_timezone: Mapped[str] = mapped_column(String(128))


class ContactTimezoneChange(Base):
    __tablename__ = "contact_timezone_changes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(String(128))
