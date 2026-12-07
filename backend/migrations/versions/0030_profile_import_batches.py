"""Version candidate profiles and persist their import attempts.

Revision ID: 0030
Revises: 0029
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.rls import ROLE, UID, enable, policy

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "provider_grants",
    "profile_import_batches",
    "profile_import_items",
    "profile_import_attempts",
    "profile_import_requests",
)
_PROFILE_OWNER = f"""
    EXISTS (SELECT 1 FROM candidate_profiles p WHERE p.id = profile_id AND p.user_id::text = {UID})
    AND {ROLE} = 'candidate'
"""
_BATCH_OWNER = "EXISTS (SELECT 1 FROM profile_import_batches b WHERE b.id = batch_id)"
_POLICIES = [
    policy(f"{table}_owner", table, "ALL", f"({owner}) OR {ROLE} = 'system'")
    for table, owner in zip(
        _TABLES,
        (f"user_id::text = {UID}", _PROFILE_OWNER, _BATCH_OWNER, _BATCH_OWNER, _PROFILE_OWNER),
        strict=True,
    )
]


def upgrade() -> None:
    op.add_column(
        "candidate_profiles",
        sa.Column("version", sa.BigInteger(), nullable=False, server_default="1"),
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("import_provenance", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.create_table(
        "provider_grants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("source_code", sa.String(32), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("identity_id", sa.Uuid()),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_provider_grants_owner_scope", "provider_grants", ["user_id", "source_code", "scope"]
    )
    op.create_table(
        "profile_import_batches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "profile_id",
            sa.Uuid(),
            sa.ForeignKey("candidate_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_profile_import_batches_profile_id", "profile_import_batches", ["profile_id"]
    )
    op.create_table(
        "profile_import_items",
        sa.Column(
            "batch_id",
            sa.Uuid(),
            sa.ForeignKey("profile_import_batches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("item_id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
    )
    op.create_table(
        "profile_import_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("grant_id", sa.Uuid(), sa.ForeignKey("provider_grants.id")),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("error_code", sa.String(64)),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("claim_token", sa.Uuid()),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("admitted_at", sa.DateTime(timezone=True)),
        sa.Column("upload_digest", sa.String(64)),
        sa.Column("upload_media_type", sa.String(80)),
        sa.Column("upload_enc", sa.Text()),
        sa.Column("options_enc", sa.Text()),
        sa.ForeignKeyConstraint(
            ("batch_id", "item_id"),
            ("profile_import_items.batch_id", "profile_import_items.item_id"),
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_profile_import_attempts_item", "profile_import_attempts", ["batch_id", "item_id"]
    )
    op.create_index("ix_profile_import_attempts_grant_id", "profile_import_attempts", ["grant_id"])
    for name, columns, where, unique in (
        ("uq_profile_import_attempts_current", ["batch_id", "item_id"], "is_current", True),
        (
            "ix_profile_import_attempts_queued",
            ["created_at", "id"],
            "is_current AND status = 'queued'",
            False,
        ),
        (
            "ix_profile_import_attempts_expired",
            ["lease_expires_at"],
            "is_current AND status = 'running'",
            False,
        ),
    ):
        predicate = sa.text(where)
        op.create_index(
            name,
            "profile_import_attempts",
            columns,
            unique=unique,
            postgresql_where=predicate,
            sqlite_where=predicate,
        )
    op.create_table(
        "profile_import_requests",
        sa.Column(
            "profile_id",
            sa.Uuid(),
            sa.ForeignKey("candidate_profiles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("operation", sa.String(16), primary_key=True),
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
    )
    enable(_TABLES, _POLICIES)


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_table(table)
    op.drop_column("candidate_profiles", "import_provenance")
    op.drop_column("candidate_profiles", "version")
