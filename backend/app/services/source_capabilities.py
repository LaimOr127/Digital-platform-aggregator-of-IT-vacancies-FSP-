"""Authoritative internal capability schema; HTTP owners can derive their schema from it.

Availability describes implemented operations with valid local configuration, not provider
reachability, permission grants, a connected user, or a successful delivery.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.integrations.contact_channels import Channel
from app.integrations.notifier import SmtpNotifier


class Source(StrEnum):
    PDF_DOCX = "pdf_docx"
    FSP = "fsp"
    HH = "hh"
    LINKEDIN = "linkedin"
    INDEED = "indeed"
    BOSS = "boss"
    ZHAOPIN = "zhaopin"
    JOB51 = "51job"


class Operation(StrEnum):
    FILE_TEXT = "file_text"
    PROFILE_IMPORT = "profile_import"
    SIGN_IN = "sign_in"
    VACANCY_SEARCH = "vacancy_search"
    APPLICATION_SEND = "application_send"
    CONTACT_ACTION = "contact_action"
    NOTIFICATION_QUEUE = "notification_queue"


class Capability(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str
    operation: Operation
    available: bool
    reason: str | None
    required_access: str
    fields: tuple[str, ...] = ()
    documentation: tuple[str, ...]


class CapabilityUnavailableError(ServiceUnavailableError):
    """Stable existing API code; reason is a safe static capability description."""

    def __init__(self, capability: Capability) -> None:
        self.capability = capability
        super().__init__(capability.reason or "Operation unavailable")


_SOURCES = {
    Source.PDF_DOCX: ("Own PDF with text layer or DOCX", ("docs/integrations.md",)),
    Source.FSP: ("Verified owned FSP link; existing demo contract only", ("docs/integrations.md",)),
    Source.HH: (
        "Registered application, approved operation rights and applicant OAuth token",
        (
            "https://api.hh.ru/openapi/redoc",
            "https://github.com/hhru/api/blob/master/docs/authorization.md",
        ),
    ),
    Source.LINKEDIN: (
        "OIDC product and openid/profile/email; separate portability product for full profile",
        (
            "https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2",
            "https://www.linkedin.com/legal/l/portability-api-terms",
        ),
    ),
    Source.INDEED: (
        "ATS partner and employer registration/OAuth; personal profile API not confirmed",
        ("https://docs.indeed.com/candidate-sync-apis",),
    ),
    Source.BOSS: (
        "Partner contract and operation rights not confirmed",
        ("https://www.zhipin.com/",),
    ),
    Source.ZHAOPIN: (
        "Partner contract and operation rights not confirmed",
        ("https://www.zhaopin.com/",),
    ),
    Source.JOB51: (
        "Partner contract and operation rights not confirmed",
        ("https://we.51job.com/service",),
    ),
}
_CHANNELS = {
    Channel.EMAIL: ("Published permitted address", ("https://www.rfc-editor.org/rfc/rfc6068",)),
    Channel.TELEGRAM: (
        "Published username; bot delivery requires user initiation and account binding",
        ("https://core.telegram.org/api/links", "https://core.telegram.org/bots/faq"),
    ),
    Channel.WHATSAPP: (
        "Published number; delivery requires Business Platform, consent, templates and market",
        ("https://faq.whatsapp.com/5913398998672934", "https://whatsappbusiness.com/policy/"),
    ),
    Channel.SMS: (
        "Published international number; delivery requires provider, sender and country route",
        ("https://www.rfc-editor.org/rfc/rfc5724",),
    ),
    Channel.WECHAT: (
        "Voluntary identifier; delivery requires verified Tencent product and organization",
        (
            "https://developers.weixin.qq.com/doc/oplatform/Website_App/WeChat_Login/Wechat_Login.html",
        ),
    ),
}


def source_capability(source: Source, operation: Operation, settings: Settings) -> Capability:
    source, operation = Source(source), Operation(operation)
    access, docs = _SOURCES[source]
    available = False
    reason = "Operation is not implemented; provider rights and configuration are not confirmed"
    fields = ()
    if source == Source.PDF_DOCX and operation == Operation.FILE_TEXT:
        available, reason, fields = True, None, ("text",)
    elif source == Source.FSP and operation == Operation.PROFILE_IMPORT:
        available = settings.fsp_enabled
        reason = None if available else "FSP production access is not approved; demo contract only"
        fields = (
            (
                "full_name",
                "title",
                "about",
                "grade",
                "specialization",
                "experience_years",
                "city",
                "contacts",
                "skills",
                "unknown_skills",
                "notes",
            )
            if available
            else ()
        )
    elif source == Source.HH:
        reason = "hh live operations disabled pending approved rights and applicant OAuth"
    elif source == Source.LINKEDIN:
        reason = "OIDC and profile portability are separate products; neither is connected"
    elif source == Source.INDEED:
        reason = "Candidate Sync is an ATS/employer product; personal profile access is unconfirmed"
    elif source in {Source.BOSS, Source.ZHAOPIN, Source.JOB51}:
        reason = "Direct API and native export format unconfirmed; use an original PDF/DOCX file"
    return Capability(
        provider=source,
        operation=operation,
        available=available,
        reason=reason,
        required_access=access,
        fields=fields,
        documentation=docs,
    )


def channel_capability(channel: Channel, operation: Operation, settings: Settings) -> Capability:
    channel, operation = Channel(channel), Operation(operation)
    access, docs = _CHANNELS[channel]
    available = operation == Operation.CONTACT_ACTION
    reason = (
        None if available else "Automatic delivery is not connected; a contact action is available"
    )
    if channel == Channel.EMAIL and operation == Operation.NOTIFICATION_QUEUE:
        access = (
            "Existing transactional outbox and configured SMTP; eligible recipient resolved at send"
        )
        try:
            SmtpNotifier(settings)  # validates configuration without opening any network connection
            if not settings.smtp_host.strip() or not 1 <= settings.smtp_port <= 65535:
                raise ValueError("Invalid SMTP configuration")
            available, reason = True, None
        except (RuntimeError, ValueError):
            available, reason = False, "SMTP configuration is invalid"
    return Capability(
        provider=channel,
        operation=operation,
        available=available,
        reason=reason,
        required_access=access,
        documentation=docs,
    )


def require_capability(capability: Capability) -> None:
    if not capability.available:
        raise CapabilityUnavailableError(capability)


def list_capabilities(settings: Settings) -> list[Capability]:
    source_operations = (
        Operation.FILE_TEXT,
        Operation.PROFILE_IMPORT,
        Operation.SIGN_IN,
        Operation.VACANCY_SEARCH,
        Operation.APPLICATION_SEND,
    )
    return [source_capability(s, op, settings) for s in Source for op in source_operations] + [
        channel_capability(c, op, settings)
        for c in Channel
        for op in (Operation.CONTACT_ACTION, Operation.NOTIFICATION_QUEUE)
    ]
