import uuid
from dataclasses import dataclass, field

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, event, update
from sqlalchemy.orm import Session

from app.db.session import SYSTEM_ROLE, Database, set_rls_context
from app.models import CompanyMember, EmployerCompany, User, Vacancy
from app.models.enums import CompanyStatus, Grade, MemberRole, UserRole, VacancyStatus, WorkFormat
from tests.helpers import bearer, create_admin, create_vacancy

_ONBOARDING = "/api/v1/account/onboarding"
_VACANCIES = "/api/v1/employer/vacancies"


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    company_id: uuid.UUID
    token: str = field(repr=False)


@pytest.fixture
async def actors(db: Database, app) -> dict[str, Actor]:
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        company = EmployerCompany(name="Synthetic employer", status=CompanyStatus.APPROVED)
        rival = EmployerCompany(name="Synthetic rival", status=CompanyStatus.APPROVED)
        session.add_all([company, rival])
        await session.flush()
        result = {}
        for label, tenant, role in (
            ("owner", company, MemberRole.OWNER),
            ("publisher", company, MemberRole.RECRUITER),
            ("renewer", company, MemberRole.RECRUITER),
            ("outsider", rival, MemberRole.OWNER),
        ):
            user_id = uuid.uuid4()
            session.add(
                User(
                    id=user_id,
                    email=f"{label}@example.test",
                    password_hash="synthetic",
                    role=UserRole.EMPLOYER,
                )
            )
            await session.flush()
            session.add(CompanyMember(user_id=user_id, company_id=tenant.id, role=role))
            token = app.state.tokens.issue_access(user_id, UserRole.EMPLOYER)
            result[label] = Actor(user_id, tenant.id, token)
        await session.commit()
    return result


async def _steps(client: AsyncClient, actor: Actor) -> set[str]:
    response = await client.get(_ONBOARDING, headers=bearer(actor.token))
    assert response.status_code == 200, response.text
    return {step["id"] for step in response.json()["steps"] if step["completed"]}


async def test_closed_new_draft_credits_its_first_publisher(
    client: AsyncClient, actors: dict[str, Actor]
):
    owner, publisher, renewer = (actors[key] for key in ("owner", "publisher", "renewer"))
    draft = await create_vacancy(client, owner.token)
    path = f"{_VACANCIES}/{draft['id']}"
    assert draft["status"] == "draft"

    closed = await client.post(f"{path}/close", headers=bearer(owner.token))
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"
    assert closed.json()["expires_at"] is None
    assert await _steps(client, publisher) == set()

    published = await client.post(f"{path}/publish", headers=bearer(publisher.token))
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "active"
    assert published.json()["expires_at"] is not None
    assert "first_publication_pending" not in published.json()
    assert await _steps(client, owner) == {"vacancy_created"}
    assert await _steps(client, publisher) == {"vacancy_published"}

    renewed = await client.post(f"{path}/publish", headers=bearer(renewer.token))
    assert renewed.status_code == 200, renewed.text
    assert await _steps(client, publisher) == {"vacancy_published"}
    assert await _steps(client, renewer) == set()


async def test_legacy_active_vacancy_keeps_unknown_publisher_after_moderation(
    client: AsyncClient, db: Database, actors: dict[str, Actor], app
):
    owner, publisher = actors["owner"], actors["publisher"]
    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        vacancy_id = uuid.uuid4()
        session.add(
            Vacancy(
                id=vacancy_id,
                company_id=owner.company_id,
                created_by=owner.user_id,
                title="Synthetic historical active vacancy",
                grade=Grade.MIDDLE,
                work_format=WorkFormat.REMOTE,
                salary_min=100,
                salary_max=200,
                status=VacancyStatus.ACTIVE,
            )
        )
        await session.commit()

    admin = await create_admin(db, app)
    for action, status in (("block", "blocked"), ("unblock", "draft")):
        moderated = await client.post(
            f"/api/v1/admin/vacancies/{vacancy_id}/moderation",
            headers=bearer(admin),
            json={"action": action, "reason": "Synthetic review"},
        )
        assert moderated.status_code == 200, moderated.text
        assert moderated.json()["status"] == status
        assert moderated.json()["expires_at"] is None

    published = await client.post(
        f"{_VACANCIES}/{vacancy_id}/publish", headers=bearer(publisher.token)
    )
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "active"
    assert published.json()["expires_at"] is not None
    assert await _steps(client, owner) == {"vacancy_created"}
    assert await _steps(client, publisher) == set()
    async with db.sessionmaker() as session:
        await set_rls_context(session, owner.user_id, UserRole.EMPLOYER)
        legacy = await session.get(Vacancy, vacancy_id)
        assert legacy is not None
        assert legacy.published_by is None
        assert legacy.first_publication_pending is False


async def test_first_publisher_keeps_credit_across_renewals_and_actor_deletion(
    client: AsyncClient, db: Database, actors: dict[str, Actor]
):
    owner, publisher, renewer, outsider = (
        actors[key] for key in ("owner", "publisher", "renewer", "outsider")
    )
    vacancy_id = uuid.UUID((await create_vacancy(client, owner.token))["id"])
    path = f"{_VACANCIES}/{vacancy_id}/publish"

    assert await _steps(client, owner) == {"vacancy_created"}
    assert await _steps(client, publisher) == set()
    assert (await client.post(path, headers=bearer(outsider.token))).status_code == 404

    published = await client.post(path, headers=bearer(publisher.token))
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "active"
    assert published.json()["expires_at"] is not None
    assert "published_by" not in published.json()
    assert await _steps(client, owner) == {"vacancy_created"}
    assert await _steps(client, publisher) == {"vacancy_published"}

    renewed = await client.post(path, headers=bearer(renewer.token))
    assert renewed.status_code == 200, renewed.text
    assert await _steps(client, publisher) == {"vacancy_published"}
    assert await _steps(client, renewer) == set()
    assert await _steps(client, outsider) == set()
    assert (await client.post(path, headers=bearer(outsider.token))).status_code == 404

    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        await session.execute(
            update(CompanyMember)
            .where(CompanyMember.user_id == publisher.user_id)
            .values(company_id=outsider.company_id)
        )
        await session.commit()
    assert await _steps(client, publisher) == set()

    async with db.sessionmaker() as session:
        await set_rls_context(session, None, SYSTEM_ROLE)
        await session.execute(delete(User).where(User.id == publisher.user_id))
        await session.commit()

    assert (await client.get(_ONBOARDING, headers=bearer(publisher.token))).status_code == 401
    assert (await client.post(path, headers=bearer(renewer.token))).status_code == 200
    assert await _steps(client, owner) == {"vacancy_created"}
    assert await _steps(client, renewer) == set()
    async with db.sessionmaker() as session:
        await set_rls_context(session, owner.user_id, UserRole.EMPLOYER)
        row = await session.get(Vacancy, vacancy_id)
        assert row is not None
        assert row.status == VacancyStatus.ACTIVE
        assert row.created_by == owner.user_id
        assert row.published_by is None
        if db.engine.dialect.name == "postgresql":
            await set_rls_context(session, outsider.user_id, UserRole.EMPLOYER)
            assert (
                await session.scalar(
                    update(Vacancy)
                    .where(Vacancy.id == vacancy_id)
                    .values(published_by=outsider.user_id)
                    .returning(Vacancy.id)
                )
                is None
            )


async def test_publication_and_actor_roll_back_together(
    client: AsyncClient, db: Database, actors: dict[str, Actor]
):
    owner, publisher, renewer = (actors[key] for key in ("owner", "publisher", "renewer"))
    vacancy_id = uuid.UUID((await create_vacancy(client, owner.token))["id"])
    vacancy_path = f"{_VACANCIES}/{vacancy_id}"

    def abort_publication(session: Session, _flush_context: object) -> None:
        for row in session.dirty:
            if isinstance(row, Vacancy) and row.id == vacancy_id:
                assert (row.status, row.published_by) == (VacancyStatus.ACTIVE, publisher.user_id)
                assert row.expires_at is not None
                assert row.first_publication_pending is False
                raise RuntimeError("synthetic post-flush failure")

    session_class = db.sessionmaker.class_.sync_session_class
    event.listen(session_class, "after_flush", abort_publication)
    try:
        with pytest.raises(RuntimeError, match="synthetic post-flush failure"):
            await client.post(f"{vacancy_path}/publish", headers=bearer(publisher.token))
    finally:
        event.remove(session_class, "after_flush", abort_publication)

    vacancy = await client.get(vacancy_path, headers=bearer(owner.token))
    assert vacancy.status_code == 200, vacancy.text
    assert vacancy.json()["status"] == "draft"
    assert vacancy.json()["expires_at"] is None
    assert await _steps(client, publisher) == set()

    published = await client.post(f"{vacancy_path}/publish", headers=bearer(renewer.token))
    assert published.status_code == 200, published.text
    assert await _steps(client, renewer) == {"vacancy_published"}
