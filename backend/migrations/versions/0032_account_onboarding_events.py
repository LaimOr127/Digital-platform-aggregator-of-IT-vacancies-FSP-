"""Store scoped onboarding action confirmations.

Revision ID: 0032
Revises: 0031
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.rls import ROLE, UID, disable, enable, policy

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "account_onboarding_events"
_SCOPE = f"""
    user_id::text = {UID} AND (
        ({ROLE} = 'candidate' AND action = 'application_answer_opened') OR
        ({ROLE} = 'employer' AND action = 'vacancy_link_copied' AND EXISTS (
            SELECT 1 FROM company_members m
            WHERE m.user_id = {_TABLE}.user_id AND m.company_id = {_TABLE}.company_id
        ))
    )
"""
_POLICIES = [
    policy(f"{_TABLE}_read", _TABLE, "SELECT", _SCOPE, check=False),
    policy(f"{_TABLE}_insert", _TABLE, "INSERT", _SCOPE),
]


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_onboarding_events")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_account_onboarding_events_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["employer_companies.id"],
            name=op.f("fk_account_onboarding_events_company_id_employer_companies"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "(action = 'application_answer_opened' AND company_id IS NULL) OR "
            "(action = 'vacancy_link_copied' AND company_id IS NOT NULL)",
            name=op.f("ck_account_onboarding_events_action_scope"),
        ),
    )
    candidate = sa.text("company_id IS NULL")
    employer = sa.text("company_id IS NOT NULL")
    op.create_index(
        "uq_account_onboarding_events_candidate",
        _TABLE,
        ["user_id", "action"],
        unique=True,
        postgresql_where=candidate,
        sqlite_where=candidate,
    )
    op.create_index(
        "uq_account_onboarding_events_employer",
        _TABLE,
        ["company_id", "user_id", "action"],
        unique=True,
        postgresql_where=employer,
        sqlite_where=employer,
    )
    enable((_TABLE,), _POLICIES)


def downgrade() -> None:
    disable((_TABLE,), _POLICIES)
    op.drop_table(_TABLE)
