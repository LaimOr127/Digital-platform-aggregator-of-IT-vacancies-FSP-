"""Exercise D against the real predecessor migrations in a separate local database."""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

URL = os.environ.get("TEST_D_MIGRATION_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="requires disposable TEST_D_MIGRATION_URL")
BACKEND = Path(__file__).resolve().parents[1]
PREDECESSOR = "0033"
HEAD = "0034"
POLICIES = """
    SELECT tablename, policyname, permissive, cmd, qual, with_check
    FROM pg_policies WHERE schemaname = 'public' AND policyname <> 'client_api_projection'
      AND tablename NOT LIKE 'client_api_%' ORDER BY tablename, policyname
"""


def _alembic(*args):
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL_OVERRIDE": URL},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


async def _sql(engine, statement, **params):
    async with engine.begin() as connection:
        result = await connection.execute(text(statement), params)
        return result.all() if result.returns_rows else []


async def test_d_empty_and_populated_upgrade_downgrade_restore():
    url = make_url(URL)
    domain_url = os.environ.get("TEST_POSTGRES_URL")
    c_url = os.environ.get("TEST_C_MIGRATION_URL")
    assert url.get_backend_name() == "postgresql"
    assert url.host in {"127.0.0.1", "localhost", "::1"}
    assert url.database.endswith("_test")
    assert url.database not in {make_url(other).database for other in (domain_url, c_url) if other}
    assert _alembic("heads") == "0034 (head)"
    engine = create_async_engine(URL, hide_parameters=True)
    try:
        await _sql(engine, "DROP SCHEMA public CASCADE")
        await _sql(engine, "CREATE SCHEMA public")
        _alembic("upgrade", "head")
        assert await _sql(engine, "SELECT version_num FROM alembic_version") == [(HEAD,)]
        _alembic("downgrade", PREDECESSOR)

        actor, company, vacancy, profile, anon, application, fact, identity, subject, audit = (
            uuid.uuid4() for _ in range(10)
        )
        await _sql(
            engine,
            """
            INSERT INTO users
              (id, email, password_hash, role, is_superadmin, is_active, email_verified)
            VALUES (:actor, 'd-migration@example.test', 'synthetic', 'candidate', false, true, true)
            """,
            actor=actor,
        )
        await _sql(
            engine,
            "INSERT INTO employer_companies (id, name, status) "
            "VALUES (:id, 'Synthetic', 'approved')",
            id=company,
        )
        await _sql(
            engine,
            """
            INSERT INTO vacancies
              (id, company_id, title, description, grade, work_format, salary_min, salary_max,
               status, first_publication_pending)
            VALUES (:id, :company, 'Synthetic historic vacancy', '', 'middle', 'remote', 1, 2,
                    'draft', true)
            """,
            id=vacancy,
            company=company,
        )
        await _sql(
            engine,
            """
            INSERT INTO candidate_profiles (id, user_id, anon_id, verification_tier, is_hidden)
            VALUES (:id, :actor, :anon, 'self_declared', false)
            """,
            id=profile,
            actor=actor,
            anon=anon,
        )
        await _sql(
            engine,
            """
            INSERT INTO applications
              (id, company_id, profile_id, vacancy_id, direction, status, company_name, title,
               description, grade, work_format, salary_min, salary_max, message, expires_at)
            VALUES (:id, :company, :profile, :vacancy, 'response', 'accepted', 'Synthetic',
                    'Synthetic historic application', '', 'middle', 'remote', 1, 2, '', now())
            """,
            id=application,
            company=company,
            profile=profile,
            vacancy=vacancy,
        )
        await _sql(
            engine,
            "INSERT INTO commercial_subjects (id, candidate_id) VALUES (:id, :actor)",
            id=subject,
            actor=actor,
        )
        await _sql(
            engine,
            """
            INSERT INTO account_onboarding_events (id, user_id, action)
            VALUES (:id, :actor, 'application_answer_opened')
            """,
            id=fact,
            actor=actor,
        )
        await _sql(
            engine,
            """
            INSERT INTO external_identities (id, user_id, provider, issuer, subject, linked_at)
            VALUES (:id, :actor, 'fixture', 'https://issuer.example.test', 'synthetic', now())
            """,
            id=identity,
            actor=actor,
        )
        before = await _sql(engine, POLICIES)
        assert any(policy[1] == "external_identity_owner" for policy in before)
        assert any(policy[1] == "account_onboarding_events_read" for policy in before)

        _alembic("upgrade", "head")
        assert await _sql(engine, "SELECT version_num FROM alembic_version") == [(HEAD,)]
        assert await _sql(engine, "SELECT is_itmatch_native FROM vacancies") == [(False,)]
        assert await _sql(engine, "SELECT is_itmatch_native FROM applications") == [(False,)]
        await _sql(
            engine, "UPDATE vacancies SET is_itmatch_native = true WHERE id = :id", id=vacancy
        )
        await _sql(
            engine,
            "INSERT INTO client_api_entitlements (subject_id, version, generation) "
            "VALUES (:id, 1, 1)",
            id=subject,
        )
        await _sql(
            engine,
            "INSERT INTO client_api_daily_usage (subject_id, day, used) "
            "VALUES (:id, current_date, 1)",
            id=subject,
        )
        key_id = uuid.uuid4()
        await _sql(
            engine,
            """
            INSERT INTO client_api_keys
              (id, subject_id, actor_id, secret_hash, scopes, grant_generation,
               created_at, expires_at)
            VALUES (:id, :subject, :actor, :digest, 1, 1, now(), now() + interval '1 day')
            """,
            id=key_id,
            subject=subject,
            actor=actor,
            digest="0" * 64,
        )
        await _sql(
            engine,
            """
            INSERT INTO client_api_read_receipts
              (key_id, request_id, subject_id, scope, page_limit, page_offset, remaining,
               resets_at, expires_at)
            VALUES (:key, :request, :subject, 1, 50, 0, 1, now(), now() + interval '1 day')
            """,
            key=key_id,
            request=uuid.uuid4(),
            subject=subject,
        )
        await _sql(
            engine,
            "INSERT INTO audit_log (id, action, meta) VALUES (:id, 'client_api.read', '{}')",
            id=audit,
        )

        _alembic("downgrade", PREDECESSOR)
        assert await _sql(engine, "SELECT version_num FROM alembic_version") == [(PREDECESSOR,)]
        assert await _sql(
            engine,
            "SELECT to_regclass('client_api_keys'), to_regclass('client_api_entitlements'), "
            "to_regclass('client_api_daily_usage'), to_regclass('client_api_read_receipts')",
        ) == [(None, None, None, None)]
        assert await _sql(engine, POLICIES) == before
        _alembic("upgrade", "head")

        assert await _sql(engine, "SELECT version_num FROM alembic_version") == [(HEAD,)]
        assert await _sql(engine, POLICIES) == before
        assert await _sql(
            engine, "SELECT id, first_publication_pending, is_itmatch_native FROM vacancies"
        ) == [(vacancy, True, False)]
        assert await _sql(engine, "SELECT id, vacancy_id, is_itmatch_native FROM applications") == [
            (application, vacancy, False)
        ]
        assert await _sql(engine, "SELECT id FROM users") == [(actor,)]
        assert await _sql(engine, "SELECT id, version FROM candidate_profiles") == [(profile, 1)]
        assert await _sql(engine, "SELECT id FROM commercial_subjects") == [(subject,)]
        assert await _sql(engine, "SELECT id FROM account_onboarding_events") == [(fact,)]
        assert await _sql(engine, "SELECT id FROM external_identities") == [(identity,)]
        assert await _sql(engine, "SELECT id FROM audit_log") == [(audit,)]
        assert await _sql(
            engine,
            "SELECT (SELECT count(*) FROM client_api_keys), "
            "(SELECT count(*) FROM client_api_entitlements), "
            "(SELECT count(*) FROM client_api_daily_usage), "
            "(SELECT count(*) FROM client_api_read_receipts)",
        ) == [(0, 0, 0, 0)]
    finally:
        await engine.dispose()
