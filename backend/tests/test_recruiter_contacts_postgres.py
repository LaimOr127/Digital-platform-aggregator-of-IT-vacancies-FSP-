import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import pytest
from sqlalchemy import text

from app.core.crypto import FieldCipher
from app.db.session import Database, set_rls_context
from app.models import CandidateProfile, CompanyMember, EmployerCompany, User, Vacancy
from app.models.enums import CompanyStatus, Grade, MemberRole, UserRole, VacancyStatus, WorkFormat
from app.models.recruiter_contacts import ContactChannelKind, ContactVisibility, RecipientKind
from app.services.access import Principal
from app.services.recruiter_contacts import RecruiterContactsService, merge_recipients

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_POSTGRES_URL"), reason="requires PostgreSQL"
)
_CIPHER = FieldCipher("ab" * 32)


@dataclass(frozen=True)
class PublishedContact:
    owner: Principal
    recipient_id: uuid.UUID
    vacancy_id: uuid.UUID
    address: str


@asynccontextmanager
async def _contacts(db: Database, actor: Principal) -> AsyncIterator[RecruiterContactsService]:
    async with db.sessionmaker() as session:
        await set_rls_context(session, actor.user_id, actor.role)
        yield RecruiterContactsService(session, actor, _CIPHER)


async def _candidate(db: Database) -> Principal:
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, "system")
        account = User(
            email=f"candidate-{uuid.uuid4()}@example.test",
            password_hash="synthetic",
            role=UserRole.CANDIDATE,
            email_verified=True,
        )
        session.add(account)
        await session.flush()
        session.add(CandidateProfile(user_id=account.id))
        await session.commit()
    return Principal(account.id, UserRole.CANDIDATE)


async def _publish(db: Database, *, company_id: uuid.UUID | None = None) -> PublishedContact:
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, "system")
        if company_id is None:
            company = EmployerCompany(name="Synthetic employer", status=CompanyStatus.APPROVED)
            session.add(company)
            await session.flush()
            company_id = company.id
            role = MemberRole.OWNER
        else:
            role = MemberRole.RECRUITER
        user = User(
            email=f"recruiter-{uuid.uuid4()}@example.test",
            password_hash="synthetic",
            role=UserRole.EMPLOYER,
            email_verified=True,
        )
        session.add(user)
        await session.flush()
        vacancy = Vacancy(
            company_id=company_id,
            created_by=user.id,
            title="Synthetic vacancy",
            grade=Grade.MIDDLE,
            work_format=WorkFormat.REMOTE,
            status=VacancyStatus.ACTIVE,
            salary_min=1,
            salary_max=2,
        )
        session.add_all([vacancy, CompanyMember(company_id=company_id, user_id=user.id, role=role)])
        await session.commit()
    owner = Principal(
        user.id,
        UserRole.EMPLOYER,
        company_id=company_id,
        member_role=role,
        company_status=CompanyStatus.APPROVED,
    )
    async with _contacts(db, owner) as service:
        await service.set_channel(
            RecipientKind.RECRUITER, ContactChannelKind.EMAIL, address=user.email, show_address=True
        )
        recipient = await service.set_consent(
            RecipientKind.RECRUITER, accepting=True, visibility=ContactVisibility.VACANCY
        )
    return PublishedContact(owner, recipient.id, vacancy.id, user.email)


async def _wait_blocked_by(observer, pid: int, blocker: int) -> None:
    async with asyncio.timeout(5):
        while blocker not in await observer.scalar(
            text("SELECT pg_blocking_pids(:pid)"), {"pid": pid}
        ):
            await asyncio.sleep(0.01)


async def test_list_quota_open_and_exclusive_merge_take_locks_in_order(db: Database):
    candidate = await _candidate(db)
    source = await _publish(db)
    target = await _publish(db, company_id=source.owner.company_id)
    loop = asyncio.get_running_loop()
    merge_pid = loop.create_future()
    opening_pid = loop.create_future()

    async def merge():
        async with db.sessionmaker() as session:
            merge_pid.set_result(await session.scalar(text("SELECT pg_backend_pid()")))
            await merge_recipients(session, source.recipient_id, target.recipient_id)

    async def open_contact():
        async with _contacts(db, candidate) as service:
            opening_pid.set_result(await service.session.scalar(text("SELECT pg_backend_pid()")))
            return await service.open_contact(
                source.recipient_id, ContactChannelKind.EMAIL, vacancy_id=source.vacancy_id
            )

    async with (
        asyncio.timeout(12),
        db.sessionmaker() as observer,
        _contacts(db, candidate) as listing,
    ):
        listing_pid = await listing.session.scalar(text("SELECT pg_backend_pid()"))
        assert (await listing.list_recipients(source.vacancy_id))[0].id == source.recipient_id
        merger = asyncio.create_task(merge())
        opener = None
        try:
            await _wait_blocked_by(observer, await merge_pid, listing_pid)
            opener = asyncio.create_task(open_contact())
            await _wait_blocked_by(observer, await opening_pid, listing_pid)
            assert len({listing_pid, merge_pid.result(), opening_pid.result()}) == 3
            assert (await listing.get_quota()).remaining == 10
            await merger
            opened = await opener
            assert (opened.recipient_id, opened.address, opened.quota.remaining) == (
                target.recipient_id,
                target.address,
                9,
            )
        finally:
            for task in (merger, opener):
                if task is not None and not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
