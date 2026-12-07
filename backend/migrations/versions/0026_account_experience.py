"""Add account preferences and onboarding dismissal state.

Revision ID: 0026
Revises: 0025
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.rls import ROLE, UID, disable, enable, policy

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("account_preferences", "account_onboarding")
_OWNER = f"user_id::text = {UID}"
_POLICIES = [
    policy("account_preferences_own", "account_preferences", "ALL", _OWNER),
    policy(
        "account_preferences_system_read",
        "account_preferences",
        "SELECT",
        f"{ROLE} = 'system'",
        check=False,
    ),
    policy("account_onboarding_own", "account_onboarding", "ALL", f"{_OWNER} AND role = {ROLE}"),
]


def _owner_key(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["user_id"], ["users.id"], name=op.f(f"fk_{table}_user_id_users"), ondelete="CASCADE"
    )


def upgrade() -> None:
    op.create_table(
        "account_preferences",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("locale", sa.String(2), nullable=True),
        sa.Column("locale_selected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("country", sa.String(2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=False, server_default="RUB"),
        sa.Column("timezone", sa.String(128), nullable=True),
        sa.CheckConstraint("locale IN ('ru', 'en')", name=op.f("ck_account_preferences_locale")),
        sa.CheckConstraint(
            "locale_selected OR locale IS NULL", name=op.f("ck_account_preferences_locale_selected")
        ),
        _owner_key("account_preferences"),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_account_preferences")),
    )
    op.create_table(
        "account_onboarding",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("skipped", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint(
            "role IN ('candidate', 'employer')", name=op.f("ck_account_onboarding_participant")
        ),
        _owner_key("account_onboarding"),
        sa.PrimaryKeyConstraint("user_id", "role", name=op.f("pk_account_onboarding")),
    )
    enable(_TABLES, _POLICIES)


def downgrade() -> None:
    disable(_TABLES, _POLICIES)
    op.drop_table("account_onboarding")
    op.drop_table("account_preferences")
