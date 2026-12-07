from app.main import create_app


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
