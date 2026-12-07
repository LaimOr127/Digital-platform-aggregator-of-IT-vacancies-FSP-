"""Состояние, подтверждение, очередь и журнал внутренних автооткликов."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin


class AutoResponseSettings(Base):
    __tablename__ = "auto_response_settings"
    __table_args__ = (
        CheckConstraint(
            "(window_start IS NULL AND window_end IS NULL) OR "
            "(window_start IS NOT NULL AND window_end IS NOT NULL AND window_start < window_end)",
            name="window",
        ),
    )

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    pending_preview_id: Mapped[uuid.UUID | None]
    active_preview_id: Mapped[uuid.UUID | None]
    window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutoResponsePreview(IdMixin, Base):
    __tablename__ = "auto_response_previews"
    __table_args__ = (UniqueConstraint("profile_id", "id"),)

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), index=True
    )
    profile_version: Mapped[int] = mapped_column(BigInteger)
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rules: Mapped[dict[str, Any]] = mapped_column(JSON)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    data_categories: Mapped[list[str]] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AutoResponseIntent(IdMixin, Base):
    __tablename__ = "auto_response_intents"
    __table_args__ = (
        UniqueConstraint("preview_id", "vacancy_id"),
        ForeignKeyConstraint(
            ("profile_id", "preview_id"),
            ("auto_response_previews.profile_id", "auto_response_previews.id"),
            ondelete="CASCADE",
        ),
        CheckConstraint("state IN ('pending', 'sent', 'skipped')", name="state"),
        CheckConstraint(
            "(claim_token IS NULL AND lease_until IS NULL) OR "
            "(state = 'pending' AND claim_token IS NOT NULL AND lease_until IS NOT NULL)",
            name="lease",
        ),
        CheckConstraint(
            "(state = 'pending' AND window_start IS NOT NULL AND reason IS NULL) OR "
            "(state = 'sent' AND window_start IS NOT NULL AND reason IS NULL) OR "
            "(state = 'skipped' AND window_start IS NULL AND reason IS NOT NULL)",
            name="outcome",
        ),
        Index("ix_auto_response_intents_budget", "profile_id", "window_start", "state"),
        Index("ix_auto_response_intents_due", "state", "next_attempt_at", "lease_until"),
    )

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE")
    )
    preview_id: Mapped[uuid.UUID]
    vacancy_id: Mapped[uuid.UUID]
    state: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str | None] = mapped_column(String(40))
    window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[uuid.UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutoResponseEvent(IdMixin, Base):
    __tablename__ = "auto_response_events"
    __table_args__ = (Index("ix_auto_response_events_page", "profile_id", "created_at", "id"),)

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE")
    )
    preview_id: Mapped[uuid.UUID | None]
    vacancy_id: Mapped[uuid.UUID | None]
    application_id: Mapped[uuid.UUID | None]
    reason: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AutoResponseVacancyFacts(Base):
    """Структурированные условия штатной вакансии, записываемые доверенным producer."""

    __tablename__ = "auto_response_vacancy_facts"

    vacancy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vacancies.id", ondelete="CASCADE"), primary_key=True
    )
    language: Mapped[str | None] = mapped_column(String(35))
    has_required_questions: Mapped[bool]
