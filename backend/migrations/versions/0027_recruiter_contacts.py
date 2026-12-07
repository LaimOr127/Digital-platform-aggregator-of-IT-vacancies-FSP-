"""Consent, canonical recruiter contact openings and candidate quota windows.

Revision ID: 0027
Revises: 0026
"""

import sqlalchemy as sa
from alembic import op

from migrations.rls import ROLE, UID, enable, is_postgres, policy

revision = "0027"
down_revision = "0026a"
branch_labels = None
depends_on = None

_RECIPIENTS = "contact_recipients"
_CHANNELS = "recruiter_contact_channels"
_OPENINGS = "recruiter_contact_openings"
_WINDOWS = "contact_quota_windows"
_CHANGES = "contact_timezone_changes"
_TABLES = (_RECIPIENTS, _CHANNELS, _OPENINGS, _WINDOWS, _CHANGES)
_RUNTIME = f"{ROLE} = 'contact_runtime'"
_OWN_CANDIDATE = f"candidate_id::text = {UID}"
_CANDIDATE = f"{ROLE} = 'candidate' AND {_OWN_CANDIDATE}"
_OWNER = f"""{ROLE} = 'employer' AND EXISTS (
    SELECT 1 FROM company_members m WHERE m.company_id = contact_recipients.company_id
    AND m.user_id::text = {UID}
    AND (contact_recipients.user_id = m.user_id OR
         (contact_recipients.kind = 'company_inbox' AND m.role = 'owner'))
)"""


def upgrade() -> None:
    op.create_table(
        _RECIPIENTS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column(
            "company_id",
            sa.Uuid(),
            sa.ForeignKey("employer_companies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), unique=True),
        sa.Column(
            "canonical_id", sa.Uuid(), sa.ForeignKey("contact_recipients.id", ondelete="CASCADE")
        ),
        sa.Column("accepting", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("visibility", sa.String(32), nullable=False, server_default="application"),
        sa.CheckConstraint(
            "kind IN ('recruiter', 'company_inbox')", name=op.f("ck_contact_recipients_kind")
        ),
        sa.CheckConstraint(
            "visibility IN ('vacancy', 'application')",
            name=op.f("ck_contact_recipients_visibility"),
        ),
        sa.CheckConstraint(
            "(kind = 'recruiter') = (user_id IS NOT NULL)",
            name=op.f("ck_contact_recipients_owner_kind"),
        ),
        sa.CheckConstraint(
            "canonical_id IS NULL OR canonical_id <> id",
            name=op.f("ck_contact_recipients_canonical_not_self"),
        ),
    )
    op.create_index(op.f("ix_contact_recipients_company_id"), _RECIPIENTS, ["company_id"])
    op.create_index(op.f("ix_contact_recipients_canonical_id"), _RECIPIENTS, ["canonical_id"])
    active_inbox = sa.text("kind = 'company_inbox' AND canonical_id IS NULL")
    op.create_index(
        "uq_contact_recipients_inbox",
        _RECIPIENTS,
        ["company_id"],
        unique=True,
        postgresql_where=active_inbox,
        sqlite_where=active_inbox,
    )
    op.create_table(
        _CHANNELS,
        sa.Column(
            "recipient_id",
            sa.Uuid(),
            sa.ForeignKey("contact_recipients.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("channel", sa.String(32), primary_key=True),
        sa.Column("address_enc", sa.Text(), nullable=False),
        sa.Column("show_address", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("relay_message", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notify", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint(
            "channel IN ('email', 'phone', 'telegram')",
            name=op.f("ck_recruiter_contact_channels_channel"),
        ),
    )
    op.create_table(
        _OPENINGS,
        sa.Column(
            "candidate_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "recipient_id",
            sa.Uuid(),
            sa.ForeignKey("contact_recipients.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("chargeable", sa.Boolean(), nullable=False),
    )
    op.create_index(op.f("ix_recruiter_contact_openings_recipient_id"), _OPENINGS, ["recipient_id"])
    op.create_table(
        _WINDOWS,
        sa.Column(
            "candidate_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone", sa.String(128), nullable=False),
        sa.Column("requested_timezone", sa.String(128), nullable=False),
        sa.CheckConstraint("ends_at > starts_at", name=op.f("ck_contact_quota_windows_ordered")),
    )
    op.create_table(
        _CHANGES,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "candidate_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone", sa.String(128), nullable=False),
    )
    op.create_index(op.f("ix_contact_timezone_changes_candidate_id"), _CHANGES, ["candidate_id"])
    enable(
        _TABLES,
        [
            policy("recipients_owner", _RECIPIENTS, "SELECT", _OWNER, check=False),
            policy("recipients_runtime", _RECIPIENTS, "ALL", _RUNTIME),
            policy(
                "channels_owner",
                _CHANNELS,
                "SELECT",
                f"{ROLE} = 'employer' AND EXISTS (SELECT 1 FROM contact_recipients r WHERE r.id = recipient_id)",
                check=False,
            ),
            policy("channels_runtime", _CHANNELS, "ALL", _RUNTIME),
            policy("openings_read", _OPENINGS, "SELECT", _CANDIDATE, check=False),
            policy(
                "openings_runtime_read",
                _OPENINGS,
                "SELECT",
                f"{_RUNTIME} AND {_OWN_CANDIDATE}",
                check=False,
            ),
            policy(
                "openings_runtime_insert", _OPENINGS, "INSERT", f"{_RUNTIME} AND {_OWN_CANDIDATE}"
            ),
            policy("quota_read", _WINDOWS, "SELECT", _CANDIDATE, check=False),
            policy("quota_runtime", _WINDOWS, "ALL", f"{_RUNTIME} AND {_OWN_CANDIDATE}"),
            policy("timezone_capture", _CHANGES, "INSERT", _CANDIDATE),
            policy("timezone_runtime", _CHANGES, "ALL", f"{_RUNTIME} AND {_OWN_CANDIDATE}"),
        ],
    )
    if not is_postgres():
        return
    # The lock orders timezone writes with openings, without changing the A API or service.
    op.execute("""
        CREATE FUNCTION capture_contact_timezone_change() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF coalesce(OLD.timezone, 'UTC') = coalesce(NEW.timezone, 'UTC') THEN
                    RETURN NEW;
                END IF;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM users WHERE id = NEW.user_id AND role = 'candidate') THEN
                RETURN NEW;
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended('itmatch:contact-quota:' || NEW.user_id::text, 0));
            IF EXISTS (SELECT 1 FROM contact_quota_windows WHERE candidate_id = NEW.user_id) THEN
                INSERT INTO contact_timezone_changes (candidate_id, changed_at, timezone)
                VALUES (NEW.user_id, clock_timestamp(), coalesce(NEW.timezone, 'UTC'));
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER capture_contact_timezone_change
        AFTER INSERT OR UPDATE OF timezone ON account_preferences
        FOR EACH ROW EXECUTE FUNCTION capture_contact_timezone_change()
    """)


def downgrade() -> None:
    if is_postgres():
        op.execute("DROP TRIGGER capture_contact_timezone_change ON account_preferences")
        op.execute("DROP FUNCTION capture_contact_timezone_change()")
    for table in reversed(_TABLES):
        op.drop_table(table)
