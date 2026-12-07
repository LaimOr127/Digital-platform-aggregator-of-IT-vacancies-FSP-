import os
from datetime import UTC, datetime, timedelta

import pytest

from app.models.commercial import BillingEventKind
from app.models.enums import UserRole
from app.services.access import Principal
from app.worker.jobs import AutoResponseJob
from tests.flows import verified_candidate
from tests.helpers import bearer
from tests.test_auto_responses_postgres import _vacancy
from tests.test_client_api_postgres import _bill, _plus

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="requires PostgreSQL")
PATH = "/api/v1/candidate/auto-responses"


async def test_auto_response_checks_plan_at_preview_and_send(client, app, db, monkeypatch):
    monkeypatch.setenv("ITMATCH_B_TEST_BILLING", "1")
    monkeypatch.setattr(app.state.settings, "auto_response_daily_limit", 3)
    token = (await verified_candidate(client))["token"]
    auth = bearer(token)
    actor = Principal(app.state.tokens.decode_access(token).user_id, UserRole.CANDIDATE)
    await _vacancy(db)
    status = (await client.get(PATH + "/status", headers=auth)).json()
    assert status["daily_limit"] == 3 and not status["plus_active"]
    request = {
        "profile_version": status["profile_version"],
        "rules": {"budget_limit": 1, "budget_window_seconds": 86400},
    }
    assert (await client.post(PATH + "/preview", headers=auth, json=request)).status_code == 403
    checkout = await _plus(db, actor)
    worker = AutoResponseJob(db, app.state.cipher)

    async def enqueue():
        response = await client.post(PATH + "/preview", headers=auth, json=request)
        assert response.status_code == 200, response.text
        preview = response.json()
        assert any(item["title"] and item["reason"] is None for item in preview["items"])
        enabled = await client.post(
            PATH + "/enable", headers=auth, json={"preview_id": preview["preview_id"]}
        )
        assert enabled.status_code == 200 and enabled.json()["enqueued"] == 1, enabled.text

    async def reasons():
        response = await client.get(PATH + "/journal", headers=auth)
        assert response.status_code == 200, response.text
        return {item["reason"] for item in response.json()["items"]}

    await enqueue()
    await _bill(db, checkout, 2, BillingEventKind.DOWNGRADED, None)
    await worker.run()
    assert "plan_inactive" in await reasons()
    assert "sent" not in await reasons()

    await _bill(db, checkout, 3, BillingEventKind.ACTIVATED, datetime.now(UTC) + timedelta(days=1))
    await _vacancy(db)
    await enqueue()
    await worker.run()
    assert "sent" in await reasons()
