import uuid
from typing import Literal

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin

type AccountLocale = Literal["ru", "en"]

DEFAULT_CURRENCY = "RUB"
DEFAULT_TIMEZONE = "UTC"


class AccountPreferences(Base):
    __tablename__ = "account_preferences"
    __table_args__ = (
        CheckConstraint("locale IN ('ru', 'en')", name="locale"),
        CheckConstraint("locale_selected OR locale IS NULL", name="locale_selected"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    locale: Mapped[AccountLocale | None] = mapped_column(String(2))
    # Explicit auto (NULL) must also win against a subsequent guest locale import.
    locale_selected: Mapped[bool] = mapped_column(server_default=false())
    country: Mapped[str | None] = mapped_column(String(2))
    currency: Mapped[str] = mapped_column(String(3), server_default=DEFAULT_CURRENCY)
    timezone: Mapped[str | None] = mapped_column(String(128))


class AccountOnboarding(Base):
    __tablename__ = "account_onboarding"
    __table_args__ = (CheckConstraint("role IN ('candidate', 'employer')", name="participant"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(32), primary_key=True)
    skipped: Mapped[bool] = mapped_column(server_default=false())


class AccountOnboardingEvent(IdMixin, Base):
    __tablename__ = "account_onboarding_events"
    __table_args__ = (
        CheckConstraint(
            "(action = 'application_answer_opened' AND company_id IS NULL) OR "
            "(action = 'vacancy_link_copied' AND company_id IS NOT NULL)",
            name="action_scope",
        ),
        Index(
            "uq_account_onboarding_events_candidate",
            "user_id",
            "action",
            unique=True,
            postgresql_where=text("company_id IS NULL"),
            sqlite_where=text("company_id IS NULL"),
        ),
        Index(
            "uq_account_onboarding_events_employer",
            "company_id",
            "user_id",
            "action",
            unique=True,
            postgresql_where=text("company_id IS NOT NULL"),
            sqlite_where=text("company_id IS NOT NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(32))
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("employer_companies.id", ondelete="CASCADE")
    )
