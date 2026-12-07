import asyncio
import secrets
import time
import uuid
from dataclasses import replace

import pytest
from sqlalchemy import func, select

from app.core.crypto import user_field_context
from app.core.errors import EmailNotVerifiedError, WrongPasswordError
from app.core.security import TokenService, hash_password_async
from app.core.totp import STEP_SECONDS, code_at, generate_secret
from app.models import AuditLog, ExternalIdentity, OAuthIntent, RefreshToken, User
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
from tests.test_profile_import_batch_pg import claim, publish, scoped, seed_profile

pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="needs disposable PostgreSQL")
PASSWORD = "synthetic local password"
ISSUER = "https://issuer.example.test"
SECOND_ISSUER = "https://second.example.test"
NEXT = "/vacancies/123?source=profile"


@pytest.fixture
def tokens(settings):
    return TokenService(settings)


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
    async with scoped(db) as session:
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
    async with scoped(db) as session:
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
    async with scoped(db) as session:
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
    async with scoped(db) as session:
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
    async with scoped(db) as session:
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
        async with scoped(db) as session:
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
    async with scoped(db) as session:
        assert await session.scalar(select(func.count()).select_from(ExternalIdentity)) == 1
        row = await session.get(ExternalIdentity, winner)
        assert row.user_id == bindings[result.index(winner)].actor_id
    winner_binding = bindings[result.index(winner)]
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
        async with scoped(db) as session:
            await barrier.wait()
            try:
                return await AccountIdentityService(session, tokens, cipher).complete_login(
                    intent,
                    binding=binding,
                    completion_token=consumed.completion_token,
                    claims=claims,
                )
            except InvalidIdentityIntent:
                await session.rollback()
                return None

    results = await asyncio.wait_for(asyncio.gather(complete(), complete()), timeout=12)
    [success] = [result for result in results if result is not None]
    assert (success.user_id, success.role, success.next_path) == (actor, role, NEXT)
    async with scoped(db) as session:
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
    async with scoped(db) as session:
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
    async with scoped(db) as session:
        with pytest.raises(EmailNotVerifiedError):
            await AccountIdentityService(session, tokens, cipher).complete_login(
                intent,
                binding=binding,
                completion_token=proof.completion_token,
                claims=claims,
            )
    async with scoped(db) as session:
        assert await session.scalar(select(func.count()).select_from(RefreshToken)) == 0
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
        async with scoped(db) as session:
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
    async with scoped(db) as session:
        await AccountIdentityService(session, tokens, cipher).unlink(actor, primary)
        await session.commit()
        grants = await ProviderGrantService(session).list_grants(actor)
        assert all(row.revoked_at for row in grants if row.identity_id == primary)
        assert any(row.revoked_at is None for row in grants if row.identity_id == secondary)
