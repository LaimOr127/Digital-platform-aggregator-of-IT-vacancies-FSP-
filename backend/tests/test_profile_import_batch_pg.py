import asyncio
import io
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.annotations import FreeText
from sqlalchemy import select, update

from app.core.crypto import FieldCipher
from app.db.session import SYSTEM_ROLE, set_rls_context
from app.models import AuditLog, CandidateProfile, ProfileImportAttempt, ProfileImportRequest, User
from app.models.enums import Grade, UserRole
from app.schemas.candidate import Contacts, ProfileUpdateIn
from app.schemas.common import SkillOut
from app.schemas.profile_import import ProfileDraftOut
from app.services.access import Principal
from app.services.candidates import CandidateService
from app.services.profile_import_batch import (
    IMPORT_SCOPE,
    BatchVersionConflict,
    GrantRequired,
    IdempotencyConflict,
    ImportConflict,
    ImportItemSpec,
    ImportNotFound,
    InvalidImport,
    ProfileImportBatchService,
    ProfileVersionConflict,
    ProviderGrantService,
    UploadConflict,
)
from app.services.resume.extract import extract_text
from tests.conftest import POSTGRES_URL

pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="needs disposable PostgreSQL")
AVAILABLE = {"file", "fsp"}
PDF_TYPE = "application/pdf"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@asynccontextmanager
async def scoped(db, actor_id=None, *, role=None):
    async with db.sessionmaker() as session:
        await set_rls_context(
            session, actor_id, role or (UserRole.CANDIDATE if actor_id else SYSTEM_ROLE)
        )
        yield session


async def seed_profile(db, *, confirmed_grade=None):
    actor = uuid.uuid4()
    async with scoped(db) as session:
        session.add(
            User(
                id=actor,
                email=f"{actor}@example.test",
                password_hash="!",
                role=UserRole.CANDIDATE,
                email_verified=True,
            )
        )
        await session.flush()
        session.add(
            CandidateProfile(
                user_id=actor,
                title="manual title",
                grade=confirmed_grade,
                confirmed_grade=confirmed_grade,
            )
        )
        await session.commit()
    return actor


@pytest.fixture
def cipher(settings):
    return FieldCipher(settings.secret("field_encryption_key"))


async def make_batch(db, cipher, actor, kinds=("fsp",), *, key="new"):
    items = [ImportItemSpec(uuid.uuid4(), kind) for kind in kinds]
    async with scoped(db, actor) as session:
        grants = ProviderGrantService(session)
        for kind in set(kinds) & AVAILABLE:
            await grants.grant(actor, kind, IMPORT_SCOPE)
        view = await ProfileImportBatchService(session, cipher).create(
            actor,
            items,
            idempotency_key=key,
            available_kinds=AVAILABLE,
        )
        await session.commit()
        return view, items


async def claim(db, cipher, actor, batch, item, attempt, *, admit=True):
    async with scoped(db) as session:
        service = ProfileImportBatchService(session, cipher)
        claimed = await service.start_attempt(actor, batch, item, attempt)
        await session.commit()
    if admit and claimed:
        async with scoped(db) as session:
            assert await ProfileImportBatchService(session, cipher).check_attempt(
                actor,
                batch,
                item,
                attempt,
                claimed.claim_token,
            )
            await session.commit()
    return claimed


async def publish(db, cipher, attempt, *, commit=True, **outcome):
    async with scoped(db) as session:
        changed = await ProfileImportBatchService(session, cipher).finish_attempt(
            attempt.actor_id,
            attempt.batch_id,
            attempt.item_id,
            attempt.attempt_id,
            attempt.claim_token,
            **outcome,
        )
        if commit:
            await session.commit()
        else:
            await session.rollback()
        return changed


async def read_batch(db, cipher, actor, batch_id):
    async with scoped(db, actor) as session:
        return await ProfileImportBatchService(session, cipher).get(actor, batch_id)


def sample_pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    writer.add_annotation(0, FreeText(text="Synthetic PDF resume text", rect=(0, 0, 100, 100)))
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def sample_docx():
    output = io.BytesIO()
    with ZipFile(output, "w") as file:
        file.writestr("word/document.xml", "<w:p><w:t>Synthetic DOCX resume text</w:t></w:p>")
    return output.getvalue()


def source_for(view, item_id):
    return next(source for source in view.sources if source.item_id == item_id)


@pytest.mark.parametrize("same_key", [False, True])
async def test_parallel_apply_and_replay_after_manual_change(db, cipher, same_key):
    actor = await seed_profile(db)
    draft, [item] = await make_batch(db, cipher, actor)
    attempt_id = draft.sources[0].attempt_id
    attempt = await claim(db, cipher, actor, draft.batch_id, item.item_id, attempt_id)
    assert await publish(db, cipher, attempt, data={"title": "FSP title", "about": "FSP about"})
    draft = await read_batch(db, cipher, actor, draft.batch_id)
    title_id = next(option.option_id for option in draft.options if option.field_path == "title")
    kwargs = {
        "expected_profile_version": draft.profile_version,
        "expected_batch_version": draft.batch_version,
        "selections": {"title": title_id},
    }
    barrier = asyncio.Barrier(2)

    async def apply(key):
        async with scoped(db, actor) as session:
            await barrier.wait()
            try:
                result = await ProfileImportBatchService(session, cipher).apply(
                    actor,
                    draft.batch_id,
                    idempotency_key=key,
                    **kwargs,
                )
            except ProfileVersionConflict as exc:
                await session.rollback()
                return exc
            await session.commit()
            return result

    first, second = await asyncio.wait_for(
        asyncio.gather(apply("apply"), apply("apply" if same_key else "parallel")),
        timeout=10,
    )
    successes = [result for result in (first, second) if not isinstance(result, Exception)]
    assert len(successes) == (2 if same_key else 1)
    original = successes[0]
    if same_key:
        assert first == second
    async with scoped(db, actor) as session:
        fresh = await ProfileImportBatchService(session, cipher).get(actor, draft.batch_id)
        assert fresh.profile_version == draft.profile_version + 1
        assert fresh.current["title"] == "FSP title"
        assert fresh.current["about"] is None
        assert fresh.provenance["title"]["option_id"] == str(title_id)
        await CandidateService(
            session, Principal(actor, UserRole.CANDIDATE), cipher
        ).update_profile(
            ProfileUpdateIn(title="manual after import"),
        )
    replay_key = "apply" if first in successes else "parallel"
    async with scoped(db, actor) as session:
        service = ProfileImportBatchService(session, cipher)
        assert (
            await service.apply(actor, draft.batch_id, idempotency_key=replay_key, **kwargs)
            == original
        )
        changed = {**kwargs, "expected_profile_version": original.profile_version}
        with pytest.raises(IdempotencyConflict):
            await service.apply(actor, draft.batch_id, idempotency_key=replay_key, **changed)
    final = await read_batch(db, cipher, actor, draft.batch_id)
    assert final.profile_version == original.profile_version + 1
    assert final.current["title"] == "manual after import"
    assert "title" not in final.provenance


async def test_manual_race_rollback_and_rebase_with_same_option(db, cipher):
    actor = await seed_profile(db)
    draft, [item] = await make_batch(db, cipher, actor)
    attempt = await claim(
        db, cipher, actor, draft.batch_id, item.item_id, draft.sources[0].attempt_id
    )
    assert await publish(db, cipher, attempt, data={"about": "bio"})
    draft = await read_batch(db, cipher, actor, draft.batch_id)
    option_id = draft.options[0].option_id
    barrier = asyncio.Barrier(2)

    async def manual():
        async with scoped(db, actor) as session:
            service = CandidateService(session, Principal(actor, UserRole.CANDIDATE), cipher)
            await service.profiles.own_or_404(for_update=True)
            await barrier.wait()
            await service.update_profile(ProfileUpdateIn(title="dirty manual title"))

    async def losing_apply():
        async with scoped(db, actor) as session:
            await barrier.wait()
            service = ProfileImportBatchService(session, cipher)
            with pytest.raises(ProfileVersionConflict):
                await service.apply(
                    actor,
                    draft.batch_id,
                    expected_profile_version=draft.profile_version,
                    expected_batch_version=draft.batch_version + 1,
                    selections={"about": option_id},
                    idempotency_key="stale",
                )
            await session.rollback()

    await asyncio.wait_for(asyncio.gather(manual(), losing_apply()), timeout=10)
    refreshed = await read_batch(db, cipher, actor, draft.batch_id)
    assert refreshed.current["title"] == "dirty manual title"
    assert refreshed.options[0].option_id == option_id
    assert refreshed.profile_version == draft.profile_version + 1
    kwargs = {
        "expected_profile_version": refreshed.profile_version,
        "expected_batch_version": refreshed.batch_version,
        "selections": {"about": option_id},
        "idempotency_key": "rebased",
    }
    async with scoped(db, actor) as session:
        service = ProfileImportBatchService(session, cipher)
        with pytest.raises(BatchVersionConflict):
            await service.apply(actor, draft.batch_id, **{**kwargs, "expected_batch_version": 900})
        await service.apply(actor, draft.batch_id, **kwargs)
        await session.rollback()
    async with scoped(db, actor) as session:
        service = ProfileImportBatchService(session, cipher)
        after_rollback = await service.get(actor, draft.batch_id)
        assert after_rollback.profile_version == refreshed.profile_version
        assert after_rollback.current["about"] is None and not after_rollback.provenance
        assert (
            await session.scalar(
                select(ProfileImportRequest).where(
                    ProfileImportRequest.operation == "apply",
                )
            )
            is None
        )
        await service.apply(actor, draft.batch_id, **kwargs)
        await session.commit()
    final = await read_batch(db, cipher, actor, draft.batch_id)
    assert final.current["about"] == "bio"
    assert final.current["title"] == "dirty manual title"


async def test_contacts_partial_apply_and_confirmed_grade(db, cipher):
    actor = await seed_profile(db, confirmed_grade=Grade.SENIOR)
    draft, [item] = await make_batch(db, cipher, actor)
    attempt = await claim(
        db, cipher, actor, draft.batch_id, item.item_id, draft.sources[0].attempt_id
    )
    assert await publish(
        db,
        cipher,
        attempt,
        data={
            "contacts": {
                "phone": "+70000000000",
                "telegram": "@synthetic",
                "email": "new@example.com",
            },
            "grade": "junior",
            "specialization": "frontend",
        },
    )
    draft = await read_batch(db, cipher, actor, draft.batch_id)
    options = {option.field_path: option for option in draft.options}
    assert not options["grade"].applicable
    async with scoped(db, actor) as session:
        service = ProfileImportBatchService(session, cipher)
        with pytest.raises(InvalidImport):
            await service.apply(
                actor,
                draft.batch_id,
                expected_profile_version=draft.profile_version,
                expected_batch_version=draft.batch_version,
                selections={"grade": options["grade"].option_id},
                idempotency_key="grade",
            )
        receipt = await service.apply(
            actor,
            draft.batch_id,
            expected_profile_version=draft.profile_version,
            expected_batch_version=draft.batch_version,
            idempotency_key="first",
            selections={
                path: options[path].option_id for path in ("contacts.phone", "contacts.telegram")
            },
        )
        await session.commit()
        before = await service.get(actor, draft.batch_id)
        await service.apply(
            actor,
            draft.batch_id,
            expected_profile_version=receipt.profile_version,
            expected_batch_version=receipt.batch_version,
            selections={"contacts.email": options["contacts.email"].option_id},
            idempotency_key="email",
        )
        await session.commit()
    after = await read_batch(db, cipher, actor, draft.batch_id)
    assert after.current["contacts.email"] == "new@example.com"
    for path in ("contacts.phone", "contacts.telegram"):
        assert after.current[path] == before.current[path]
        assert after.provenance[path] == before.provenance[path]
    assert after.current["confirmed_grade"] == "senior"
    assert after.current["grade"] == "senior"


async def test_independent_pdf_docx_fsp_and_scope(db, cipher):
    actor = await seed_profile(db)
    other = await seed_profile(db)
    batch, [pdf, docx, fsp, unsupported] = await make_batch(
        db,
        cipher,
        actor,
        ("file", "file", "fsp", "linkedin"),
    )
    assert source_for(batch, unsupported.item_id).status == "unavailable"
    for item, body, media in ((pdf, sample_pdf(), PDF_TYPE), (docx, sample_docx(), DOCX_TYPE)):
        attempt_id = source_for(batch, item.item_id).attempt_id
        async with scoped(db, actor) as session:
            service = ProfileImportBatchService(session, cipher)
            args = (actor, batch.batch_id, item.item_id)
            upload = await service.put_file(
                *args, expected_attempt_id=attempt_id, content=body, media_type=media
            )
            assert upload.should_enqueue
            await session.commit()
            replay = await service.put_file(
                *args, expected_attempt_id=attempt_id, content=body, media_type=media
            )
            assert replay.attempt_id == upload.attempt_id and not replay.should_enqueue
            with pytest.raises(UploadConflict):
                await service.put_file(
                    *args, expected_attempt_id=attempt_id, content=body + b"x", media_type=media
                )
    with pytest.raises(ImportNotFound):
        await read_batch(db, cipher, other, batch.batch_id)
    async with scoped(db, other) as session:
        with pytest.raises(ImportNotFound):
            await ProfileImportBatchService(session, cipher).put_file(
                other,
                batch.batch_id,
                pdf.item_id,
                expected_attempt_id=source_for(batch, pdf.item_id).attempt_id,
                content=sample_pdf(),
                media_type=PDF_TYPE,
            )
    pdf_attempt = await claim(
        db, cipher, actor, batch.batch_id, pdf.item_id, source_for(batch, pdf.item_id).attempt_id
    )
    assert extract_text(pdf_attempt.content) == "Synthetic PDF resume text"
    assert await publish(db, cipher, pdf_attempt, data={"title": extract_text(pdf_attempt.content)})
    partial = await read_batch(db, cipher, actor, batch.batch_id)
    assert partial.options[0].kind == "file"
    assert source_for(partial, docx.item_id).status == "queued"
    docx_attempt = await claim(
        db, cipher, actor, batch.batch_id, docx.item_id, source_for(batch, docx.item_id).attempt_id
    )
    assert extract_text(docx_attempt.content) == "Synthetic DOCX resume text"
    assert await publish(db, cipher, docx_attempt, error_code="synthetic_failure", retryable=True)
    fsp_attempt = await claim(
        db, cipher, actor, batch.batch_id, fsp.item_id, source_for(batch, fsp.item_id).attempt_id
    )
    fsp_draft = ProfileDraftOut(
        source="fsp",
        title="Synthetic FSP",
        experience_years=0,
        skills=[SkillOut(slug="python", name="Python")],
        unknown_skills=["Synthetic skill"],
        contacts=Contacts(telegram="@synthetic"),
        notes=["Synthetic audit note"],
    )
    assert await publish(
        db,
        cipher,
        fsp_attempt,
        data=fsp_draft.model_dump(mode="json", exclude={"source"}),
        attribution={"source": "fsp", "parser": "fsp"},
    )
    final = await read_batch(db, cipher, actor, batch.batch_id)
    assert {option.value for option in final.options if option.field_path == "title"} == {
        "Synthetic PDF resume text",
        "Synthetic FSP",
    }
    fsp_options = {
        option.field_path: option.value for option in final.options if option.kind == "fsp"
    }
    assert fsp_options == {
        "title": "Synthetic FSP",
        "skills": ["python"],
        "custom_skills": ["Synthetic skill"],
        "contacts.telegram": "@synthetic",
        "experience_years": 0,
    }
    assert all(
        option.attribution == {"source": "fsp", "parser": "fsp"}
        for option in final.options
        if option.kind == "fsp"
    )
    assert final.batch_version == partial.batch_version + 1
    async with scoped(db, actor) as session:
        service = ProfileImportBatchService(session, cipher)
        old = source_for(final, docx.item_id).attempt_id
        retried = await service.retry(
            actor,
            batch.batch_id,
            docx.item_id,
            expected_attempt_id=old,
            idempotency_key="retry-docx",
            available_kinds=AVAILABLE,
        )
        assert retried.status == "awaiting_upload" and retried.attempt_id != old
        await session.commit()
        with pytest.raises(ImportConflict):
            await service.put_file(
                actor,
                batch.batch_id,
                docx.item_id,
                expected_attempt_id=old,
                content=sample_docx(),
                media_type=DOCX_TYPE,
            )
        replay = await service.retry(
            actor,
            batch.batch_id,
            docx.item_id,
            expected_attempt_id=old,
            idempotency_key="retry-docx",
            available_kinds=AVAILABLE,
        )
        assert replay.attempt_id == retried.attempt_id
    assert not await publish(db, cipher, docx_attempt, data={"title": "late result"})


async def test_durable_upload_concurrent_takeover_and_rollback(db, cipher):
    actor = await seed_profile(db)
    batch, [item] = await make_batch(db, cipher, actor, ("file",))
    attempt_id = batch.sources[0].attempt_id
    key = (actor, batch.batch_id, item.item_id, attempt_id)
    async with scoped(db, actor) as session:
        service = ProfileImportBatchService(session, cipher)
        await service.put_file(
            *key[:3], expected_attempt_id=attempt_id, content=sample_pdf(), media_type=PDF_TYPE
        )
        await session.rollback()
    async with scoped(db) as session:
        assert not await ProfileImportBatchService(session, cipher).list_queued_attempts()
    pdf = sample_pdf()
    async with scoped(db, actor) as session:
        await ProfileImportBatchService(session, cipher).put_file(
            *key[:3],
            expected_attempt_id=attempt_id,
            content=pdf,
            media_type=PDF_TYPE,
        )
        await session.commit()
    async with scoped(db) as session:
        service = ProfileImportBatchService(session, cipher)
        [queued] = await service.list_queued_attempts()
        assert queued.attempt_id == attempt_id
        assert not hasattr(queued, "content")
        assert not await service.list_queued_attempts(paused_kinds={"file"})
    first = await claim(db, cipher, *key, admit=False)
    assert first.content == pdf
    async with scoped(db) as session:
        await session.execute(
            update(ProfileImportAttempt)
            .where(ProfileImportAttempt.id == attempt_id)
            .values(
                lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
        await session.commit()
        assert not await ProfileImportBatchService(session, cipher).check_attempt(
            *key, first.claim_token
        )
        await session.rollback()
    barrier = asyncio.Barrier(2)

    async def takeover():
        await barrier.wait()
        return await claim(db, cipher, *key, admit=False)

    results = await asyncio.wait_for(asyncio.gather(takeover(), takeover()), timeout=10)
    [winner] = [attempt for attempt in results if attempt is not None]
    assert winner.content == pdf and winner.attempt_id == first.attempt_id
    assert winner.claim_token != first.claim_token
    async with scoped(db) as session:
        service = ProfileImportBatchService(session, cipher)
        assert not await service.check_attempt(*key, winner.claim_token, paused=True)
        assert await service.check_attempt(*key, winner.claim_token)
        await session.rollback()
        assert await service.check_attempt(*key, winner.claim_token)
        await session.commit()
        assert not await service.check_attempt(*key, winner.claim_token)
    assert not await publish(db, cipher, first, data={"about": "old claim"})
    assert await publish(db, cipher, winner, data={"about": "rolled back"}, commit=False)
    assert await publish(db, cipher, winner, data={"about": "new claim"})
    assert not await publish(db, cipher, winner, data={"about": "duplicate"})
    async with scoped(db) as session:
        stored = (
            await session.execute(
                select(
                    ProfileImportAttempt.upload_enc,
                    ProfileImportAttempt.upload_digest,
                ).where(ProfileImportAttempt.id == attempt_id)
            )
        ).one()
        assert stored.upload_enc is None and stored.upload_digest
    final = await read_batch(db, cipher, actor, batch.batch_id)
    assert final.batch_version == batch.batch_version + 1
    assert [option.value for option in final.options] == ["new claim"]


@pytest.mark.parametrize("phase", ["queued", "claimed", "admitted"])
async def test_revocation_at_each_worker_boundary(db, cipher, phase):
    actor = await seed_profile(db)
    batch, [item] = await make_batch(db, cipher, actor)
    attempt_id = batch.sources[0].attempt_id
    key = (actor, batch.batch_id, item.item_id, attempt_id)
    attempt = (
        None if phase == "queued" else await claim(db, cipher, *key, admit=phase == "admitted")
    )
    async with scoped(db, actor) as session:
        grants = ProviderGrantService(session)
        [issued] = await grants.list_grants(actor)
        revoked = await grants.revoke(actor, issued.grant_id)
        assert await grants.revoke(actor, issued.grant_id) == revoked
        await session.commit()
        with pytest.raises(GrantRequired):
            await ProfileImportBatchService(session, cipher).retry(
                *key[:3],
                expected_attempt_id=attempt_id,
                idempotency_key="revoked-retry",
                available_kinds=AVAILABLE,
            )
        await session.rollback()
        replacement = await grants.grant(actor, "fsp", IMPORT_SCOPE)
        assert replacement.grant_id != issued.grant_id
        await session.commit()
    if attempt:
        async with scoped(db) as session:
            assert not await ProfileImportBatchService(session, cipher).check_attempt(
                *key, attempt.claim_token
            )
            await session.commit()
        assert not await publish(db, cipher, attempt, error_code="permission_denied")
    else:
        assert await claim(db, cipher, *key) is None
    observed = await read_batch(db, cipher, actor, batch.batch_id)
    assert not observed.options and observed.sources[0].status == "revoked"
    async with scoped(db, actor) as session:
        audit = list(
            await session.scalars(
                select(AuditLog).where(
                    AuditLog.target_id == issued.grant_id,
                    AuditLog.action == "provider_grant.revoked",
                )
            )
        )
        assert len(audit) == 1
