"""Restrict external identities and OAuth intents to their owning context.

Revision ID: 0033
Revises: 0032
"""

from collections.abc import Sequence

from migrations.rls import ROLE, UID, disable, enable, policy

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENTITIES = "external_identities"
_INTENTS = "oauth_intents"
_TABLES = (_IDENTITIES, _INTENTS)
_SCOPE = "nullif(current_setting('app.external_identity_scope', true), '')::jsonb"
_ANONYMOUS = f"coalesce({UID}, '') = '' AND coalesce({ROLE}, '') IN ('', 'anonymous')"
_INTENT_ACCESS = f"""
    actor_id::text = {UID}
    OR (
        {_ANONYMOUS}
        AND actor_id IS NULL AND purpose = 'login'
        AND id = ({_SCOPE}->>'intent_id')::uuid
        AND browser_hash = ({_SCOPE}->>'browser_hash')
    )
"""
_POLICIES = [
    policy("external_identity_owner", _IDENTITIES, "ALL", f"user_id::text = {UID}"),
    policy(
        "external_identity_verified_login",
        _IDENTITIES,
        "SELECT",
        f"""
        {_ANONYMOUS}
        AND issuer = ({_SCOPE}->>'issuer')
        AND subject = ({_SCOPE}->>'subject')
        """,
        check=False,
    ),
    policy(
        "external_identity_worker_grant",
        _IDENTITIES,
        "SELECT",
        f"""
        {ROLE} = 'system' AND EXISTS (
            SELECT 1 FROM provider_grants g
            WHERE g.id = ({_SCOPE}->>'grant_id')::uuid AND g.revoked_at IS NULL
            AND g.identity_id = external_identities.id
            AND g.user_id = external_identities.user_id
            AND g.source_code = external_identities.provider
        )
        """,
        check=False,
    ),
    policy("oauth_intent_read", _INTENTS, "SELECT", _INTENT_ACCESS, check=False),
    policy("oauth_intent_create", _INTENTS, "INSERT", _INTENT_ACCESS),
    policy("oauth_intent_update", _INTENTS, "UPDATE", _INTENT_ACCESS),
]


def upgrade() -> None:
    enable(_TABLES, _POLICIES)


def downgrade() -> None:
    disable(_TABLES, _POLICIES)
