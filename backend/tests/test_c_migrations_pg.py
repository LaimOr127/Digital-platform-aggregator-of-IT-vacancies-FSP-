"""Run with TEST_C_MIGRATION_URL pointing to a separate disposable PostgreSQL database."""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import POSTGRES_URL

URL = os.environ.get("TEST_C_MIGRATION_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="needs a separate disposable PostgreSQL database")
BACKEND = Path(__file__).resolve().parents[1]
C_TABLES = (
    "profile_import_requests",
    "profile_import_attempts",
    "profile_import_items",
    "profile_import_batches",
    "provider_grants",
    "oauth_intents",
    "external_identities",
)


def alembic(*args):
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL_OVERRIDE": URL},
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


async def sql(engine, query, **parameters):
    async with engine.begin() as connection:
        result = await connection.execute(text(query), parameters)
        return result.all() if result.returns_rows else []


async def test_c_migrations_existing_profile_round_trip():
    url = make_url(URL)
    if (
        url.get_backend_name() != "postgresql"
        or not url.database.endswith("_test")
        or (POSTGRES_URL and url.database == make_url(POSTGRES_URL).database)
    ):
        pytest.fail("TEST_C_MIGRATION_URL must be a separate disposable *_test PostgreSQL database")
    engine = create_async_engine(URL, hide_parameters=True)
    actor, profile, anon = (uuid.uuid4() for _ in range(3))
    data = {"actor": actor, "profile": profile, "anon": anon}
    try:
        await sql(engine, "DROP SCHEMA public CASCADE")
        await sql(engine, "CREATE SCHEMA public")
        alembic("upgrade", "0028")
        await sql(
            engine,
            """
            INSERT INTO users (
                id, email, password_hash, role, is_superadmin, is_active, email_verified
            )
            VALUES (:actor, 'legacy@example.test', '!', 'candidate', false, true, true)
        """,
            **data,
        )
        await sql(
            engine,
            """
            INSERT INTO candidate_profiles (
                id, user_id, anon_id, title, about, full_name_enc, contacts_enc, city, salary_min,
                salary_max, grade, confirmed_grade, assessment_score, work_formats, roles,
                custom_skills, verification_tier, is_hidden, show_salary, experience_years
            ) VALUES (
                :profile, :actor, :anon, 'Synthetic lead', 'Existing bio',
                'synthetic-encrypted-name', 'synthetic-encrypted-contacts', 'Moscow', 100, 150,
                'lead', 'lead', 82, '["remote"]', '["backend"]', '["Synthetic"]',
                'self_declared', true, false, 8.5
            )
        """,
            **data,
        )
        await sql(
            engine,
            """
            INSERT INTO profile_skills (profile_id, skill_id)
            SELECT :profile, id FROM skills WHERE slug = 'python'
        """,
            **data,
        )
        profile_before = await sql(
            engine,
            """
            SELECT to_jsonb(p) FROM candidate_profiles p WHERE p.id = :profile
        """,
            **data,
        )
        user_before = await sql(
            engine, "SELECT to_jsonb(u) FROM users u WHERE u.id = :actor", **data
        )
        skills_before = await sql(
            engine, "SELECT * FROM profile_skills WHERE profile_id = :profile", **data
        )
        assert len(skills_before) == 1
        heads = alembic("heads").splitlines()
        assert len(heads) == 1 and heads[0].endswith(" (head)")
        for revision in ("0029", "0030", "0031", "0032"):
            alembic("upgrade", revision)
            assert await sql(engine, "SELECT version_num FROM alembic_version") == [(revision,)]
        projected = """
            SELECT to_jsonb(p) - 'version' - 'import_provenance'
            FROM candidate_profiles p WHERE p.id = :profile
        """
        assert await sql(engine, projected, **data) == profile_before
        assert await sql(
            engine,
            """
            SELECT version, pg_typeof(version)::text, import_provenance
            FROM candidate_profiles WHERE id = :profile
        """,
            **data,
        ) == [(1, "bigint", {})]
        await sql(
            engine,
            """
            INSERT INTO profile_import_batches (id, profile_id) VALUES (:anon, :profile)
        """,
            **data,
        )
        await sql(
            engine,
            """
            INSERT INTO external_identities (id, user_id, provider, issuer, subject, linked_at)
            VALUES (:anon, :actor, 'synthetic', 'https://issuer.example.test', 'subject', now())
        """,
            **data,
        )
        await sql(
            engine,
            """
            INSERT INTO oauth_intents (
                id, actor_id, provider, issuer, purpose, browser_hash, state_hash,
                next_path, transaction_enc, expires_at
            ) VALUES (
                :anon, :actor, 'synthetic', 'https://issuer.example.test', 'link',
                'synthetic-browser-hash', 'synthetic-state-hash',
                '/vacancies/123', 'synthetic-encrypted-transaction', now() + interval '5 minutes'
            )
        """,
            **data,
        )
        identity_before = await sql(engine, "SELECT to_jsonb(i) FROM external_identities i")
        intent_before = await sql(engine, "SELECT to_jsonb(i) FROM oauth_intents i")
        rls = """
            SELECT relname, relrowsecurity FROM pg_class
            WHERE relname IN ('external_identities', 'oauth_intents') ORDER BY relname
        """
        for target, enabled in (("0033", True), ("0032", False), ("0033", True)):
            alembic("upgrade" if enabled else "downgrade", target)
            assert await sql(engine, "SELECT version_num FROM alembic_version") == [(target,)]
            assert await sql(engine, rls) == [
                ("external_identities", enabled),
                ("oauth_intents", enabled),
            ]
            assert (
                await sql(engine, "SELECT to_jsonb(i) FROM external_identities i")
                == identity_before
            )
            assert await sql(engine, "SELECT to_jsonb(i) FROM oauth_intents i") == intent_before
        await sql(engine, "UPDATE candidate_profiles SET version = 9 WHERE id = :profile", **data)
        alembic("downgrade", "0029")
        assert await sql(engine, "SELECT version_num FROM alembic_version") == [("0029",)]
        for table in C_TABLES:
            assert await sql(engine, "SELECT to_regclass(:name)", name=table) == [(None,)]
        assert (
            await sql(
                engine,
                """
            SELECT to_jsonb(p) FROM candidate_profiles p WHERE p.id = :profile
        """,
                **data,
            )
            == profile_before
        )
        alembic("upgrade", "0033")
        assert await sql(engine, "SELECT version_num FROM alembic_version") == [("0033",)]
        assert await sql(engine, projected, **data) == profile_before
        assert (
            await sql(engine, "SELECT to_jsonb(u) FROM users u WHERE u.id = :actor", **data)
            == user_before
        )
        assert (
            await sql(engine, "SELECT * FROM profile_skills WHERE profile_id = :profile", **data)
            == skills_before
        )
        assert await sql(
            engine, "SELECT version FROM candidate_profiles WHERE id = :profile", **data
        ) == [(1,)]
        assert await sql(engine, "SELECT count(*) FROM external_identities") == [(0,)]
        assert await sql(engine, "SELECT count(*) FROM profile_import_batches") == [(0,)]
    finally:
        await engine.dispose()
