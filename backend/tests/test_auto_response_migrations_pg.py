"""Run the 0034 → 0035 → 0034 → 0035 cycle on a separate loopback database."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.provision import provision_app_role
from app.models import Base

URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="requires disposable local PostgreSQL")
BACKEND = Path(__file__).resolve().parents[1]
DATABASE = "itmatch_auto_migration_test"


def _alembic(url, *args):
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL_OVERRIDE": url.render_as_string(hide_password=False)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _auto_schema_diff(sync_connection):
    def include_name(name, kind, parents):
        if kind == "table":
            return name.startswith("auto_response_")
        return True

    context = MigrationContext.configure(
        sync_connection, opts={"include_name": include_name, "compare_type": True}
    )
    return [
        diff for diff in compare_metadata(context, Base.metadata) if "auto_response_" in repr(diff)
    ]


async def test_auto_response_schema_roundtrip_existing_0034(pg_app_url):
    owner_url = make_url(URL)
    assert owner_url.get_backend_name() == "postgresql"
    assert owner_url.host in {"127.0.0.1", "localhost", "::1"}
    assert owner_url.database.endswith("_test") and owner_url.database != DATABASE
    owner = create_async_engine(owner_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    isolated_url = owner_url.set(database=DATABASE)
    isolated = create_async_engine(isolated_url, hide_parameters=True)
    created = False
    try:
        async with owner.connect() as connection:
            await connection.execute(text("CREATE DATABASE itmatch_auto_migration_test"))
            created = True
        assert await asyncio.to_thread(_alembic, isolated_url, "heads") == "0035 (head)"
        await asyncio.to_thread(_alembic, isolated_url, "upgrade", "0034")
        async with isolated.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO employer_companies (id, name, status) "
                    "VALUES (gen_random_uuid(), 'Synthetic migration marker', 'approved')"
                )
            )
        await asyncio.to_thread(_alembic, isolated_url, "upgrade", "head")
        async with isolated.connect() as connection:
            assert await connection.run_sync(_auto_schema_diff) == []
            versions = await connection.scalars(text("SELECT version_num FROM alembic_version"))
            assert list(versions) == ["0035"]
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_class WHERE relname LIKE 'auto_response_%' "
                        "AND relkind = 'r' AND relrowsecurity"
                    )
                )
                == 5
            )
        await asyncio.to_thread(_alembic, isolated_url, "downgrade", "0034")
        async with isolated.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == "0034"
            )
            assert (
                await connection.scalar(text("SELECT to_regclass('auto_response_intents')")) is None
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM employer_companies "
                        "WHERE name = 'Synthetic migration marker'"
                    )
                )
                == 1
            )
        await asyncio.to_thread(_alembic, isolated_url, "upgrade", "head")
        app_url = make_url(pg_app_url)
        async with isolated.begin() as connection:
            await provision_app_role(connection, app_url.username, app_url.password)
        app = create_async_engine(app_url.set(database=DATABASE), hide_parameters=True)
        try:
            async with app.connect() as connection:
                assert await connection.scalar(
                    text(
                        "SELECT NOT rolsuper AND NOT rolbypassrls FROM pg_roles "
                        "WHERE rolname = current_user"
                    )
                )
                assert await connection.scalar(
                    text(
                        "SELECT has_table_privilege("
                        "current_user, 'auto_response_intents', 'SELECT')"
                    )
                )
                assert (
                    await connection.scalar(text("SELECT count(*) FROM auto_response_intents")) == 0
                )
        finally:
            await app.dispose()
    finally:
        await isolated.dispose()
        if created:
            async with owner.connect() as connection:
                await connection.execute(text("DROP DATABASE itmatch_auto_migration_test"))
        await owner.dispose()
