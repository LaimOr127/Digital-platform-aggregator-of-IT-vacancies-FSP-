"""Точка входа worker: python -m app.worker. Запускает все задачи из build_jobs по расписанию."""

import asyncio

from app.core.config import get_settings
from app.core.crypto import FieldCipher
from app.core.logging import get_logger, setup_logging
from app.db.session import get_database
from app.integrations.fsp import HttpFspClient
from app.integrations.notifier import SmtpNotifier
from app.services.profile_import_sources import SourceLimits
from app.worker.jobs import Job, ProfileImportJob, build_jobs

log = get_logger("worker")


async def _loop(job: Job) -> None:
    while True:
        try:
            await job.run()
        except Exception:
            log.exception("job %s failed", job.name)
        await asyncio.sleep(job.interval_seconds)


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    client = HttpFspClient(settings) if settings.fsp_enabled else None
    cipher = FieldCipher(settings.secret("field_encryption_key"))
    db = get_database()
    jobs = build_jobs(settings, db, client, cipher, SmtpNotifier(settings))
    jobs.append(ProfileImportJob(settings, db, cipher, client, SourceLimits(file=2, fsp=1)))
    log.info("starting %d job(s)", len(jobs))
    try:
        await asyncio.gather(*(_loop(j) for j in jobs))
    finally:
        if client is not None:
            await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
