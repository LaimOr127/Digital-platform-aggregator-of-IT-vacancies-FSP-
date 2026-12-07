"""commercial subscriptions

Revision ID: 0028
Revises: 0027
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.rls import ROLE, UID, enable, policy

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SUBJECTS = "commercial_subjects"
_CHECKOUTS = "commercial_checkouts"
_SUBSCRIPTIONS = "commercial_subscriptions"
_IMMUTABLE = (
    _SUBJECTS,
    "commercial_plan_versions",
    "commercial_prices",
    "commercial_transitions",
    "commercial_deliveries",
)
_RUNTIME = f"{ROLE} = 'billing_runtime'"
_SUBJECT_OWNER = f"""({ROLE} = 'candidate' AND candidate_id::text = {UID}) OR
    ({ROLE} = 'employer' AND EXISTS (SELECT 1 FROM company_members m
     WHERE m.user_id::text = {UID} AND m.company_id = commercial_subjects.company_id))"""
_VISIBLE_SUBJECT = "EXISTS (SELECT 1 FROM commercial_subjects s WHERE s.id = subject_id)"


def upgrade() -> None:
    op.create_table(
        "commercial_plan_versions",
        sa.Column(
            "scope",
            sa.Enum(
                "candidate_account",
                "company_org",
                name="scope",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "plan",
            sa.Enum(
                "free", "plus", name="plan", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("rights", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "version > 0", name=op.f("ck_commercial_plan_versions_positive_version")
        ),
        sa.PrimaryKeyConstraint(
            "scope", "plan", "version", name=op.f("pk_commercial_plan_versions")
        ),
    )
    op.create_table(
        "commercial_prices",
        sa.Column("id", sa.String(length=100), nullable=False),
        sa.Column(
            "scope",
            sa.Enum(
                "candidate_account",
                "company_org",
                name="scope",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "plan",
            sa.Enum(
                "free", "plus", name="plan", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("price_version", sa.Integer(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("period_days", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "amount_minor > 0 AND period_days > 0 AND price_version > 0",
            name=op.f("ck_commercial_prices_positive_price"),
        ),
        sa.ForeignKeyConstraint(
            ["scope", "plan", "plan_version"],
            [
                "commercial_plan_versions.scope",
                "commercial_plan_versions.plan",
                "commercial_plan_versions.version",
            ],
            name=op.f("fk_commercial_prices_scope_commercial_plan_versions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_commercial_prices")),
        sa.UniqueConstraint(
            "scope",
            "plan",
            "plan_version",
            "price_version",
            name=op.f("uq_commercial_prices_scope"),
        ),
    )
    op.create_table(
        "commercial_subjects",
        sa.Column("candidate_id", sa.Uuid(), nullable=True),
        sa.Column("company_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(candidate_id IS NOT NULL) <> (company_id IS NOT NULL)",
            name=op.f("ck_commercial_subjects_one_owner"),
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["users.id"],
            name=op.f("fk_commercial_subjects_candidate_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["employer_companies.id"],
            name=op.f("fk_commercial_subjects_company_id_employer_companies"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_commercial_subjects")),
        sa.UniqueConstraint("candidate_id", name=op.f("uq_commercial_subjects_candidate_id")),
        sa.UniqueConstraint("company_id", name=op.f("uq_commercial_subjects_company_id")),
    )
    op.create_table(
        "commercial_checkouts",
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("price_id", sa.String(length=100), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_commercial_checkouts_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["price_id"],
            ["commercial_prices.id"],
            name=op.f("fk_commercial_checkouts_price_id_commercial_prices"),
        ),
        sa.ForeignKeyConstraint(
            ["subject_id"],
            ["commercial_subjects.id"],
            name=op.f("fk_commercial_checkouts_subject_id_commercial_subjects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_commercial_checkouts")),
        sa.UniqueConstraint(
            "subject_id",
            "actor_id",
            "idempotency_key",
            name=op.f("uq_commercial_checkouts_subject_id"),
        ),
    )
    op.create_index(
        op.f("ix_commercial_checkouts_actor_id"), "commercial_checkouts", ["actor_id"], unique=False
    )
    op.create_index(
        op.f("ix_commercial_checkouts_created_at"),
        "commercial_checkouts",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_commercial_checkouts_price_id"), "commercial_checkouts", ["price_id"], unique=False
    )
    op.create_table(
        "commercial_transitions",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("checkout_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "activated",
                "renewed",
                "downgraded",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(kind = 'downgraded') = (period_end IS NULL)",
            name=op.f("ck_commercial_transitions_paid_period"),
        ),
        sa.CheckConstraint(
            "sequence > 0", name=op.f("ck_commercial_transitions_positive_sequence")
        ),
        sa.ForeignKeyConstraint(
            ["checkout_id"],
            ["commercial_checkouts.id"],
            name=op.f("fk_commercial_transitions_checkout_id_commercial_checkouts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["subject_id"],
            ["commercial_subjects.id"],
            name=op.f("fk_commercial_transitions_subject_id_commercial_subjects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_commercial_transitions")),
        sa.UniqueConstraint(
            "subject_id", "sequence", name=op.f("uq_commercial_transitions_subject_id")
        ),
    )
    op.create_index(
        op.f("ix_commercial_transitions_checkout_id"),
        "commercial_transitions",
        ["checkout_id"],
        unique=False,
    )
    op.create_table(
        "commercial_deliveries",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("transition_id", sa.String(length=128), nullable=False),
        sa.ForeignKeyConstraint(
            ["transition_id"],
            ["commercial_transitions.id"],
            name=op.f("fk_commercial_deliveries_transition_id_commercial_transitions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_commercial_deliveries")),
    )
    op.create_index(
        op.f("ix_commercial_deliveries_transition_id"),
        "commercial_deliveries",
        ["transition_id"],
        unique=False,
    )
    op.create_table(
        "commercial_subscriptions",
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("transition_id", sa.String(length=128), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["subject_id"],
            ["commercial_subjects.id"],
            name=op.f("fk_commercial_subscriptions_subject_id_commercial_subjects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transition_id"],
            ["commercial_transitions.id"],
            name=op.f("fk_commercial_subscriptions_transition_id_commercial_transitions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("subject_id", name=op.f("pk_commercial_subscriptions")),
        sa.UniqueConstraint(
            "transition_id", name=op.f("uq_commercial_subscriptions_transition_id")
        ),
    )
    policies = [
        policy("commercial_subject_read", _SUBJECTS, "SELECT", _SUBJECT_OWNER, check=False),
        policy(
            "commercial_subscription_read", _SUBSCRIPTIONS, "SELECT", _VISIBLE_SUBJECT, check=False
        ),
        policy(
            "commercial_checkout_read",
            _CHECKOUTS,
            "SELECT",
            f"actor_id::text = {UID} AND {_VISIBLE_SUBJECT}",
            check=False,
        ),
    ]
    for table in (*_IMMUTABLE, _CHECKOUTS, _SUBSCRIPTIONS):
        policies.extend(
            (
                policy(f"{table}_runtime_read", table, "SELECT", _RUNTIME, check=False),
                policy(f"{table}_runtime_insert", table, "INSERT", _RUNTIME),
            )
        )
    for table in (_CHECKOUTS, _SUBSCRIPTIONS):
        policies.append(policy(f"{table}_runtime_update", table, "UPDATE", _RUNTIME))
    enable((*_IMMUTABLE, _CHECKOUTS, _SUBSCRIPTIONS), policies)


def downgrade() -> None:
    op.drop_table("commercial_subscriptions")
    op.drop_index(
        op.f("ix_commercial_deliveries_transition_id"), table_name="commercial_deliveries"
    )
    op.drop_table("commercial_deliveries")
    op.drop_index(
        op.f("ix_commercial_transitions_checkout_id"), table_name="commercial_transitions"
    )
    op.drop_table("commercial_transitions")
    op.drop_index(op.f("ix_commercial_checkouts_price_id"), table_name="commercial_checkouts")
    op.drop_index(op.f("ix_commercial_checkouts_created_at"), table_name="commercial_checkouts")
    op.drop_index(op.f("ix_commercial_checkouts_actor_id"), table_name="commercial_checkouts")
    op.drop_table("commercial_checkouts")
    op.drop_table("commercial_subjects")
    op.drop_table("commercial_prices")
    op.drop_table("commercial_plan_versions")
