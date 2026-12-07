"""Store client API add-on rights, revocable keys and owner-scoped daily quota.

Revision ID: 0034
Revises: 0033

Downgrade drops D's grants, key hashes, counters, read receipts and origin markers. The
append-only audit remains. To preserve D state, take a consistent backup before
downgrade. Otherwise reapply 0034, regrant through trusted transitions, and
issue new keys. Restore origin markers only from verified source records.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.rls import ROLE, UID, enable, is_postgres, policy

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KEYS = "client_api_keys"
_ENTITLEMENTS = "client_api_entitlements"
_USAGE = "client_api_daily_usage"
_RECEIPTS = "client_api_read_receipts"
_TABLES = (_KEYS, _ENTITLEMENTS, _USAGE, _RECEIPTS)
_KEY_ID = "current_setting('app.client_api_key_id', true)"
_SUBJECT_ID = "current_setting('app.client_api_subject_id', true)"
_OPERATION = "current_setting('app.client_api_operation', true)"
_OWNER_ID = "current_setting('app.client_api_owner_id', true)"
_ORDINARY = f"COALESCE({_OPERATION}, '') = ''"
_SAME_SUBJECT = f"subject_id::text = {_SUBJECT_ID}"
_MANAGER = f"""({_SAME_SUBJECT}) AND EXISTS (
    SELECT 1 FROM commercial_subjects s WHERE s.id = subject_id AND (
        ({ROLE} = 'candidate' AND s.candidate_id::text = {UID})
        OR ({ROLE} = 'employer' AND EXISTS (
            SELECT 1 FROM company_members m
            WHERE m.company_id = s.company_id AND m.user_id::text = {UID} AND m.role = 'owner'
        ))
    )
)"""
_OWNER = f"""({_MANAGER}) AND EXISTS (
    SELECT 1 FROM users u WHERE u.id::text = {UID} AND u.is_active AND u.role = {ROLE}
)"""
_MANAGE = f"({_OWNER}) AND ({_ORDINARY})"
_READ = f"({_OWNER}) AND ({_OPERATION} IN ('1', '2', '4', '8'))"
_LOOKUP = f"{ROLE} = 'client_api_lookup' AND id::text = {_KEY_ID}"
_BILLING = f"{ROLE} = 'billing_runtime' AND ({_SAME_SUBJECT})"
_RECEIPT_READ = f"({_READ}) AND key_id::text = {_KEY_ID}"
_RECEIPT_CLEANUP = f"""({_MANAGE}) AND (
    expires_at <= clock_timestamp() OR EXISTS (
        SELECT 1 FROM client_api_keys k WHERE k.id = key_id AND k.revoked_at IS NOT NULL
    )
)"""
_ISSUE = f"""({_MANAGE}) AND actor_id::text = {UID} AND (
    ({ROLE} = 'candidate' AND membership_id IS NULL)
    OR ({ROLE} = 'employer' AND EXISTS (
        SELECT 1 FROM company_members m JOIN commercial_subjects s ON s.company_id = m.company_id
        WHERE m.id = membership_id AND m.user_id::text = {UID} AND s.id = subject_id
    ))
)"""
_OWN_PROFILE = f"user_id::text = {_OWNER_ID} AND user_id::text = {UID}"
_CANDIDATE_APPLICATION = f"EXISTS (SELECT 1 FROM candidate_profiles p WHERE p.id = profile_id AND p.user_id::text = {UID} AND p.user_id::text = {_OWNER_ID})"
_OWN_COMPANY = f"company_id::text = {_OWNER_ID} AND EXISTS (SELECT 1 FROM company_members m WHERE m.company_id::text = {_OWNER_ID} AND m.user_id::text = {UID} AND m.role = 'owner')"
_PROJECTIONS = {
    "candidate_profiles": f"{_OPERATION} IN ('1', '2') AND ({_OWN_PROFILE})",
    "applications": (
        "is_itmatch_native IS TRUE AND ("
        f"({_OPERATION} = '2' AND {_CANDIDATE_APPLICATION}) OR "
        f"({_OPERATION} = '8' AND ({_OWN_COMPANY})))"
    ),
    "vacancies": (
        "is_itmatch_native IS TRUE AND ("
        f"({_OPERATION} IN ('4', '8') AND ({_OWN_COMPANY})) OR "
        f"({_OPERATION} = '2' AND EXISTS (SELECT 1 FROM applications a "
        "WHERE a.vacancy_id = vacancies.id AND a.company_id = vacancies.company_id)))"
    ),
}


def upgrade() -> None:
    for table in ("vacancies", "applications"):
        op.add_column(
            table,
            sa.Column("is_itmatch_native", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    op.create_table(
        _ENTITLEMENTS,
        sa.Column(
            "subject_id",
            sa.Uuid(),
            sa.ForeignKey("commercial_subjects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column(
            "billing_transition_id",
            sa.String(128),
            sa.ForeignKey("commercial_transitions.id", ondelete="SET NULL"),
            index=True,
        ),
        sa.Column("valid_until", sa.DateTime(timezone=True)),
        sa.CheckConstraint("generation > 0 AND version >= generation", name="valid_version"),
    )
    op.create_table(
        _KEYS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "subject_id",
            sa.Uuid(),
            sa.ForeignKey("commercial_subjects.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        ),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
        ),
        sa.Column(
            "membership_id",
            sa.Uuid(),
            sa.ForeignKey("company_members.id", ondelete="SET NULL"),
            index=True,
        ),
        sa.Column("secret_hash", sa.String(64), nullable=False),
        sa.Column("scopes", sa.SmallInteger(), nullable=False),
        sa.Column("grant_generation", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("id", "subject_id"),
        sa.CheckConstraint("scopes BETWEEN 1 AND 15", name="valid_scopes"),
        sa.CheckConstraint("grant_generation > 0", name="valid_generation"),
        sa.CheckConstraint("expires_at > created_at", name="valid_lifetime"),
    )
    op.create_table(
        _USAGE,
        sa.Column(
            "subject_id",
            sa.Uuid(),
            sa.ForeignKey("commercial_subjects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("used", sa.Integer(), nullable=False),
        sa.CheckConstraint("used > 0", name="positive_usage"),
    )
    op.create_table(
        _RECEIPTS,
        sa.Column("key_id", sa.Uuid(), primary_key=True),
        sa.Column("request_id", sa.Uuid(), primary_key=True),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.SmallInteger(), nullable=False),
        sa.Column("resource_id", sa.Uuid()),
        sa.Column("page_limit", sa.Integer(), nullable=False),
        sa.Column("page_offset", sa.BigInteger(), nullable=False),
        sa.Column("remaining", sa.Integer(), nullable=False),
        sa.Column("resets_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["key_id", "subject_id"],
            ["client_api_keys.id", "client_api_keys.subject_id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("scope IN (1, 2, 4, 8)", name="valid_scope"),
        sa.CheckConstraint("page_limit BETWEEN 1 AND 100 AND page_offset >= 0", name="valid_page"),
        sa.CheckConstraint("remaining >= 0", name="valid_remaining"),
    )
    op.create_index(
        "ix_client_api_read_receipts_subject_expiry", _RECEIPTS, ["subject_id", "expires_at"]
    )
    enable(
        _TABLES,
        [
            policy("client_api_key_manage_read", _KEYS, "SELECT", _MANAGE, check=False),
            policy("client_api_key_issue", _KEYS, "INSERT", _ISSUE),
            policy("client_api_key_revoke", _KEYS, "UPDATE", _MANAGE),
            policy("client_api_key_lookup", _KEYS, "SELECT", _LOOKUP, check=False),
            (
                "client_api_key_lock",
                _KEYS,
                f"CREATE POLICY client_api_key_lock ON {_KEYS} FOR UPDATE USING ({_LOOKUP}) "
                "WITH CHECK (false)",
            ),
            policy(
                "client_api_entitlement_read",
                _ENTITLEMENTS,
                "SELECT",
                f"({_OWNER}) OR ({_BILLING})",
                check=False,
            ),
            policy("client_api_entitlement_grant", _ENTITLEMENTS, "INSERT", _BILLING),
            policy("client_api_entitlement_transition", _ENTITLEMENTS, "UPDATE", _BILLING),
            policy("client_api_usage_read", _USAGE, "SELECT", _READ, check=False),
            policy("client_api_usage_consume", _USAGE, "INSERT", _READ),
            policy("client_api_usage_increment", _USAGE, "UPDATE", _READ),
            policy("client_api_receipt_read", _RECEIPTS, "SELECT", _RECEIPT_READ, check=False),
            policy(
                "client_api_receipt_record",
                _RECEIPTS,
                "INSERT",
                f"({_RECEIPT_READ}) AND scope::text = {_OPERATION}",
            ),
            policy(
                "client_api_receipt_cleanup_view",
                _RECEIPTS,
                "SELECT",
                _RECEIPT_CLEANUP,
                check=False,
            ),
            policy(
                "client_api_receipt_cleanup", _RECEIPTS, "DELETE", _RECEIPT_CLEANUP, check=False
            ),
        ],
    )
    if is_postgres():
        for table, predicate in _PROJECTIONS.items():
            op.execute(
                f"CREATE POLICY client_api_projection ON {table} AS RESTRICTIVE FOR SELECT "
                f"USING (({_ORDINARY}) OR ({predicate}))"
            )


def downgrade() -> None:
    if is_postgres():
        for table in _PROJECTIONS:
            op.execute(f"DROP POLICY client_api_projection ON {table}")
    for table in reversed(_TABLES):
        op.drop_table(table)
    for table in ("applications", "vacancies"):
        op.drop_column(table, "is_itmatch_native")
