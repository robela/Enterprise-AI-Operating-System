"""Chat endpoint: completeness results carry the data the follow-up form needs."""
import pytest

from backend.ai.agents.base_agent import AgentResult
from backend.ai.multilingual import QueryAnalysis
from backend.ai.workflows.fields import DEFAULT_SPECS
from backend.api.rest import ai_router
from backend.core.security.jwt import create_access_token
from fakes import FakeProvider


def _headers() -> dict[str, str]:
    token = create_access_token(
        "user-chat-cmp",
        extra_claims={"tenant_id": "tenant-chat-cmp", "roles": ["user"], "scopes": ["users:read"]},
    )
    return {"Authorization": f"Bearer {token}"}


COMPLETENESS = {
    "workflow_id": "workflow-19",
    "workflow_name": "Assess sick child",
    "missing_fields": ["child_age", "immunization_status"],
    "unknown_fields": [],
    "invalid_fields": [],
    "fields": [DEFAULT_SPECS["child_age"].model_dump(), DEFAULT_SPECS["immunization_status"].model_dump()],
    "source_pages": [19],
    "complete": False,
}


@pytest.fixture
def fake_pipeline(monkeypatch):
    contexts = []

    async def fake_analyze_query(question, provider, requested_language=None):
        return QueryAnalysis(language="en", english_query=None, source="heuristic")

    class FakeOrchestrator:
        async def run(self, context):
            contexts.append(context)
            return AgentResult(
                answer="## Missing information",
                sources=["document-imci"],
                agent_name="completeness",
                requires_human_review=True,
                metadata={
                    "workflow_id": "workflow-19",
                    "missing_fields": ["child_age", "immunization_status"],
                    "source_pages": [19],
                    "completeness": COMPLETENESS,
                    "case_texts": ["child has cough"],
                },
            )

    monkeypatch.setattr(ai_router, "get_provider", lambda: FakeProvider())
    monkeypatch.setattr(ai_router, "analyze_query", fake_analyze_query)
    monkeypatch.setattr(ai_router, "OrchestratorAgent", FakeOrchestrator)
    return contexts


@pytest.mark.asyncio
async def test_chat_returns_missing_fields_for_the_form(client, fake_pipeline) -> None:
    response = await client.post(
        "/api/v1/ai/chat", headers=_headers(), json={"message": "child has cough"}
    )

    assert response.status_code == 200
    assert response.json()["completeness"] == COMPLETENESS
    # The form is built from the field records, not from labels hardcoded in the UI.
    assert response.json()["completeness"]["fields"][0]["label"] == "Child's age"

    # Reopening the conversation must bring the form back.
    conversation_id = response.json()["conversation_id"]
    history = await client.get(f"/api/v1/ai/chat/conversations/{conversation_id}", headers=_headers())

    assert history.status_code == 200
    assistant = [m for m in history.json()["messages"] if m["role"] == "assistant"]
    assert assistant[-1]["citations"]["completeness"] == COMPLETENESS
    assert assistant[-1]["citations"]["sources"] == ["document-imci"]


@pytest.mark.asyncio
async def test_reply_receives_the_pending_form(client, fake_pipeline) -> None:
    first = await client.post("/api/v1/ai/chat", headers=_headers(), json={"message": "child has cough"})
    assert fake_pipeline[0].metadata["previous_completeness"] is None

    await client.post(
        "/api/v1/ai/chat",
        headers=_headers(),
        json={"message": "Child's age: 2 years", "conversation_id": first.json()["conversation_id"]},
    )

    # The agents see what the last answer asked, so a reply continues that workflow.
    assert fake_pipeline[1].metadata["previous_completeness"] == COMPLETENESS
