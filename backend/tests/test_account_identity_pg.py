import asyncio
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from sqlalchemy import func, select, update

from app.core.crypto import user_field_context
from app.core.errors import EmailNotVerifiedError, WrongPasswordError
from app.core.security import TokenService, hash_password_async, hash_token
from app.core.totp import STEP_SECONDS, code_at, generate_secret
from app.db.identity_scope import identity_scope
from app.db.session import set_rls_context
from app.models import (
    AuditLog,
    ExternalIdentity,
    OAuthIntent,
    ProfileImportAttempt,
    ProfileImportBatch,
    ProfileImportItem,
    ProfileImportRequest,
    ProviderGrant,
    RefreshToken,
    User,
)
from app.models.enums import UserRole
from app.services.account_identity import (
    AccountIdentityService,
    IdentityConflict,
    IdentityNotFound,
    IntentBinding,
    InvalidIdentityIntent,
    LastLoginMethod,
    OwnershipRequired,
    VerifiedIdentityClaims,
)
from app.services.auth import MfaChallenge, TokenPair
from app.services.mfa import MfaService
from app.services.profile_import_batch import (
    IMPORT_SCOPE,
    NOTIFICATION_SCOPE,
    GrantRequired,
    IdempotencyConflict,
    ImportItemSpec,
    ProfileImportBatchService,
    ProviderGrantService,
)
from tests.conftest import POSTGRES_URL
from tests.test_profile_import_batch_pg import cipher as cipher
from tests.test_profile_import_batch_pg import claim, make_batch, publish, scoped, seed_profile

pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="needs disposable PostgreSQL")
PASSWORD = "synthetic local password"
ISSUER = "https://issuer.example.test"
SECOND_ISSUER = "https://second.example.test"
NEXT = "/vacancies/123?source=profile"


@pytest.fixture
def tokens(settings):
    return TokenService(settings)


@asynccontextmanager
async def identity_session(db, actor_id=None):
    async with db.sessionmaker() as session:
        if actor_id is not None:
            role = await session.scalar(select(User.role).where(User.id == actor_id))
            await set_rls_context(session, actor_id, role)
        yield session


async def seed_user(db, *, role=UserRole.CANDIDATE, verified=True, totp=None, password=PASSWORD):
    user_id = uuid.uuid4()
    password_hash = await hash_password_async(password) if password else "!"
    async with scoped(db) as session:
        session.add(
            User(
                id=user_id,
                email=f"{user_id}@example.test",
                email_verified=verified,
                role=role,
                password_hash=password_hash,
                totp_enabled=totp is not None,
                totp_secret_enc=totp,
            )
        )
        await session.commit()
    return user_id


async def create_flow(db, cipher, tokens, *, binding, issuer=ISSUER, password=PASSWORD):
    state = secrets.token_urlsafe(24)
    async with identity_session(db, binding.actor_id) as session:
        service = AccountIdentityService(session, tokens, cipher)
        intent = await service.create_intent(
            binding=binding,
            issuer=issuer,
            state=state,
            next_path=NEXT,
            transaction={"verifier": secrets.token_urlsafe(32)},
            password=password,
        )
        await session.commit()
    return intent, state


async def consume(db, cipher, tokens, binding, intent, state):
    async with identity_session(db, binding.actor_id) as session:
        consumed = await AccountIdentityService(session, tokens, cipher).consume_intent(
            intent,
            actor_id=binding.actor_id,
            browser_binding=binding.browser_binding,
            purpose=binding.purpose,
            state=state,
        )
        await session.commit()
    return consumed


async def link(db, cipher, tokens, binding, claims):
    intent, state = await create_flow(db, cipher, tokens, binding=binding, issuer=claims.issuer)
    consumed = await consume(db, cipher, tokens, binding, intent, state)
    async with identity_session(db, binding.actor_id) as session:
        identity = await AccountIdentityService(session, tokens, cipher).complete_link(
            intent,
            binding=binding,
            completion_token=consumed.completion_token,
            claims=claims,
        )
        await session.commit()
    return identity


async def test_proof_binding_password_and_safe_next(db, cipher, tokens):
    user, other = await seed_user(db), await seed_user(db)
    binding = IntentBinding(user, secrets.token_urlsafe(24), "linkedin", "link")
    with pytest.raises(WrongPasswordError):
        await create_flow(db, cipher, tokens, binding=binding, password="wrong")
    with pytest.raises(OwnershipRequired):
        await create_flow(db, cipher, tokens, binding=binding, password=None)
    async with identity_session(db, user) as session:
        service = AccountIdentityService(session, tokens, cipher)
        for unsafe in (
            "https://other.example.test",
            "//other.example.test",
            "/%2fother.example.test",
            "/%255cother.example.test",
            "/%0d%0aother.example.test",
            "/\\other.example.test",
        ):
            with pytest.raises(InvalidIdentityIntent):
                await service.create_intent(
                    binding=binding,
                    issuer=ISSUER,
                    state=secrets.token_urlsafe(24),
                    next_path=unsafe,
                    transaction={},
                    password=PASSWORD,
                )
    intent, state = await create_flow(db, cipher, tokens, binding=binding)
    for invalid, invalid_state in (
        (replace(binding, actor_id=other), state),
        (replace(binding, purpose="login"), state),
        (replace(binding, browser_binding=secrets.token_urlsafe(24)), state),
        (binding, secrets.token_urlsafe(24)),
    ):
        with pytest.raises(InvalidIdentityIntent):
            await consume(db, cipher, tokens, invalid, intent, invalid_state)
    consumed = await consume(db, cipher, tokens, binding, intent, state)
    assert (
        consumed.next_path == NEXT and consumed.provider == "linkedin" and consumed.issuer == ISSUER
    )
    with pytest.raises(InvalidIdentityIntent):
        await consume(db, cipher, tokens, binding, intent, state)
    async with identity_session(db, user) as session:
        service = AccountIdentityService(session, tokens, cipher)
        row = await session.get(OAuthIntent, intent)
        assert row.transaction_enc is None and row.completed_at is None
        for bad_binding, claims in (
            (replace(binding, provider="hh"), VerifiedIdentityClaims(ISSUER, "person")),
            (binding, VerifiedIdentityClaims(SECOND_ISSUER, "person")),
            (binding, {"issuer": ISSUER, "subject": "person"}),
        ):
            with pytest.raises(InvalidIdentityIntent):
                await service.complete_link(
                    intent,
                    binding=bad_binding,
                    completion_token=consumed.completion_token,
                    claims=claims,
                )
        await service.complete_link(
            intent,
            binding=binding,
            completion_token=consumed.completion_token,
            claims=VerifiedIdentityClaims(ISSUER, "person"),
        )
        await session.commit()
    other_provider = replace(binding, provider="hh")
    other_intent, other_state = await create_flow(
        db,
        cipher,
        tokens,
        binding=other_provider,
        issuer=SECOND_ISSUER,
    )
    other_consumed = await consume(db, cipher, tokens, other_provider, other_intent, other_state)
    assert (other_consumed.provider, other_consumed.issuer) == ("hh", SECOND_ISSUER)


async def test_concurrent_identity_ownership_exact_pairs_and_same_owner(db, cipher, tokens):
    users = (await seed_user(db), await seed_user(db))
    bindings = [
        IntentBinding(user, secrets.token_urlsafe(24), "linkedin", "link") for user in users
    ]
    flows = [await create_flow(db, cipher, tokens, binding=binding) for binding in bindings]
    consumed = [
        await consume(db, cipher, tokens, binding, intent, state)
        for binding, (intent, state) in zip(bindings, flows, strict=True)
    ]
    barrier = asyncio.Barrier(2)
    claims = VerifiedIdentityClaims(ISSUER, "SameSubject")

    async def compete(binding, flow, proof):
        async with identity_session(db, binding.actor_id) as session:
            await barrier.wait()
            try:
                identity_id = await AccountIdentityService(session, tokens, cipher).complete_link(
                    flow[0],
                    binding=binding,
                    completion_token=proof.completion_token,
                    claims=claims,
                )
            except IdentityConflict:
                await session.rollback()
                return None
            await session.commit()
            return identity_id

    result = await asyncio.wait_for(
        asyncio.gather(
            *(compete(*args) for args in zip(bindings, flows, consumed, strict=True)),
        ),
        timeout=12,
    )
    [winner] = [identity for identity in result if identity is not None]
    winner_binding = bindings[result.index(winner)]
    async with identity_session(db, winner_binding.actor_id) as session:
        assert await session.scalar(select(func.count()).select_from(ExternalIdentity)) == 1
        row = await session.get(ExternalIdentity, winner)
        assert row.user_id == winner_binding.actor_id
    async with identity_session(db, users[1 - result.index(winner)]) as session:
        assert await session.scalar(select(func.count()).select_from(ExternalIdentity)) == 0
    assert await link(db, cipher, tokens, winner_binding, claims) == winner
    second = await link(
        db,
        cipher,
        tokens,
        replace(winner_binding, provider="hh"),
        VerifiedIdentityClaims(SECOND_ISSUER, "SameSubject"),
    )
    assert second != winner
    case_variant = await link(
        db,
        cipher,
        tokens,
        winner_binding,
        VerifiedIdentityClaims(ISSUER, "samesubject"),
    )
    assert case_variant not in {winner, second}


@pytest.mark.parametrize("role", [UserRole.CANDIDATE, UserRole.ADMIN])
async def test_login_callback_commits_one_result_and_preserves_mfa(db, cipher, tokens, role):
    actor = await seed_user(db, role=role)
    secret = generate_secret()
    if role == UserRole.ADMIN:
        async with scoped(db) as session:
            user = await session.get(User, actor)
            user.totp_enabled = True
            user.totp_secret_enc = cipher.encrypt(secret, user_field_context("totp", actor))
            await session.commit()
    claims = VerifiedIdentityClaims(ISSUER, "subject")
    await link(
        db,
        cipher,
        tokens,
        IntentBinding(actor, secrets.token_urlsafe(24), "linkedin", "link"),
        claims,
    )
    binding = IntentBinding(None, secrets.token_urlsafe(24), "linkedin", "login")
    intent, state = await create_flow(db, cipher, tokens, binding=binding)
    consumed = await consume(db, cipher, tokens, binding, intent, state)
    barrier = asyncio.Barrier(2)

    async def complete():
        async with identity_session(db) as session:
            await barrier.wait()
            try:
                completed = await AccountIdentityService(session, tokens, cipher).complete_login(
                    intent,
                    binding=binding,
                    completion_token=consumed.completion_token,
                    claims=claims,
                )
                assert await session.scalar(select(ExternalIdentity.id)) is None
                assert await session.scalar(select(OAuthIntent.id)) is None
                return completed
            except InvalidIdentityIntent:
                await session.rollback()
                return None

    results = await asyncio.wait_for(asyncio.gather(complete(), complete()), timeout=12)
    [success] = [result for result in results if result is not None]
    assert (success.user_id, success.role, success.next_path) == (actor, role, NEXT)
    async with identity_session(db) as session:
        async with identity_scope(
            session, intent_id=str(intent), browser_hash=hash_token(binding.browser_binding)
        ):
            row = await session.get(OAuthIntent, intent)
            assert row.completed_at and row.completion_hash is None
        user = await session.get(User, actor)
        assert user.email_verified and user.email == f"{actor}@example.test"
        assert len(await ProviderGrantService(session).list_grants(actor)) == 0
        refresh_count = await session.scalar(select(func.count()).select_from(RefreshToken))
        if role == UserRole.ADMIN:
            assert isinstance(success.result, MfaChallenge) and success.result.enrolled
            assert refresh_count == 0
            code = code_at(secret, int(time.time()) // STEP_SECONDS)
            pair = await MfaService(session, tokens, cipher).verify(success.result.mfa_token, code)
            assert tokens.decode_access(pair.access_token).user_id == actor
        else:
            assert isinstance(success.result, TokenPair)
            assert refresh_count == 1
            assert tokens.decode_access(success.result.access_token).role == role


async def test_login_no_email_merging_and_preserves_unverified_state(db, cipher, tokens):
    actor = await seed_user(db)
    binding = IntentBinding(None, secrets.token_urlsafe(24), "linkedin", "login")
    intent, state = await create_flow(db, cipher, tokens, binding=binding)
    proof = await consume(db, cipher, tokens, binding, intent, state)
    async with identity_session(db) as session:
        with pytest.raises(IdentityNotFound):
            await AccountIdentityService(session, tokens, cipher).complete_login(
                intent,
                binding=binding,
                completion_token=proof.completion_token,
                claims=VerifiedIdentityClaims(ISSUER, f"{actor}@example.test"),
            )
    claims = VerifiedIdentityClaims(ISSUER, "linked-before-verification-change")
    await link(db, cipher, tokens, replace(binding, actor_id=actor, purpose="link"), claims)
    async with scoped(db) as session:
        user = await session.get(User, actor)
        user.email_verified = False
        await session.commit()
    intent, state = await create_flow(db, cipher, tokens, binding=binding)
    proof = await consume(db, cipher, tokens, binding, intent, state)
    async with identity_session(db) as session:
        with pytest.raises(EmailNotVerifiedError):
            await AccountIdentityService(session, tokens, cipher).complete_login(
                intent,
                binding=binding,
                completion_token=proof.completion_token,
                claims=claims,
            )
    async with identity_session(db) as session:
        assert await session.scalar(select(func.count()).select_from(RefreshToken)) == 0
        async with identity_scope(
            session, intent_id=str(intent), browser_hash=hash_token(binding.browser_binding)
        ):
            assert (await session.get(OAuthIntent, intent)).completed_at is None


async def test_concurrent_unlink_preserves_one_working_method(db, cipher, tokens):
    actor = await seed_user(db)
    binding = IntentBinding(actor, secrets.token_urlsafe(24), "linkedin", "link")
    first = await link(db, cipher, tokens, binding, VerifiedIdentityClaims(ISSUER, "first"))
    second = await link(db, cipher, tokens, binding, VerifiedIdentityClaims(ISSUER, "second"))
    async with scoped(db) as session:
        user = await session.get(User, actor)
        user.password_hash = "!"
        await session.commit()
    barrier = asyncio.Barrier(2)

    async def unlink(identity_id):
        async with identity_session(db, actor) as session:
            await barrier.wait()
            try:
                await AccountIdentityService(session, tokens, cipher).unlink(actor, identity_id)
            except LastLoginMethod:
                await session.rollback()
                return False
            await session.commit()
            return True

    results = await asyncio.wait_for(asyncio.gather(unlink(first), unlink(second)), timeout=10)
    assert sum(results) == 1
    async with scoped(db, actor) as session:
        [retained] = await AccountIdentityService(session, tokens, cipher).list_identities(actor)
        assert retained.identity_id == (second if results[0] else first)


async def test_consent_issue_is_separate_and_retry_keeps_exact_identity(db, cipher, tokens):
    actor = await seed_profile(db)
    async with scoped(db) as session:
        user = await session.get(User, actor)
        user.password_hash = await hash_password_async(PASSWORD)
        await session.commit()
    binding = IntentBinding(actor, secrets.token_urlsafe(24), "linkedin", "link")
    primary = await link(db, cipher, tokens, binding, VerifiedIdentityClaims(ISSUER, "primary"))
    secondary = await link(db, cipher, tokens, binding, VerifiedIdentityClaims(ISSUER, "secondary"))
    other = await seed_user(db)
    async with scoped(db, other) as session:
        with pytest.raises(GrantRequired):
            await ProviderGrantService(session).grant(
                other,
                "linkedin",
                IMPORT_SCOPE,
                identity_id=primary,
            )
    async with scoped(db, actor) as session:
        grants = ProviderGrantService(session)
        assert await grants.list_grants(actor) == ()
        original = await grants.grant(actor, "linkedin", IMPORT_SCOPE, identity_id=primary)
        notifications = await grants.grant(
            actor, "linkedin", NOTIFICATION_SCOPE, identity_id=primary
        )
        assert notifications.grant_id != original.grant_id
        assert await grants.grant(actor, "linkedin", IMPORT_SCOPE, identity_id=primary) == original
        item = ImportItemSpec(uuid.uuid4(), "linkedin", original.grant_id)
        imports = ProfileImportBatchService(session, cipher)
        batch = await imports.create(
            actor, [item], idempotency_key="create", available_kinds={"linkedin"}
        )
        unbound = await imports.create(
            actor,
            [replace(item, consent_id=None)],
            idempotency_key="unbound",
            available_kinds={"linkedin"},
        )
        assert unbound.sources[0].status == "consent_required"
        await session.commit()
    old = batch.sources[0].attempt_id
    attempt = await claim(db, cipher, actor, batch.batch_id, item.item_id, old)
    async with scoped(db, actor) as session:
        grants = ProviderGrantService(session)
        await grants.revoke(actor, original.grant_id)
        assert await grants.check_grant(actor, notifications.grant_id, NOTIFICATION_SCOPE)
        replacement = await grants.grant(actor, "linkedin", IMPORT_SCOPE, identity_id=primary)
        other_grant = await grants.grant(actor, "linkedin", IMPORT_SCOPE, identity_id=secondary)
        await session.commit()
    assert not await publish(db, cipher, attempt, data={"title": "revoked result"})
    async with scoped(db, actor) as session:
        imports = ProfileImportBatchService(session, cipher)
        assert (
            await imports.create(actor, [item], idempotency_key="create", available_kinds=set())
        ).batch_id == batch.batch_id
        with pytest.raises(IdempotencyConflict):
            await imports.create(
                actor,
                [replace(item, consent_id=other_grant.grant_id)],
                idempotency_key="create",
                available_kinds={"linkedin"},
            )
        kwargs = dict(
            expected_attempt_id=old, idempotency_key="retry", available_kinds={"linkedin"}
        )
        retry = await imports.retry(actor, batch.batch_id, item.item_id, **kwargs)
        await session.commit()
    new_attempt = await claim(
        db, cipher, actor, batch.batch_id, item.item_id, retry.attempt_id, admit=False
    )
    assert (new_attempt.grant_id, new_attempt.identity_id) == (replacement.grant_id, primary)
    async with scoped(db, actor) as session:
        grants = ProviderGrantService(session)
        await grants.revoke(actor, replacement.grant_id)
        await grants.grant(actor, "linkedin", IMPORT_SCOPE, identity_id=primary)
        replay = await ProfileImportBatchService(session, cipher).retry(
            actor, batch.batch_id, item.item_id, **kwargs
        )
        assert replay.attempt_id == retry.attempt_id and not replay.should_enqueue
        await grants.revoke(actor, notifications.grant_id)
        await session.commit()
        assert not await grants.check_grant(actor, notifications.grant_id, NOTIFICATION_SCOPE)
        audit = await session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == "provider_grant.revoked",
                AuditLog.target_id == notifications.grant_id,
            )
        )
        assert audit == 1
    async with identity_session(db, actor) as session:
        await AccountIdentityService(session, tokens, cipher).unlink(actor, primary)
        await session.commit()
        grants = await ProviderGrantService(session).list_grants(actor)
        assert all(row.revoked_at for row in grants if row.identity_id == primary)
        assert any(row.revoked_at is None for row in grants if row.identity_id == secondary)


async def test_identity_rls_limits_owners_anonymous_and_worker(db, cipher, tokens):
    owner, stranger = await seed_user(db), await seed_user(db)
    owner_binding = IntentBinding(owner, secrets.token_urlsafe(24), "linkedin", "link")
    stranger_binding = replace(owner_binding, actor_id=stranger)
    owner_claims = VerifiedIdentityClaims(ISSUER, "only-owner")
    stranger_claims = VerifiedIdentityClaims(ISSUER, "only-stranger")
    owner_identity = await link(db, cipher, tokens, owner_binding, owner_claims)
    stranger_identity = await link(db, cipher, tokens, stranger_binding, stranger_claims)
    async with identity_session(db, owner) as session:
        grant = await ProviderGrantService(session).grant(
            owner,
            "linkedin",
            IMPORT_SCOPE,
            identity_id=owner_identity,
        )
        await session.commit()
        assert list(await session.scalars(select(ExternalIdentity.id))) == [owner_identity]
        assert list(await session.scalars(select(OAuthIntent.actor_id))) == [owner]
    async with identity_session(db, stranger) as session:
        assert list(await session.scalars(select(ExternalIdentity.id))) == [stranger_identity]
        assert list(await session.scalars(select(OAuthIntent.actor_id))) == [stranger]
        foreign_identity = await session.execute(
            update(ExternalIdentity)
            .where(ExternalIdentity.id == owner_identity)
            .values(provider="hh")
        )
        foreign_intent = await session.execute(
            update(OAuthIntent).where(OAuthIntent.actor_id == owner).values(next_path="/changed")
        )
        assert foreign_identity.rowcount == foreign_intent.rowcount == 0
        await session.commit()

    browser = replace(owner_binding, actor_id=None, purpose="login")
    login_id, state = await create_flow(db, cipher, tokens, binding=browser)
    other_login_id, _ = await create_flow(db, cipher, tokens, binding=browser)
    async with identity_session(db) as session:
        async with identity_scope(
            session, intent_id=str(login_id), browser_hash=hash_token(browser.browser_binding)
        ):
            assert list(await session.scalars(select(OAuthIntent.id))) == [login_id]
        async with identity_scope(
            session, intent_id=str(other_login_id), browser_hash=hash_token("wrong binding")
        ):
            assert not list(await session.scalars(select(OAuthIntent.id)))
        async with identity_scope(session, issuer=ISSUER, subject=owner_claims.subject):
            assert list(await session.scalars(select(ExternalIdentity.id))) == [owner_identity]
            forbidden = await session.execute(
                update(ExternalIdentity)
                .where(ExternalIdentity.id == owner_identity)
                .values(provider="hh")
            )
            assert forbidden.rowcount == 0
        service = AccountIdentityService(session, tokens, cipher)
        proof = await service.consume_intent(
            login_id,
            actor_id=None,
            browser_binding=browser.browser_binding,
            purpose="login",
            state=state,
        )
        assert await session.scalar(select(OAuthIntent.id)) is None
        await session.commit()
        result = await service.complete_login(
            login_id,
            binding=browser,
            completion_token=proof.completion_token,
            claims=owner_claims,
        )
        assert result.user_id == owner
        assert await session.scalar(select(OAuthIntent.id)) is None
        assert await session.scalar(select(ExternalIdentity.id)) is None
    async with scoped(db) as session:
        assert await session.scalar(select(ExternalIdentity.id)) is None
        assert await session.scalar(select(OAuthIntent.id)) is None
        async with identity_scope(session, grant_id=str(grant.grant_id)):
            assert list(await session.scalars(select(ExternalIdentity.id))) == [owner_identity]
            assert await session.scalar(select(OAuthIntent.id)) is None
        assert await ProviderGrantService(session).check_grant(owner, grant.grant_id, IMPORT_SCOPE)
        assert await session.scalar(select(ExternalIdentity.id)) is None


async def test_import_tables_deny_other_actors_in_sql(db, cipher):
    owner = await seed_profile(db)
    stranger = await seed_profile(db)
    await make_batch(db, cipher, owner)
    tables = (
        ProfileImportBatch,
        ProfileImportItem,
        ProfileImportAttempt,
        ProfileImportRequest,
        ProviderGrant,
    )
    for actor, expected in ((owner, 1), (stranger, 0), (None, 1)):
        async with scoped(db, actor) as session:
            for table in tables:
                assert await session.scalar(select(func.count()).select_from(table)) == expected
