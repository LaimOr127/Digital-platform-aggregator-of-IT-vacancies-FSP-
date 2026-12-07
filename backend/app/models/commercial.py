import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin, str_enum


class BillingScope(StrEnum):
    CANDIDATE_ACCOUNT = "candidate_account"
    COMPANY_ORG = "company_org"


class PlanCode(StrEnum):
    FREE = "free"
    PLUS = "plus"


class BillingEventKind(StrEnum):
    ACTIVATED = "activated"
    RENEWED = "renewed"
    DOWNGRADED = "downgraded"


class CommercialSubject(IdMixin, Base):
    __tablename__ = "commercial_subjects"
    __table_args__ = (
        CheckConstraint("(candidate_id IS NOT NULL) <> (company_id IS NOT NULL)", name="one_owner"),
    )

    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("employer_companies.id", ondelete="CASCADE"), unique=True
    )


class CommercialPlanVersion(Base):
    __tablename__ = "commercial_plan_versions"
    __table_args__ = (CheckConstraint("version > 0", name="positive_version"),)

    scope: Mapped[BillingScope] = mapped_column(str_enum(BillingScope, "scope"), primary_key=True)
    plan: Mapped[PlanCode] = mapped_column(str_enum(PlanCode, "plan"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    rights: Mapped[list[str]] = mapped_column(JSON)


class CommercialPrice(Base):
    __tablename__ = "commercial_prices"
    __table_args__ = (
        ForeignKeyConstraint(
            ["scope", "plan", "plan_version"],
            [
                "commercial_plan_versions.scope",
                "commercial_plan_versions.plan",
                "commercial_plan_versions.version",
            ],
        ),
        UniqueConstraint("scope", "plan", "plan_version", "price_version"),
        CheckConstraint(
            "amount_minor > 0 AND period_days > 0 AND price_version > 0", name="positive_price"
        ),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    scope: Mapped[BillingScope] = mapped_column(str_enum(BillingScope, "scope"))
    plan: Mapped[PlanCode] = mapped_column(str_enum(PlanCode, "plan"))
    plan_version: Mapped[int]
    price_version: Mapped[int]
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    period_days: Mapped[int]


class CommercialCheckout(IdMixin, TimestampMixin, Base):
    __tablename__ = "commercial_checkouts"
    __table_args__ = (UniqueConstraint("subject_id", "actor_id", "idempotency_key"),)

    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("commercial_subjects.id", ondelete="CASCADE")
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    price_id: Mapped[str] = mapped_column(ForeignKey("commercial_prices.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CommercialTransition(Base):
    __tablename__ = "commercial_transitions"
    __table_args__ = (
        UniqueConstraint("subject_id", "sequence"),
        CheckConstraint("sequence > 0", name="positive_sequence"),
        CheckConstraint("(kind = 'downgraded') = (period_end IS NULL)", name="paid_period"),
    )

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("commercial_subjects.id", ondelete="CASCADE")
    )
    checkout_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("commercial_checkouts.id", ondelete="CASCADE"), index=True
    )
    sequence: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[BillingEventKind] = mapped_column(str_enum(BillingEventKind, "kind"))
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CommercialDelivery(Base):
    __tablename__ = "commercial_deliveries"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    transition_id: Mapped[str] = mapped_column(
        ForeignKey("commercial_transitions.id", ondelete="CASCADE"), index=True
    )


class CommercialSubscription(Base):
    __tablename__ = "commercial_subscriptions"

    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("commercial_subjects.id", ondelete="CASCADE"), primary_key=True
    )
    transition_id: Mapped[str] = mapped_column(
        ForeignKey("commercial_transitions.id", ondelete="CASCADE"), unique=True
    )
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
