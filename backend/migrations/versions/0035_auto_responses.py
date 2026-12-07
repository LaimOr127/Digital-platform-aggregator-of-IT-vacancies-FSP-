"""Internal auto-response settings, previews, intent reservations and journal.

Revision ID: 0035
Revises: 0034
"""

import sqlalchemy as sa
from alembic import op

from migrations.rls import ROLE, UID, enable, policy

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

_OWNED = (
    "auto_response_settings",
    "auto_response_previews",
    "auto_response_intents",
    "auto_response_events",
)
_FACTS = "auto_response_vacancy_facts"


def _profile(*, primary_key: bool = False) -> sa.Column:
    return sa.Column(
        "profile_id",
        sa.Uuid(),
        sa.ForeignKey("candidate_profiles.id", ondelete="CASCADE"),
        nullable=False,
        primary_key=primary_key,
    )


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), primary_key=True)


def upgrade() -> None:
    op.create_table(
        "auto_response_settings",
        _profile(primary_key=True),
        sa.Column("pending_preview_id", sa.Uuid()),
        sa.Column("active_preview_id", sa.Uuid()),
        sa.Column("window_start", sa.DateTime(timezone=True)),
        sa.Column("window_end", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "(window_start IS NULL AND window_end IS NULL) OR "
            "(window_start IS NOT NULL AND window_end IS NOT NULL AND window_start < window_end)",
            name="window",
        ),
    )
    op.create_table(
        "auto_response_previews",
        _id(),
        _profile(),
        sa.Column("profile_version", sa.BigInteger(), nullable=False),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("data_categories", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("profile_id", "id"),
    )
    op.create_index(
        "ix_auto_response_previews_profile_id", "auto_response_previews", ["profile_id"]
    )
    op.create_table(
        "auto_response_intents",
        _id(),
        _profile(),
        sa.Column("preview_id", sa.Uuid(), nullable=False),
        sa.Column("vacancy_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(40)),
        sa.Column("window_start", sa.DateTime(timezone=True)),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim_token", sa.Uuid()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("preview_id", "vacancy_id"),
        sa.ForeignKeyConstraint(
            ("profile_id", "preview_id"),
            ("auto_response_previews.profile_id", "auto_response_previews.id"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("state IN ('pending', 'sent', 'skipped')", name="state"),
        sa.CheckConstraint(
            "(claim_token IS NULL AND lease_until IS NULL) OR "
            "(state = 'pending' AND claim_token IS NOT NULL AND lease_until IS NOT NULL)",
            name="lease",
        ),
        sa.CheckConstraint(
            "(state = 'pending' AND window_start IS NOT NULL AND reason IS NULL) OR "
            "(state = 'sent' AND window_start IS NOT NULL AND reason IS NULL) OR "
            "(state = 'skipped' AND window_start IS NULL AND reason IS NOT NULL)",
            name="outcome",
        ),
    )
    op.create_index(
        "ix_auto_response_intents_budget",
        "auto_response_intents",
        ["profile_id", "window_start", "state"],
    )
    op.create_index(
        "ix_auto_response_intents_due",
        "auto_response_intents",
        ["state", "next_attempt_at", "lease_until"],
    )
    op.create_table(
        "auto_response_events",
        _id(),
        _profile(),
        sa.Column("preview_id", sa.Uuid()),
        sa.Column("vacancy_id", sa.Uuid()),
        sa.Column("application_id", sa.Uuid()),
        sa.Column("reason", sa.String(40), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_auto_response_events_page", "auto_response_events", ["profile_id", "created_at", "id"]
    )
    op.create_table(
        _FACTS,
        sa.Column(
            "vacancy_id",
            sa.Uuid(),
            sa.ForeignKey("vacancies.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("language", sa.String(35)),
        sa.Column("has_required_questions", sa.Boolean(), nullable=False),
    )
    own = (
        f"({ROLE} = 'system' OR ({ROLE} = 'candidate' AND EXISTS "
        f"(SELECT 1 FROM candidate_profiles p WHERE p.id = profile_id AND p.user_id::text = {UID})))"
    )
    enable(
        (*_OWNED, _FACTS),
        [
            *(policy(f"{table}_own", table, "ALL", own) for table in _OWNED),
            policy(
                "auto_response_facts_candidate_read",
                _FACTS,
                "SELECT",
                f"{ROLE} = 'candidate' AND EXISTS (SELECT 1 FROM vacancies v WHERE v.id = vacancy_id)",
                check=False,
            ),
            policy("auto_response_facts_system", _FACTS, "ALL", f"{ROLE} = 'system'"),
        ],
    )


def downgrade() -> None:
    for table in (_FACTS, *reversed(_OWNED)):
        op.drop_table(table)
