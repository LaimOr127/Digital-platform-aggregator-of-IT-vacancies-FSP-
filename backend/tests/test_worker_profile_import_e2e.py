"""Isolated PostgreSQL 16 acceptance checks for the durable import worker.

Set ITMATCH_WORKER_TEST_PG_BIN to the directory containing initdb and pg_ctl.
The fixture makes and tears down its own cluster, database and application role.
"""

import asyncio
import os
import runpy
import secrets
import socket
import subprocess
import sys
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import asyncpg
import httpx
import pytest
from sqlalchemy import URL, select, text

from app.core.crypto import FieldCipher
from app.db.session import Database
from app.models import CandidateProfile, FspLink
from app.services.profile_import_batch import (
    ProfileImportBatchService,
    ProviderGrantService,
    QueuedAttempt,
)

if __name__ != "__main__":
    from tests.resume_files import docx
    from tests.test_profile_import_batch_pg import make_batch, read_batch, scoped, seed_profile

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_LOOPBACK = "127.0.0.1"
_DATABASE = "itmatch_worker_test"
_OWNER_ROLE = "worker_test_owner"
_APP_ROLE = "itmatch_app"
_FSP_CITY = "Казань"


def _process_env() -> dict[str, str]:
    return {
        key: os.environ[key]
        for key in (
            "APPDATA",
            "COMSPEC",
            "LOCALAPPDATA",
            "PATH",
            "SYSTEMDRIVE",
            "SYSTEMROOT",
            "TEMP",
            "TMP",
            "USERDOMAIN",
            "USERNAME",
            "USERPROFILE",
            "WINDIR",
        )
        if key in os.environ
    }


def _bin(directory: Path, name: str) -> Path:
    return directory / (f"{name}.exe" if os.name == "nt" else name)


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind((_LOOPBACK, 0))
        return listener.getsockname()[1]


async def _wait_for[T](condition: Callable[[], Awaitable[T]], description: str) -> T:
    try:
        async with asyncio.timeout(90):
            while True:
                if observed := await condition():
                    return observed
                await asyncio.sleep(0.05)
    except TimeoutError:
        pytest.fail(f"timed out waiting for {description}")


@dataclass(frozen=True)
class _WorkerDatabase:
    port: int
    owner_password: str = field(repr=False)
    app_password: str = field(repr=False)
    field_key: str = field(default_factory=lambda: secrets.token_hex(32), repr=False)

    def app_database(self) -> Database:
        url = URL.create(
            "postgresql+asyncpg",
            username=_APP_ROLE,
            password=self.app_password,
            host=_LOOPBACK,
            port=self.port,
            database=_DATABASE,
        )
        return Database(url.render_as_string(hide_password=False))

    async def connect_owner(self, database: str = _DATABASE) -> asyncpg.Connection:
        return await asyncpg.connect(
            host=_LOOPBACK,
            port=self.port,
            database=database,
            user=_OWNER_ROLE,
            password=self.owner_password,
        )

    async def connect_app(self) -> asyncpg.Connection:
        return await asyncpg.connect(
            host=_LOOPBACK,
            port=self.port,
            database=_DATABASE,
            user=_APP_ROLE,
            password=self.app_password,
        )

    def env(self) -> dict[str, str]:
        return {
            **_process_env(),
            "APP_ENV": "test",
            "DB_HOST": _LOOPBACK,
            "DB_PORT": str(self.port),
            "DB_NAME": _DATABASE,
            "APP_DB_USER": _APP_ROLE,
            "APP_DB_PASSWORD": self.app_password,
            "FIELD_ENCRYPTION_KEY": self.field_key,
        }

    async def create_database(self) -> None:
        conn = await self.connect_owner("postgres")
        try:
            await conn.execute("CREATE DATABASE itmatch_worker_test")
        finally:
            await conn.close()

    def migrate_and_provision(self) -> None:
        owner_url = URL.create(
            "postgresql+asyncpg",
            username=_OWNER_ROLE,
            password=self.owner_password,
            host=_LOOPBACK,
            port=self.port,
            database=_DATABASE,
        )
        env = {
            **self.env(),
            "DATABASE_URL_OVERRIDE": owner_url.render_as_string(hide_password=False),
        }
        for module in (["alembic", "upgrade", "head"], ["app.db.provision"]):
            subprocess.run(
                [sys.executable, "-m", *module],
                cwd=_BACKEND_DIR,
                env=env,
                check=True,
                timeout=120,
            )


@pytest.fixture(scope="module")
def worker_database():
    bin_dir = os.environ.get("ITMATCH_WORKER_TEST_PG_BIN")
    if not bin_dir:
        pytest.skip("set ITMATCH_WORKER_TEST_PG_BIN for the isolated PostgreSQL 16 worker tests")
    pg_ctl = _bin(Path(bin_dir).resolve(strict=True), "pg_ctl")
    initdb = _bin(pg_ctl.parent, "initdb")
    env = _process_env()
    version = subprocess.check_output([pg_ctl, "--version"], env=env, text=True, timeout=10)
    assert version.startswith("pg_ctl (PostgreSQL) 16.")
    database = _WorkerDatabase(_free_port(), secrets.token_hex(16), secrets.token_hex(16))

    with TemporaryDirectory(prefix="itmatch-worker-pg16-") as temp_dir:
        root = Path(temp_dir)
        data = root / "db"
        password_file = root / "init-password"
        password_file.write_text(database.owner_password + "\n", encoding="ascii")
        try:
            subprocess.run(
                [
                    initdb,
                    "-D",
                    data,
                    "-U",
                    _OWNER_ROLE,
                    "--no-locale",
                    "--encoding=UTF8",
                    "--auth=scram-sha-256",
                    "--no-instructions",
                    "--no-sync",
                    f"--pwfile={password_file}",
                ],
                env=env,
                check=True,
                timeout=180,
            )
        finally:
            password_file.unlink()

        with (data / "postgresql.conf").open("a", encoding="ascii") as config:
            config.write(
                f"\nlisten_addresses = '{_LOOPBACK}'\nport = {database.port}\n"
                "unix_socket_directories = ''\n"
            )

        # A unique data directory makes status and stop target only this cluster.
        control = [pg_ctl, "-D", data]
        try:
            log = root / "postgres.log"
            start = subprocess.run(
                [
                    *control,
                    "-l",
                    log,
                    "-w",
                    "-t",
                    "15",
                    "start",
                ],
                env=env,
                check=False,
                timeout=20,
            )
            assert start.returncode == 0, log.read_text(encoding="utf-8", errors="replace")
            asyncio.run(database.create_database())
            database.migrate_and_provision()
            yield database
        finally:
            stopped = subprocess.run(
                [*control, "status"], env=env, capture_output=True, check=False, timeout=10
            )
            if stopped.returncode == 0:
                subprocess.run(
                    [*control, "-w", "-t", "40", "-m", "immediate", "stop"],
                    env=env,
                    check=True,
                    timeout=45,
                )
            assert (
                subprocess.run(
                    [*control, "status"], env=env, capture_output=True, check=False, timeout=10
                ).returncode
                == 3
            )


@contextmanager
def _worker(database: _WorkerDatabase, directory: Path, name: str, *gates: str):
    root = directory / name
    root.mkdir()
    for gate in gates:
        (root / f"{gate}.hold").touch()
    with (root / "worker.log").open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "tests.test_worker_profile_import_e2e", str(root)],
            cwd=_BACKEND_DIR,
            env={
                **database.env(),
                "FSP_API_KEY": secrets.token_hex(32),
                "FSP_BASE_URL": "https://worker-fsp.example.invalid",
                "PYTHONUNBUFFERED": "1",
                "PYTHONIOENCODING": "utf-8",
            },
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            yield _WorkerRun(process, root)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)


@dataclass(frozen=True)
class _WorkerRun:
    process: subprocess.Popen
    root: Path

    async def observed(self, stage: str) -> str:
        marker = self.root / stage

        async def read() -> str | None:
            assert self.process.poll() is None, f"worker exited, see {self.root / 'worker.log'}"
            return marker.read_text(encoding="ascii") if marker.is_file() else None

        return await _wait_for(read, f"{self.root.name} {stage}")

    def release(self, stage: str) -> None:
        (self.root / f"{stage}.hold").unlink()

    def requests(self) -> list[str]:
        log = self.root / "fsp-requests.log"
        return log.read_text(encoding="ascii").splitlines() if log.is_file() else []


@pytest.fixture
async def imports(worker_database):
    db = worker_database.app_database()
    try:
        yield db, FieldCipher(worker_database.field_key)
    finally:
        await db.dispose()


async def test_worker_starts_with_provisioned_application_role(worker_database, tmp_path):
    conn = await worker_database.connect_app()
    try:
        role = await conn.fetchrow(
            "SELECT current_user AS name, rolsuper, rolbypassrls FROM pg_roles "
            "WHERE rolname = current_user"
        )
        assert tuple(role) == (_APP_ROLE, False, False)
        assert conn.get_server_version().major == 16
        assert await conn.fetchval("SHOW fsync") == "on"
        assert await conn.fetchval("SHOW synchronous_commit") == "on"
        with _worker(worker_database, tmp_path, "stock-worker") as worker:

            async def connected() -> bool:
                assert worker.process.poll() is None
                return (
                    await conn.fetchval(
                        "SELECT count(*) FROM pg_stat_activity WHERE usename = current_user"
                    )
                    >= 2
                )

            await _wait_for(connected, "worker database session")
            assert "worker alive" in (worker.root / "worker.log").read_text(encoding="utf-8")
    finally:
        await conn.close()


async def _await_succeeded(db, cipher, actor, batch_id):
    async def succeeded():
        view = await read_batch(db, cipher, actor, batch_id)
        return view if view.sources[0].status == "succeeded" else None

    return await _wait_for(succeeded, "committed successful import")


async def test_worker_picks_up_committed_file_without_http_signal(
    worker_database, imports, tmp_path
):
    db, cipher = imports
    actor = await seed_profile(db)
    batch, [item] = await make_batch(db, cipher, actor, ("file",))
    attempt_id = batch.sources[0].attempt_id
    assert batch.sources[0].status == "awaiting_upload"
    with _worker(worker_database, tmp_path, "file") as worker:
        assert await worker.observed("scanned") == "0"
        async with scoped(db, actor) as session:
            receipt = await ProfileImportBatchService(session, cipher).put_file(
                actor,
                batch.batch_id,
                item.item_id,
                expected_attempt_id=attempt_id,
                content=docx(),
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
            assert receipt.status == "queued"
            await session.commit()
        assert await worker.observed("finished") == "True"
        result = await _await_succeeded(db, cipher, actor, batch.batch_id)
        assert result.sources[0].attempt_id == attempt_id
        assert any(
            o.field_path == "full_name" and o.value == "Анна Смирнова" for o in result.options
        )
        assert worker.requests() == []


@dataclass(frozen=True)
class _FspCase:
    attempt: QueuedAttempt
    grant_id: uuid.UUID
    athlete_id: str

    @property
    def request_paths(self) -> list[str]:
        athlete = f"/api/v1/athletes/{self.athlete_id}"
        return [athlete, f"{athlete}/questionnaire"]


async def _seed_fsp(db, cipher, *, unavailable=False) -> _FspCase:
    actor = await seed_profile(db)
    athlete_id = f"FSP-{actor.hex[:20]}" + ("-FAIL" if unavailable else "")
    async with scoped(db, actor) as session:
        profile = await session.scalar(
            select(CandidateProfile.id).where(CandidateProfile.user_id == actor)
        )
        session.add(
            FspLink(
                profile_id=profile,
                athlete_id=athlete_id,
                next_sync_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        await session.commit()
    batch, [item] = await make_batch(db, cipher, actor)
    assert batch.sources[0].status == "queued"
    async with scoped(db, actor) as session:
        [grant] = await ProviderGrantService(session).list_grants(actor)
    return _FspCase(
        QueuedAttempt(actor, batch.batch_id, item.item_id, batch.sources[0].attempt_id, "fsp"),
        grant.grant_id,
        athlete_id,
    )


@pytest.fixture(autouse=True)
async def sql(worker_database):
    conn = await worker_database.connect_owner()
    try:
        await conn.execute("TRUNCATE users, audit_log, outbox_messages CASCADE")
        yield conn
    finally:
        await conn.close()


async def _attempt_row(sql, case: _FspCase):
    return await sql.fetchrow(
        "SELECT id, status, claim_token, lease_expires_at, admitted_at, error_code, retryable, "
        "options_enc IS NOT NULL AS has_options FROM profile_import_attempts WHERE id = $1",
        case.attempt.attempt_id,
    )


@asynccontextmanager
async def _competing_workers(database, root, name):
    with (
        _worker(database, root, f"{name}-a", "claim", "provider") as first,
        _worker(database, root, f"{name}-b", "claim", "provider") as second,
    ):
        await asyncio.gather(first.observed("claim.reached"), second.observed("claim.reached"))
        first.release("claim")
        second.release("claim")
        claims = await asyncio.gather(first.observed("claimed"), second.observed("claimed"))
        assert sorted(claims) == ["False", "True"]
        winner, loser = (first, second) if claims[0] == "True" else (second, first)
        await winner.observed("provider.reached")
        assert loser.requests() == []
        yield winner


async def test_worker_recovers_committed_claim_after_process_death(
    worker_database, imports, sql, tmp_path
):
    db, cipher = imports
    case = await _seed_fsp(db, cipher)
    async with _competing_workers(worker_database, tmp_path, "initial") as worker:
        first = await _attempt_row(sql, case)
        assert first["id"] == case.attempt.attempt_id
        assert first["status"] == "running" and first["claim_token"] is not None
        assert first["lease_expires_at"] > datetime.now(UTC)
        assert first["admitted_at"] is not None and not first["has_options"]
        assert worker.requests() == case.request_paths
        worker.process.kill()
        assert worker.process.wait(timeout=10) != 0
    assert await _attempt_row(sql, case) == first

    assert (
        await sql.fetchval(
            "UPDATE profile_import_attempts SET lease_expires_at = clock_timestamp() "
            "- interval '1 second' WHERE id = $1 RETURNING id",
            case.attempt.attempt_id,
        )
        == case.attempt.attempt_id
    )

    async with _competing_workers(worker_database, tmp_path, "recovered") as worker:
        recovered = await _attempt_row(sql, case)
        assert recovered["id"] == first["id"]
        assert recovered["status"] == "running" and recovered["admitted_at"] is not None
        assert recovered["claim_token"] not in (None, first["claim_token"])
        assert recovered["lease_expires_at"] > datetime.now(UTC)

        async with asyncio.timeout(8), scoped(db) as session:
            attempt = case.attempt
            assert not await ProfileImportBatchService(session, cipher).finish_attempt(
                attempt.actor_id,
                attempt.batch_id,
                attempt.item_id,
                attempt.attempt_id,
                first["claim_token"],
                data={"city": "Москва"},
            )
            await session.commit()
        assert await _attempt_row(sql, case) == recovered

        worker.release("provider")
        assert await worker.observed("finished") == "True"
        result = await _await_succeeded(db, cipher, case.attempt.actor_id, case.attempt.batch_id)
        assert result.sources[0].attempt_id == first["id"]
        [city] = [option for option in result.options if option.field_path == "city"]
        assert city.value == _FSP_CITY
        assert city.attribution == {"source": "fsp", "parser": "fsp"}
        assert worker.requests() == case.request_paths


@pytest.mark.parametrize(
    "stage", ["claim", "check", "provider"], ids=["before-claim", "before-io", "before-write"]
)
async def test_worker_rechecks_revoked_grant(worker_database, imports, sql, tmp_path, stage):
    db, cipher = imports
    case = await _seed_fsp(db, cipher)
    gates = (stage, "finish") if stage == "check" else (stage,)
    with _worker(worker_database, tmp_path, stage, *gates) as worker:
        await worker.observed(f"{stage}.reached")
        row = await _attempt_row(sql, case)
        assert row["status"] == ("queued" if stage == "claim" else "running")
        assert (row["claim_token"] is not None) == (stage != "claim")
        assert (row["admitted_at"] is not None) == (stage == "provider")

        if stage == "provider":
            async with asyncio.timeout(8), scoped(db, case.attempt.actor_id) as session:
                grant = await ProviderGrantService(session).revoke(
                    case.attempt.actor_id, case.grant_id
                )
                assert grant.revoked_at is not None
                await session.commit()
        else:
            # Revoke only the grant so start/check must reconcile and commit the attempt.
            assert (
                await sql.fetchval(
                    "UPDATE provider_grants SET revoked_at = clock_timestamp() "
                    "WHERE id = $1 RETURNING id",
                    case.grant_id,
                )
                == case.grant_id
            )
            assert await _attempt_row(sql, case) == row

        worker.release(stage)
        if stage == "claim":
            assert await worker.observed("claimed") == "False"
        else:
            assert await worker.observed("checked") == str(stage == "provider")
            if stage == "check":
                await worker.observed("finish.reached")
                assert (await _attempt_row(sql, case))["status"] == "revoked"
                worker.release("finish")
            assert await worker.observed("finished") == "False"

        async def revoked():
            current = await _attempt_row(sql, case)
            return current if current["status"] == "revoked" else None

        row = await _wait_for(revoked, "committed revoked attempt")
        assert not row["has_options"]
        assert worker.requests() == (case.request_paths if stage == "provider" else [])


async def test_worker_keeps_independent_success_when_provider_fails(
    worker_database, imports, sql, tmp_path
):
    db, cipher = imports
    failed = await _seed_fsp(db, cipher, unavailable=True)
    succeeded = await _seed_fsp(db, cipher)

    async def finished():
        failure = await _attempt_row(sql, failed)
        success = await _attempt_row(sql, succeeded)
        if failure["status"] == "failed" and success["status"] == "succeeded":
            return failure, success
        return None

    with _worker(worker_database, tmp_path, "independent") as worker:
        failure, success = await _wait_for(finished, "independent terminal outcomes")
        assert failure["error_code"] == "provider_unavailable" and failure["retryable"]
        assert not failure["has_options"] and success["has_options"]
        assert sorted(worker.requests()) == sorted(
            [failed.request_paths[0], *succeeded.request_paths]
        )


def _run_worker() -> None:
    from app.integrations import fsp, notifier

    root = Path(sys.argv[1])

    def report(stage: str, value: object) -> None:
        pending = root / f"{stage}.tmp"
        pending.write_text(str(value), encoding="ascii")
        pending.replace(root / stage)

    async def gate(stage: str) -> None:
        report(f"{stage}.reached", "yes")
        while (root / f"{stage}.hold").exists():
            await asyncio.sleep(0.02)

    store = ProfileImportBatchService
    list_queued, start, check, finish = (
        store.list_queued_attempts,
        store.start_attempt,
        store.check_attempt,
        store.finish_attempt,
    )

    async def assert_system(session):
        row = (
            await session.execute(text("SELECT current_user, current_setting('app.role')"))
        ).one()
        assert tuple(row) == (_APP_ROLE, "system")

    # Observe the real storage and synchronize races without replacing its results or the hook.
    async def trace_list(self, *args, **kwargs):
        await assert_system(self.session)
        rows = await list_queued(self, *args, **kwargs)
        report("scanned", len(rows))
        return rows

    async def trace_start(self, *args, **kwargs):
        await assert_system(self.session)
        await gate("claim")
        result = await start(self, *args, **kwargs)
        report("claimed", result is not None)
        return result

    async def trace_check(self, *args, **kwargs):
        await assert_system(self.session)
        await gate("check")
        result = await check(self, *args, **kwargs)
        report("checked", result)
        return result

    async def trace_finish(self, *args, **kwargs):
        await assert_system(self.session)
        await gate("finish")
        result = await finish(self, *args, **kwargs)
        report("finished", result)
        return result

    store.list_queued_attempts = trace_list
    store.start_attempt = trace_start
    store.check_attempt = trace_check
    store.finish_attempt = trace_finish

    async def offline_fsp(request: httpx.Request) -> httpx.Response:
        prefix = "/api/v1/athletes/"
        path = request.url.path
        with (root / "fsp-requests.log").open("a", encoding="ascii") as requests:
            requests.write(path + "\n")
        assert request.method == "GET" and path.startswith(prefix)
        athlete_id, _, operation = path.removeprefix(prefix).partition("/")
        if athlete_id.endswith("-FAIL"):
            return httpx.Response(503)
        if operation == "questionnaire":
            await gate("provider")
            return httpx.Response(200, json={"city": _FSP_CITY, "stack": ["Python"]})
        assert not operation, f"unexpected FSP operation: {operation}"
        return httpx.Response(200, json={"id": athlete_id, "full_name": "Worker synthetic"})

    async def no_mail(*_args) -> None:
        raise AssertionError("email delivery is disabled in this worker test")

    transport = httpx.MockTransport(offline_fsp)
    client_type = fsp.HttpFspClient

    def offline_client(settings):
        return client_type(settings, transport=transport)

    fsp.HttpFspClient = offline_client
    notifier.SmtpNotifier.send = no_mail
    runpy.run_module("app.worker", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    _run_worker()
