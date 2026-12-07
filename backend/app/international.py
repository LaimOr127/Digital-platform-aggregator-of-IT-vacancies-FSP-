"""Composition of the international import and identity services.

Endpoints and credentials come only from explicit trusted bootstrap configuration.
HTTP bodies select a registered key and can never supply an endpoint or issuer.
"""

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import get_args
from uuid import UUID

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.external_identity import VerifiedLogin
from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.errors import AppError, NotFoundError, ServiceUnavailableError, UnauthorizedError
from app.core.security import TokenService
from app.core.timeutil import as_aware
from app.integrations.fsp import FspClient
from app.integrations.oidc import OidcFailure, OidcProvider, OidcRelyingParty, OidcTransaction
from app.models.enums import UserRole
from app.repositories.candidates import CandidateProfileRepository
from app.repositories.fsp import FspLinkRepository
from app.schemas.external_identity import (
    ExternalChallengeOut,
    ExternalFlowDenied,
    ExternalFlowDeniedOut,
    ExternalIdentityOut,
    ExternalLinkCompleteOut,
    ExternalLinkStartIn,
    ExternalProofIn,
    ExternalStartIn,
    ImportGrantOut,
    LocalImportGrantIn,
    internal_portal_path,
)
from app.schemas.import_batches import (
    BatchVersionConflict as HttpBatchVersionConflict,
)
from app.schemas.import_batches import (
    ImportApplyIn,
    ImportApplyOut,
    ImportBatchIn,
    ImportBatchOut,
    ImportCapabilities,
    ImportConflictOut,
    ImportFieldOut,
    ImportItemOut,
    ImportRetryIn,
    ImportSourceCapability,
    ImportSourceError,
    ImportVariantOut,
    ProfileField,
)
from app.schemas.import_batches import (
    ImportConflict as HttpImportConflict,
)
from app.schemas.import_batches import (
    ProfileVersionConflict as HttpProfileVersionConflict,
)
from app.services.access import Action, Principal, policy
from app.services.account_identity import (
    AccountIdentityService,
    IntentBinding,
    VerifiedIdentityClaims,
)
from app.services.profile_import import FspImportService
from app.services.profile_import_batch import (
    IMPORT_SCOPE,
    BatchVersionConflict,
    BatchView,
    IdempotencyConflict,
    ImportConflict,
    ImportItemSpec,
    InvalidImport,
    ProfileImportBatchService,
    ProfileVersionConflict,
    ProviderGrantService,
    SourceUnavailable,
    UploadConflict,
)
from app.services.profile_import_sources import ProfileImportSources, SourceLimits
from app.services.resume.service import ResumeImportService


@dataclass(frozen=True)
class InternationalConfig:
    providers: Mapping[str, OidcProvider] = field(default_factory=dict)
    oidc_transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False)
    fsp_transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        providers = dict(self.providers)
        if any(not re.fullmatch(r"[a-z0-9][a-z0-9_]{0,31}", key) for key in providers):
            raise ValueError("Invalid configured OIDC provider key")
        if any(not isinstance(provider, OidcProvider) for provider in providers.values()):
            raise ValueError("Invalid configured OIDC provider")
        # Shared callback has no authorization-response issuer parameter in the HTTP contract.
        if len({provider.issuer for provider in providers.values()}) > 1:
            raise ValueError("Shared callback supports one trusted OIDC issuer")
        if any(not provider.issuer.startswith("https://") for provider in providers.values()):
            raise ValueError("Account identity storage requires an HTTPS issuer")
        object.__setattr__(self, "providers", MappingProxyType(providers))


class InvalidOidcCallback(AppError):
    code = "oidc_invalid_callback"


def _safe_next(path: str | None, principal: Principal | None) -> str:
    home = {UserRole.ADMIN: "/admin", UserRole.EMPLOYER: "/company"}.get(
        principal.role if principal else None,
        "/app",
    )
    try:
        path = internal_portal_path(path or home)
    except ValueError:
        return home
    return path if principal is None or path == home or path.startswith(home + "/") else home


class ExternalIdentityOperations:
    def __init__(
        self,
        session: AsyncSession,
        principal: Principal | None,
        cipher: FieldCipher,
        tokens: TokenService,
        config: InternationalConfig,
    ) -> None:
        self.session = session
        self.principal = principal
        self.config = config
        self.identities = AccountIdentityService(session, tokens, cipher)
        self.grants = ProviderGrantService(session)

    def _owner(self) -> Principal:
        if self.principal is None:
            raise UnauthorizedError("Authentication required")
        return self.principal

    def _provider(self, key: str) -> OidcProvider:
        provider = self.config.providers.get(key)
        if provider is None or not provider.approved:
            raise ServiceUnavailableError("External sign-in is not configured")
        return provider

    async def begin(
        self,
        purpose: str,
        data: ExternalStartIn,
        browser_binding: str,
    ) -> ExternalChallengeOut:
        if purpose == "import_profile":
            self._owner()
            raise ServiceUnavailableError("External profile import rights are not confirmed")
        if purpose not in {"login", "link"}:
            raise InvalidOidcCallback()
        actor = self._owner().user_id if purpose == "link" else None
        if purpose == "login" and self.principal is not None:
            raise InvalidOidcCallback()
        provider = self._provider(data.provider)
        begin = OidcRelyingParty(provider).begin()
        password = (
            data.current_password.get_secret_value()
            if isinstance(data, ExternalLinkStartIn)
            else None
        )
        operation_id = await self.identities.create_intent(
            binding=IntentBinding(actor, browser_binding, data.provider, purpose),
            issuer=provider.issuer,
            state=begin.transaction.state,
            next_path=data.next,
            transaction=asdict(begin.transaction),
            password=password,
        )
        challenge = ExternalChallengeOut(
            operation_id=operation_id, authorization_url=begin.authorization_url
        )
        await self.session.commit()
        return challenge

    async def _verify(self, data: ExternalProofIn, browser_binding: str, purpose: str):
        actor = self._owner().user_id if purpose == "link" else None
        if purpose == "login" and self.principal is not None:
            raise InvalidOidcCallback()
        consumed = await self.identities.consume_intent(
            data.operation_id,
            actor_id=actor,
            browser_binding=browser_binding,
            purpose=purpose,
            state=data.state,
        )
        # Durable one-use precedes transport; a provider failure requires a fresh begin.
        await self.session.commit()
        provider = self._provider(consumed.provider)
        if consumed.issuer != provider.issuer:
            raise InvalidOidcCallback()
        try:
            transaction = OidcTransaction(**consumed.transaction)
            identity = await OidcRelyingParty(
                provider,
                transport=self.config.oidc_transport,
            ).complete(
                transaction,
                state=data.state,
                code=data.code,
                error="server_error" if data.error == "provider_error" else data.error,
            )
        except (TypeError, ValueError):
            raise InvalidOidcCallback() from None
        except OidcFailure as exc:
            if exc.code == "oidc_access_denied":
                return consumed, ExternalFlowDeniedOut(
                    error=ExternalFlowDenied(
                        code="external_authorization_denied",
                        next=_safe_next(consumed.next_path, self.principal),
                    )
                )
            if exc.retryable or exc.code == "oidc_not_configured":
                raise ServiceUnavailableError(
                    "External sign-in is temporarily unavailable"
                ) from None
            raise InvalidOidcCallback() from None
        return consumed, identity

    async def login(self, data: ExternalProofIn, browser_binding: str):
        consumed, verified = await self._verify(data, browser_binding, "login")
        if isinstance(verified, ExternalFlowDeniedOut):
            return verified
        result = await self.identities.complete_login(
            data.operation_id,
            binding=IntentBinding(None, browser_binding, consumed.provider, "login"),
            completion_token=consumed.completion_token,
            claims=VerifiedIdentityClaims(verified.issuer, verified.subject),
        )
        # Data's existing AuthService issues exactly one local token/MFA result.
        return VerifiedLogin(role=result.role, next=result.next_path, result=result.result)

    async def link(self, data: ExternalProofIn, browser_binding: str):
        actor = self._owner()
        consumed, verified = await self._verify(data, browser_binding, "link")
        if isinstance(verified, ExternalFlowDeniedOut):
            return verified
        identity_id = await self.identities.complete_link(
            data.operation_id,
            binding=IntentBinding(actor.user_id, browser_binding, consumed.provider, "link"),
            completion_token=consumed.completion_token,
            claims=VerifiedIdentityClaims(verified.issuer, verified.subject),
        )
        response = ExternalLinkCompleteOut(
            identity_id=identity_id,
            provider=consumed.provider,
            next=_safe_next(consumed.next_path, actor),
        )
        await self.session.commit()
        return response

    async def authorize_import(self, data: ExternalProofIn, browser_binding: str):
        self._owner()
        raise ServiceUnavailableError("External profile import rights are not confirmed")

    async def list_methods(self) -> list[ExternalIdentityOut]:
        values = await self.identities.list_identities(self._owner().user_id)
        return [ExternalIdentityOut(identity_id=v.identity_id, provider=v.provider) for v in values]

    async def unlink(self, identity_id: UUID) -> None:
        await self.identities.unlink(self._owner().user_id, identity_id)
        await self.session.commit()

    async def grant(self, data: LocalImportGrantIn) -> ImportGrantOut:
        owner = self._owner()
        policy.ensure(owner, Action.PROFILE_MANAGE_OWN)
        grant = await self.grants.grant(owner.user_id, data.provider, IMPORT_SCOPE)
        response = ImportGrantOut(
            grant_id=grant.grant_id, provider=grant.source_code, scope=IMPORT_SCOPE
        )
        await self.session.commit()
        return response

    async def list_grants(self) -> list[ImportGrantOut]:
        owner = self._owner()
        policy.ensure(owner, Action.PROFILE_MANAGE_OWN)
        values = await self.grants.list_grants(owner.user_id)
        return [
            ImportGrantOut(grant_id=v.grant_id, provider=v.source_code, scope=IMPORT_SCOPE)
            for v in values
            if v.scope == IMPORT_SCOPE and v.revoked_at is None
        ]

    async def revoke(self, grant_id: UUID) -> None:
        owner = self._owner()
        policy.ensure(owner, Action.PROFILE_MANAGE_OWN)
        grants = await self.grants.list_grants(owner.user_id)
        if not any(g.grant_id == grant_id and g.scope == IMPORT_SCOPE for g in grants):
            raise NotFoundError("Import permission not found")
        await self.grants.revoke(owner.user_id, grant_id)
        await self.session.commit()


_CONDITIONS = {
    "file": ["own_file", "local_import_consent"],
    "fsp": ["verified_fsp_link", "local_import_consent"],
    "hh": ["registered_app_and_applicant_permission"],
    "linkedin": ["separate_portability_product_and_region"],
    "indeed": ["ats_access_does_not_grant_profile_import"],
    "boss_zhipin": ["partner_access_and_format_unconfirmed"],
    "zhaopin": ["partner_access_and_format_unconfirmed"],
    "51job": ["direct_access_and_export_unconfirmed"],
}
_ERROR_CODES = {
    "file_too_large": "invalid_file",
    "unsupported_file": "invalid_file",
    "file_required": "invalid_file",
    "upload_missing": "invalid_file",
    "source_not_linked": "not_linked",
    "permission_denied": "consent_revoked",
    "provider_rate_limited": "rate_limited",
    "provider_unavailable": "upstream_unavailable",
    "source_timeout": "upstream_unavailable",
    "not_configured": "unavailable",
    "rights_not_confirmed": "unavailable",
}


def make_import_sources(
    session: AsyncSession,
    principal: Principal,
    *,
    settings: Settings,
    fsp: FspClient | None,
    limits: SourceLimits,
    before_io: Callable[[], Awaitable[bool]] | None = None,
) -> ProfileImportSources:
    """One attempt's importers; worker must inject its committed claim/admission guard."""
    return ProfileImportSources(
        settings,
        limits=limits,
        resume_import=ResumeImportService(session, principal, None),
        fsp_import=FspImportService(session, principal, fsp) if fsp is not None else None,
        before_io=before_io,
    )


class ImportBatchOperations:
    def __init__(
        self,
        session: AsyncSession,
        principal: Principal,
        cipher: FieldCipher,
        settings: Settings,
        fsp: FspClient | None,
        limits: SourceLimits,
    ) -> None:
        if principal is None:
            raise UnauthorizedError("Authentication required")
        policy.ensure(principal, Action.PROFILE_MANAGE_OWN)
        self.session = session
        self.principal = principal
        self.service = ProfileImportBatchService(session, cipher)
        self.sources = make_import_sources(
            session,
            principal,
            settings=settings,
            fsp=fsp,
            limits=limits,
        )

    def _executable_kinds(self) -> set[str]:
        return {c.kind for c in self.sources.capabilities() if c.available}

    async def capabilities(self) -> ImportCapabilities:
        grants = await self.service.grants.list_grants(self.principal.user_id)
        consent = {
            g.source_code for g in grants if g.scope == IMPORT_SCOPE and g.revoked_at is None
        }
        profile = await CandidateProfileRepository(
            self.session, self.principal.user_id
        ).own_or_404()
        linked = await FspLinkRepository(self.session, profile.id).own() is not None
        values = []
        for capability in self.sources.capabilities():
            kind = capability.kind
            available = capability.available
            reason = (
                "available"
                if available
                else ("integration_disabled" if kind == "fsp" else "provider_access_unconfirmed")
            )
            action = "upload_file" if kind == "file" else "none"
            if available and kind == "fsp" and not linked:
                available, reason, action = False, "not_linked", "link_fsp"
            elif available and kind not in consent:
                available, reason, action = False, "consent_required", "authorize"
            values.append(
                ImportSourceCapability(
                    kind=kind,
                    available=available,
                    reason=reason,
                    action=action,
                    conditions=_CONDITIONS[kind],
                    formats=["pdf", "docx"] if kind == "file" else [],
                    max_bytes=capability.limits.get("max_bytes"),
                )
            )
        return ImportCapabilities(sources=values)

    async def _mutate(self, operation: Awaitable, project: Callable):
        try:
            value = await operation
            response = project(value)
            await self.session.commit()
            return response
        except (
            ProfileVersionConflict,
            BatchVersionConflict,
            ImportConflict,
            IdempotencyConflict,
        ) as exc:
            if isinstance(exc, ProfileVersionConflict):
                error = HttpProfileVersionConflict(
                    code="profile_version_conflict",
                    message="Read the current profile version",
                    current_profile_version=str(exc.current_version),
                )
            elif isinstance(exc, BatchVersionConflict):
                error = HttpBatchVersionConflict(
                    code="batch_version_conflict",
                    message="Read the current batch version",
                    current_batch_version=str(exc.current_version),
                )
            else:
                code = (
                    "idempotency_conflict"
                    if isinstance(exc, IdempotencyConflict)
                    else "file_content_conflict"
                    if isinstance(exc, UploadConflict)
                    else "invalid_state"
                    if isinstance(exc, SourceUnavailable)
                    else "import_source_state_conflict"
                )
                error = HttpImportConflict(
                    code=code, message="Import operation conflicts with current state"
                )
            await self.session.rollback()
            return ImportConflictOut(error=error)
        except InvalidImport as exc:
            await self.session.rollback()
            if exc.message != "invalid source option":
                raise
            return ImportConflictOut(
                error=HttpImportConflict(
                    code="stale_option",
                    message="Read the current source options",
                )
            )
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _project(view: BatchView) -> ImportBatchOut:
        items = []
        for source in view.sources:
            state, error, retryable = source.status, None, source.retryable
            if state in {"consent_required", "revoked", "cancelled", "superseded"}:
                code = {"consent_required": "consent_required", "revoked": "consent_revoked"}.get(
                    state,
                    "processing_failed",
                )
                state, error = "failed", ImportSourceError(code=code, retryable=False)
            elif state in {"failed", "unavailable"}:
                code = (
                    "unavailable"
                    if state == "unavailable"
                    else _ERROR_CODES.get(source.error_code, "processing_failed")
                )
                error = ImportSourceError(code=code, retryable=retryable)
            action = (
                "upload_file"
                if state == "awaiting_upload"
                else "wait"
                if state in {"queued", "running"}
                else "authorize"
                if error and error.code in {"consent_required", "consent_revoked"}
                else "retry"
                if error and error.retryable
                else "none"
            )
            phase = (
                "waiting"
                if state in {"awaiting_upload", "queued"}
                else "parsing"
                if state == "running" and source.kind == "file"
                else "reading"
                if state == "running"
                else "finished"
            )
            items.append(
                ImportItemOut(
                    item_id=source.item_id,
                    kind=source.kind,
                    attempt_id=source.attempt_id,
                    state=state,
                    phase=phase,
                    done=int(state == "succeeded"),
                    total=1,
                    label="PDF/DOCX" if source.kind == "file" else source.kind,
                    next_action=action,
                    error=error,
                )
            )
        fields = []
        for name in (*get_args(ProfileField), "grade", "specialization"):
            provenance = view.provenance.get(name, {})
            observed = provenance.get("observed_at")
            try:
                updated = as_aware(datetime.fromisoformat(observed)) if observed else None
            except (ValueError, TypeError):
                updated = None
            fields.append(
                ImportFieldOut(
                    field=name,
                    locked=name in {"grade", "specialization"}
                    and view.current.get("confirmed_grade") is not None,
                    current_value=view.current.get(name),
                    current_source=provenance.get("kind", "manual"),
                    current_updated_at=updated,
                    variants=[
                        ImportVariantOut(
                            option_id=option.option_id,
                            item_id=option.item_id,
                            value=option.value,
                            imported_at=as_aware(option.observed_at),
                            source_updated_at=None,
                        )
                        for option in view.options
                        if option.field_path == name
                    ],
                )
            )
        return ImportBatchOut(
            batch_id=view.batch_id,
            base_profile_version=None,
            profile_version=str(view.profile_version),
            batch_version=str(view.batch_version),
            items=items,
            fields=fields,
        )

    async def create(self, data: ImportBatchIn, key: str):
        return await self._mutate(
            self.service.create(
                self.principal.user_id,
                [ImportItemSpec(i.item_id, i.kind, i.consent_id) for i in data.items],
                idempotency_key=key,
                available_kinds=self._executable_kinds(),
            ),
            self._project,
        )

    async def read(self, batch_id: UUID):
        return self._project(await self.service.get(self.principal.user_id, batch_id))

    async def upload(self, batch_id, item_id, expected_attempt_id, content, media_type):
        async def upload():
            await self.service.put_file(
                self.principal.user_id,
                batch_id,
                item_id,
                expected_attempt_id=expected_attempt_id,
                content=content,
                media_type=media_type,
            )
            return await self.service.get(self.principal.user_id, batch_id)

        return await self._mutate(upload(), self._project)

    async def retry(self, batch_id: UUID, item_id: UUID, data: ImportRetryIn, key: str):
        async def retry():
            await self.service.retry(
                self.principal.user_id,
                batch_id,
                item_id,
                expected_attempt_id=data.expected_attempt_id,
                idempotency_key=key,
                available_kinds=self._executable_kinds(),
            )
            return await self.service.get(self.principal.user_id, batch_id)

        return await self._mutate(retry(), self._project)

    async def apply(self, batch_id: UUID, data: ImportApplyIn, key: str):
        return await self._mutate(
            self.service.apply(
                self.principal.user_id,
                batch_id,
                expected_profile_version=int(data.expected_profile_version),
                expected_batch_version=int(data.expected_batch_version),
                selections={selection.field: selection.option_id for selection in data.selections},
                idempotency_key=key,
            ),
            lambda value: ImportApplyOut(
                batch_id=value.batch_id,
                profile_version=str(value.profile_version),
                changed_fields=list(value.applied_fields),
            ),
        )


def register_international_operations(app: FastAPI) -> None:
    def identity_factory(session, principal, cipher):
        return ExternalIdentityOperations(
            session,
            principal,
            cipher,
            app.state.tokens,
            app.state.international,
        )

    app.state.external_identity_operations = identity_factory

    def batch_factory(session, principal, cipher):
        return ImportBatchOperations(
            session,
            principal,
            cipher,
            app.state.settings,
            app.state.fsp_client,
            app.state.import_source_limits,
        )

    app.state.import_batch_operations = batch_factory
