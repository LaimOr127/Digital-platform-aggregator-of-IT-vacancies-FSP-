from uuid import UUID, uuid4

from httpx import AsyncClient, Response
from sqlalchemy import delete

from app.main import create_app
from app.models import CompanyMember
from tests.helpers import bearer, create_vacancy, register_candidate, register_employer

_ONBOARDING = "/api/v1/account/onboarding"
_ACTIONS = f"{_ONBOARDING}/actions"


def test_account_experience_openapi():
    spec = create_app().openapi()
    paths = spec["paths"]
    schemas = spec["components"]["schemas"]
    prefix = "#/components/schemas/"
    for resource, response in (("preferences", "PreferencesOut"), ("onboarding", "OnboardingOut")):
        operations = paths[f"/api/v1/account/{resource}"]
        assert set(operations) == {"get", "patch"}
        for operation in operations.values():
            assert operation["security"] == [{"HTTPBearer": []}]
            body = operation["responses"]["200"]["content"]["application/json"]
            assert body["schema"]["$ref"] == prefix + response

    patch = paths["/api/v1/account/preferences"]["patch"]["requestBody"]
    variants = patch["content"]["application/json"]["schema"]["anyOf"]
    assert {v["$ref"] for v in variants} == {
        prefix + "PreferencesPatch",
        prefix + "PreferencesInitializePatch",
    }
    manual = schemas["PreferencesPatch"]
    assert manual.get("required", []) == []
    assert set(manual["properties"]) == {"locale", "country", "currency", "timezone"}
    for field in ("locale", "country"):
        assert {"type": "null"} in manual["properties"][field]["anyOf"]
    for field in ("currency", "timezone"):
        assert manual["properties"][field]["type"] == "string"
    assert set(schemas["PreferencesOut"]["required"]) == set(manual["properties"])
    assert schemas["PreferencesInitializePatch"]["required"] == ["initialize"]
    initial = schemas["PreferencesInitialize"]
    assert set(initial["properties"]) == {"locale", "timezone"}
    assert initial.get("required", []) == []
    assert all(field["type"] == "string" for field in initial["properties"].values())
    for name in (
        "PreferencesPatch",
        "PreferencesInitializePatch",
        "PreferencesInitialize",
        "OnboardingPatch",
    ):
        assert schemas[name]["additionalProperties"] is False
    action = schemas["OnboardingPatch"]
    assert set(action["properties"]) == {"action"}
    assert action["required"] == ["action"]
    assert set(action["properties"]["action"]["enum"]) == {"skip", "resume"}
    onboarding = schemas["OnboardingOut"]
    assert set(onboarding["required"]) == {"role", "status", "steps"}
    assert set(onboarding["properties"]["role"]["enum"]) == {"candidate", "employer"}
    assert set(onboarding["properties"]["status"]["enum"]) == {"active", "skipped", "completed"}
    assert onboarding["properties"]["steps"]["items"]["$ref"] == prefix + "OnboardingStep"


def test_onboarding_actions_openapi(make_client):
    response = make_client().get("/api/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    schemas = spec["components"]["schemas"]
    operations = spec["paths"][_ACTIONS]
    assert set(operations) == {"post"}
    operation = operations["post"]
    assert operation["security"] == [{"HTTPBearer": []}]
    body = operation["requestBody"]
    assert body["required"] is True
    schema = body["content"]["application/json"]["schema"]
    prefix = "#/components/schemas/"
    variants = {
        "vacancy_link_copied": "VacancyLinkCopiedIn",
        "application_answer_opened": "ApplicationAnswerOpenedIn",
    }
    mapping = {action: prefix + name for action, name in variants.items()}
    assert {entry["$ref"] for entry in schema["oneOf"]} == set(mapping.values())
    assert schema["discriminator"] == {"propertyName": "action", "mapping": mapping}
    for action, name in variants.items():
        variant = schemas[name]
        assert set(variant["properties"]) == set(variant["required"]) == {"action", "source_id"}
        assert variant["additionalProperties"] is False
        assert variant["properties"]["action"]["const"] == action
        source = variant["properties"]["source_id"]
        assert (source["type"], source["format"]) == ("string", "uuid")
    for status, model in (
        ("200", "OnboardingOut"),
        ("401", "ErrorOut"),
        ("403", "ErrorOut"),
        ("404", "ErrorOut"),
        ("422", "ErrorOut"),
    ):
        result = operation["responses"][status]["content"]["application/json"]["schema"]
        assert result["$ref"] == prefix + model
    step_ids = schemas["OnboardingStep"]["properties"]["id"]["enum"]
    assert {*variants, "application_answered"} <= set(step_ids)


def _error(response: Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert error["message"]


def _steps(response: Response) -> dict[str, bool]:
    assert response.status_code == 200, response.text
    return {step["id"]: step["completed"] for step in response.json()["steps"]}


async def _record_twice(client: AsyncClient, headers: dict, event: dict, role: str) -> None:
    first = await client.post(_ACTIONS, headers=headers, json=event)
    assert _steps(first)[event["action"]]
    assert first.json()["role"] == role
    repeat = await client.post(_ACTIONS, headers=headers, json=event)
    assert repeat.status_code == 200 and repeat.json() == first.json()
    progress = await client.get(_ONBOARDING, headers=headers)
    assert progress.status_code == 200 and progress.json() == first.json()


async def test_onboarding_action_validation(client: AsyncClient):
    event = {"action": "vacancy_link_copied", "source_id": str(uuid4())}
    _error(await client.post(_ACTIONS, json=event), 401, "unauthorized")
    _error(await client.post(_ACTIONS, headers=bearer("invalid"), json=event), 401, "unauthorized")
    headers = bearer(await register_candidate(client))
    for invalid in (
        {},
        {"action": "application_answer_opened"},
        {"source_id": event["source_id"]},
        {**event, "source_id": "invalid"},
        {**event, "action": "application_answered"},
        {**event, "company_id": str(uuid4())},
        {**event, "action": "application_answer_opened", "vacancy_id": str(uuid4())},
    ):
        result = await client.post(_ACTIONS, headers=headers, json=invalid)
        _error(result, 422, "validation_error")
        assert result.json()["error"]["details"]


async def test_onboarding_actions_through_role_logins(client: AsyncClient, db):
    token = await register_employer(client)
    employer = bearer(token)
    candidate = bearer(await register_candidate(client))
    vacancy = (await create_vacancy(client, token))["id"]
    copied = {"action": "vacancy_link_copied", "source_id": vacancy}
    _error(await client.post(_ACTIONS, headers=employer, json=copied), 404, "not_found")
    result = await client.post(f"/api/v1/employer/vacancies/{vacancy}/publish", headers=employer)
    assert result.status_code == 200, result.text
    rival = bearer(await register_employer(client))
    _error(await client.post(_ACTIONS, headers=rival, json=copied), 404, "not_found")
    _error(await client.post(_ACTIONS, headers=candidate, json=copied), 403, "forbidden")
    assert not _steps(await client.get(_ONBOARDING, headers=employer))["vacancy_link_copied"]
    await _record_twice(client, employer, copied, "employer")

    profile = await client.patch(
        "/api/v1/candidate/profile", headers=candidate, json={"contacts": {"telegram": "@test"}}
    )
    assert profile.status_code == 200, profile.text
    application = await client.post(
        f"/api/v1/candidate/vacancies/{vacancy}/respond", headers=candidate, json={}
    )
    assert application.status_code == 201, application.text
    source_id = application.json()["id"]
    opened = {"action": "application_answer_opened", "source_id": source_id}
    _error(await client.post(_ACTIONS, headers=candidate, json=opened), 404, "not_found")
    answered = await client.post(
        f"/api/v1/employer/applications/{source_id}/decline",
        headers=employer,
        json={"reason": "Тестовый ответ"},
    )
    assert answered.status_code == 200, answered.text
    steps = _steps(await client.get(_ONBOARDING, headers=candidate))
    assert steps["application_answered"] and not steps["application_answer_opened"]
    other = bearer(await register_candidate(client))
    _error(await client.post(_ACTIONS, headers=other, json=opened), 404, "not_found")
    _error(await client.post(_ACTIONS, headers=employer, json=opened), 403, "forbidden")
    missing = {**opened, "source_id": str(uuid4())}
    _error(await client.post(_ACTIONS, headers=candidate, json=missing), 404, "not_found")
    await _record_twice(client, candidate, opened, "candidate")

    for role, headers, section, step in (
        ("candidate", candidate, "vacancies", "vacancies_opened"),
        ("employer", employer, "applications", "applications_opened"),
    ):
        assert not _steps(await client.get(_ONBOARDING, headers=headers))[step]
        marked = await client.post(
            f"/api/v1/{role}/updates/seen", headers=headers, json={"section": section}
        )
        assert marked.status_code == 204, marked.text
        for action, status in (("skip", "skipped"), ("resume", "active")):
            patched = await client.patch(_ONBOARDING, headers=headers, json={"action": action})
            assert _steps(patched)[step] and patched.json()["status"] == status

    me = await client.get("/api/v1/auth/me", headers=employer)
    assert me.status_code == 200
    async with db.sessionmaker.begin() as session:
        await session.execute(
            delete(CompanyMember).where(CompanyMember.user_id == UUID(me.json()["id"]))
        )
    _error(await client.post(_ACTIONS, headers=employer, json=copied), 403, "forbidden")
