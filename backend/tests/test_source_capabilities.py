"""Capability promises are matched by executable local adapters, never live provider calls."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import ForbiddenError
from app.integrations.contact_channels import (
    Channel,
    ContactAction,
    InvalidContactActionError,
    build_contact_action,
)
from app.integrations.sources import (
    enqueue_email_notification,
    extract_source_text,
    import_source_profile,
)
from app.models.enums import RecipientType
from app.schemas.profile_import import ProfileDraftOut
from app.services.source_capabilities import (
    Capability,
    CapabilityUnavailableError,
    Operation,
    Source,
    channel_capability,
    list_capabilities,
    require_capability,
    source_capability,
)
from tests.resume_files import docx, pdf

_TELEGRAM_CONTACT_FORMS = (
    "{}",
    "@{}",
    "https://t.me/{}",
    "https://{}.t.me",
    "https://{}.t.me/",
)


@pytest.mark.parametrize("template", _TELEGRAM_CONTACT_FORMS)
@pytest.mark.parametrize("username", ["demo", "recruiterdemo", "Recruiter_demo", "a" * 32])
def test_telegram_contact_forms_normalize_public_names(template, username):
    action = build_contact_action("telegram", template.format(username))
    assert action.value == f"https://t.me/{username}"
    assert action.kind == "open_url" and action.status == "action_ready"
    assert ContactAction.model_validate_json(action.model_dump_json()) == action


@pytest.mark.parametrize("template", _TELEGRAM_CONTACT_FORMS)
@pytest.mark.parametrize(
    "username",
    [
        "www",
        "a",
        "b",
        "k",
        "z",
        "dem",
        "1demo",
        "_demo",
        "demo-name",
        "démo",
        "a" * 33,
        "addemoji",
        "addlist",
        "addstickers",
        "addstyle",
        "addtheme",
        "auction",
        "auth",
        "boost",
        "call",
        "confirmphone",
        "contact",
        "giftcode",
        "invoice",
        "joinchat",
        "login",
        "m",
        "nft",
        "proxy",
        "setlanguage",
        "share",
        "socks",
        "web",
        "LOGIN",
        "AUTH",
        "WWW",
    ],
)
def test_telegram_contact_forms_reject_reserved_or_invalid_names(template, username):
    with pytest.raises(InvalidContactActionError) as exc:
        build_contact_action("telegram", template.format(username))
    assert exc.value.code == "bad_request"
    assert str(exc.value) == "Invalid contact action"


@pytest.mark.parametrize(
    "channel,value,expected",
    [
        ("email", "alice+jobs@example.org", "mailto:alice%2Bjobs@example.org"),
        ("telegram", "@recruiter_demo", "https://t.me/recruiter_demo"),
        ("telegram", "https://t.me/recruiter_demo", "https://t.me/recruiter_demo"),
        ("whatsapp", "+12025550123", "https://wa.me/12025550123"),
        ("sms", "+12025550123", "sms:+12025550123"),
        ("wechat", "demo_recruiter", "demo_recruiter"),
    ],
)
def test_pure_contact_actions_have_no_delivery_claim(channel, value, expected):
    action = build_contact_action(channel, value)
    assert action.value == expected and action.status == "action_ready"
    assert action.kind == ("copy_identifier" if channel == "wechat" else "open_url")
    assert ContactAction.model_validate_json(action.model_dump_json()) == action


@pytest.mark.parametrize(
    "channel,value",
    [
        ("email", "a@example.org\r\nBcc: other@example.org"),
        ("email", "a@example.org?bcc=other@example.org"),
        ("email", "mailto:a@example.org"),
        ("email", "a@example.org,b@example.org"),
        ("email", "Name <a@example.org>"),
        ("telegram", "https://t.me.evil.example/recruiter_demo"),
        ("telegram", "https://t.me@evil.example/recruiter_demo"),
        ("telegram", "https://t.me/recruiter_demo?start=token"),
        ("telegram", "https://t.me/recruiter_demo#fragment"),
        ("telegram", "https://t.me/login"),
        ("telegram", "https://t.me/share"),
        ("telegram", "https://t.me/recruiter_demo/123"),
        ("telegram", "https://t.me/%72ecruiter_demo"),
        ("telegram", "https://t.me:443/recruiter_demo"),
        ("telegram", "//t.me/recruiter_demo"),
        ("telegram", "https://recruiterdemo.t.me.evil.example"),
        ("telegram", "https://recruiterdemo.evil.example"),
        ("telegram", "https://extra.recruiterdemo.t.me"),
        ("telegram", "https://recruiterdemo.t.me."),
        ("telegram", "https://recruiterdemo.t.me:443"),
        ("telegram", "https://recruiterdemo.t.me:"),
        ("telegram", "https://user@recruiterdemo.t.me"),
        ("telegram", "https://user:pass@recruiterdemo.t.me"),
        ("telegram", "https://recruiterdemo.t.me@evil.example"),
        ("telegram", "https://%72ecruiterdemo.t.me"),
        ("telegram", "https://recruiterdemo.t.me/123"),
        ("telegram", "https://recruiterdemo.t.me//"),
        ("telegram", "https://recruiterdemo.t.me/%2f"),
        ("telegram", "https://recruiterdemo.t.me/../"),
        ("telegram", "https://recruiterdemo.t.me?start=token"),
        ("telegram", "https://recruiterdemo.t.me/?text=hello"),
        ("telegram", "https://recruiterdemo.t.me?"),
        ("telegram", "https://recruiterdemo.t.me#fragment"),
        ("telegram", "https://recruiterdemo.t.me/#"),
        ("telegram", "https://share.t.me/url?url=https://example.org"),
        ("telegram", "http://recruiterdemo.t.me"),
        ("telegram", "//recruiterdemo.t.me"),
        ("telegram", "recruiterdemo.t.me"),
        ("telegram", "tg://resolve?domain=recruiterdemo"),
        ("telegram", "javascript:alert(1)"),
        ("whatsapp", "+12025550123?text=hello"),
        ("whatsapp", "+012345678"),
        ("sms", "+12025550123,+12025550124"),
        ("sms", "+12025550123;body=hello"),
        ("sms", "+12025550123?body=hello"),
        ("sms", "+１２３４５６７８９"),
        ("sms", "+1234567890123456"),
        ("wechat", "https://example.org/qr"),
        ("wechat", "<img src=x>"),
        ("wechat", "demo\u202euser"),
        ("wechat", "a" * 65),
        ("email", " a@example.org "),
        ("sms", None),
        ("unknown", "synthetic-secret"),
    ],
)
def test_malformed_actions_rejected_without_leaking_input(channel, value):
    with pytest.raises(InvalidContactActionError) as exc:
        build_contact_action(channel, value)
    assert exc.value.code == "bad_request"
    assert str(exc.value) == "Invalid contact action"


@pytest.mark.parametrize(
    "channel,kind,value",
    [
        ("email", "open_url", "javascript:alert(1)"),
        ("email", "open_url", "mailto:a@example.org?bcc=b@example.org"),
        ("telegram", "open_url", "https://t.me/proxy"),
        ("whatsapp", "open_url", "https://evil.example/12025550123"),
        ("wechat", "open_url", "https://example.org"),
        ("sms", "copy_identifier", "+12025550123"),
    ],
)
def test_action_schema_rejects_unsafe_construction(channel, kind, value):
    with pytest.raises(ValidationError) as exc:
        ContactAction(channel=channel, kind=kind, value=value)
    assert value not in str(exc.value)


def test_capability_matrix_is_truthful_and_schema_serializable():
    caps = list_capabilities(Settings(app_env="test"))
    assert len(caps) == 50
    assert len({(c.provider, c.operation) for c in caps}) == len(caps)
    enabled = {(c.provider, c.operation) for c in caps if c.available}
    assert enabled == {
        ("pdf_docx", Operation.FILE_TEXT),
        ("fsp", Operation.PROFILE_IMPORT),
        ("email", Operation.NOTIFICATION_QUEUE),
        *((c.value, Operation.CONTACT_ACTION) for c in Channel),
    }
    for cap in caps:
        assert Capability.model_validate_json(cap.model_dump_json()) == cap
        assert cap.required_access and cap.documentation
        assert cap.available == (cap.reason is None)
        if not cap.available:
            assert cap.fields == ()
            with pytest.raises(CapabilityUnavailableError) as exc:
                require_capability(cap)
            assert exc.value.code == "service_unavailable"


@pytest.mark.parametrize(
    "source", [Source.HH, Source.LINKEDIN, Source.INDEED, Source.BOSS, Source.ZHAOPIN, Source.JOB51]
)
async def test_unapproved_provider_never_reports_import_success(source):
    service = SimpleNamespace(draft=AsyncMock())
    with pytest.raises(CapabilityUnavailableError):
        await import_source_profile(source, Settings(app_env="test"), fsp_import=service)
    service.draft.assert_not_awaited()
    with pytest.raises(CapabilityUnavailableError):
        extract_source_text(source, docx(), Settings(app_env="test"))


def test_original_files_delegate_to_existing_parser():
    settings = Settings(app_env="test")
    assert "Python" in extract_source_text(Source.PDF_DOCX, docx(), settings)
    assert "Synthetic resume" in extract_source_text(
        Source.PDF_DOCX, pdf(["Synthetic resume", "Python backend engineer"]), settings
    )


async def test_fsp_reuses_owning_service_and_production_gate():
    draft = ProfileDraftOut(source="fsp", full_name="Synthetic Candidate")
    service = SimpleNamespace(draft=AsyncMock(return_value=draft))
    assert (
        await import_source_profile(Source.FSP, Settings(app_env="test"), fsp_import=service)
        == draft
    )
    service.draft.assert_awaited_once()
    service.draft.reset_mock()
    with pytest.raises(CapabilityUnavailableError, match="production access"):
        await import_source_profile(Source.FSP, Settings(app_env="prod"), fsp_import=service)
    service.draft.assert_not_awaited()
    with pytest.raises(CapabilityUnavailableError, match="not configured"):
        await import_source_profile(Source.FSP, Settings(app_env="test"))
    service.draft.side_effect = ForbiddenError("Requires own confirmed account")
    with pytest.raises(ForbiddenError):
        await import_source_profile(Source.FSP, Settings(app_env="test"), fsp_import=service)


def test_queue_adapter_uses_existing_outbox_and_validates_configuration():
    outbox = Mock()
    recipient = uuid.uuid4()
    enqueue_email_notification(
        outbox, Settings(app_env="test"), "account_exists", RecipientType.USER, recipient
    )
    outbox.enqueue.assert_called_once_with("account_exists", RecipientType.USER, recipient, None)
    outbox.reset_mock()
    with pytest.raises(CapabilityUnavailableError, match="SMTP configuration"):
        enqueue_email_notification(
            outbox, Settings(app_env="prod"), "account_exists", RecipientType.USER, recipient
        )
    outbox.enqueue.assert_not_called()
    assert not channel_capability(
        Channel.EMAIL, Operation.NOTIFICATION_QUEUE, Settings(smtp_port=0)
    ).available
    assert not source_capability(
        Source.FSP, Operation.PROFILE_IMPORT, Settings(app_env="prod")
    ).available
