"""Workflow fields API: per-tenant, admin-managed, keys never change."""
import pytest

from backend.core.security.jwt import create_access_token


def _headers(tenant_id: str, roles: list[str]) -> dict[str, str]:
    token = create_access_token(
        f"user-{tenant_id}",
        extra_claims={"tenant_id": tenant_id, "roles": roles, "scopes": ["admin"]},
    )
    return {"Authorization": f"Bearer {token}"}


CUSTOM = {
    "key": "visit_type",
    "label": "Visit type",
    "question": "Is this a first or a follow-up visit?",
    "answer_type": "choice",
    "choices": ["First visit", "Follow-up visit"],
}


@pytest.mark.asyncio
async def test_built_in_fields_are_listed(client) -> None:
    response = await client.get("/api/v1/workflow-fields", headers=_headers("tenant-wf-1", ["user"]))

    assert response.status_code == 200
    items = {item["key"]: item for item in response.json()["items"]}
    assert items["child_age"]["source"] == "built_in"
    assert items["child_age"]["answer_type"] == "number"


@pytest.mark.asyncio
async def test_admin_adds_a_field_for_their_tenant_only(client) -> None:
    created = await client.post("/api/v1/workflow-fields", headers=_headers("tenant-wf-2", ["admin"]), json=CUSTOM)
    assert created.status_code == 201

    own = await client.get("/api/v1/workflow-fields", headers=_headers("tenant-wf-2", ["user"]))
    other = await client.get("/api/v1/workflow-fields", headers=_headers("tenant-wf-3", ["user"]))

    assert "visit_type" in {item["key"] for item in own.json()["items"]}
    assert "visit_type" not in {item["key"] for item in other.json()["items"]}


@pytest.mark.asyncio
async def test_only_admins_change_fields(client) -> None:
    response = await client.post("/api/v1/workflow-fields", headers=_headers("tenant-wf-4", ["user"]), json=CUSTOM)

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_keys_must_be_new(client) -> None:
    taken = {**CUSTOM, "key": "child_age"}

    response = await client.post("/api/v1/workflow-fields", headers=_headers("tenant-wf-5", ["admin"]), json=taken)

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_invalid_records_are_refused(client) -> None:
    bad = {**CUSTOM, "choices": ["Only one"]}

    response = await client.post("/api/v1/workflow-fields", headers=_headers("tenant-wf-6", ["admin"]), json=bad)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_rewording_a_built_in_field_then_resetting_it(client) -> None:
    headers = _headers("tenant-wf-7", ["admin"])
    definition = {key: value for key, value in CUSTOM.items() if key != "key"}
    definition.update(label="Immunization status", question="Are vaccines up to date for age?",
                      answer_type="text", choices=[])

    updated = await client.put("/api/v1/workflow-fields/immunization_status", headers=headers, json=definition)
    listed = await client.get("/api/v1/workflow-fields", headers=headers)
    item = next(i for i in listed.json()["items"] if i["key"] == "immunization_status")

    assert updated.status_code == 200
    assert item["question"] == "Are vaccines up to date for age?"
    assert item["source"] == "edited"

    reset = await client.delete("/api/v1/workflow-fields/immunization_status", headers=headers)
    listed = await client.get("/api/v1/workflow-fields", headers=headers)
    item = next(i for i in listed.json()["items"] if i["key"] == "immunization_status")

    assert reset.status_code == 204
    assert item["source"] == "built_in"
