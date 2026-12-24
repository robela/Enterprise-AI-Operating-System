"""Follow-up questions: ask once, re-ask invalid values, pick a workflow, then answer."""
from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.ai.agents.base_agent import AgentContext, AgentResult
from backend.ai.agents.completeness_agent import CompletenessAgent
from backend.ai.orchestration import orchestrator as orchestrator_module
from backend.ai.orchestration.orchestrator import OrchestratorAgent
from backend.ai.workflows.fields import FieldDefinition
from backend.domains.documents.application.services.workflow_field_service import WorkflowFieldService
from backend.infrastructure.persistence.models import ExtractedWorkflowModel
from fakes import FailingProvider, FakeProvider

QUESTION = "A 3 year old child has cough, what should I do?"


def _factory(db_session):
    return async_sessionmaker(db_session.bind, class_=AsyncSession, expire_on_commit=False)


async def _workflow(factory, tenant_id: str, workflow_id: str, name: str, fields: list[str], **extra) -> None:
    now = datetime.now(timezone.utc)
    async with factory() as session:
        session.add(ExtractedWorkflowModel(
            workflow_id=workflow_id, tenant_id=tenant_id, document_id="document-guide", name=name,
            description=extra.get("description", ""), workflow_type="assessment", steps=extra.get("steps", []),
            required_fields=fields, source_pages=[15], source_excerpt="", confidence="high",
            origin="extracted", status="approved", created_at=now, updated_at=now,
        ))
        await session.commit()


def _agent(factory, **kwargs) -> CompletenessAgent:
    return CompletenessAgent(session_factory=factory, selection_mode=kwargs.pop("mode", "fields"), **kwargs)


@pytest.mark.asyncio
async def test_questions_are_asked_once_per_case(db_session) -> None:
    factory = _factory(db_session)
    await _workflow(factory, "tenant-once", "wf-once", "Sick child", ["child_age", "immunization_status", "nutrition_status"])
    agent = _agent(factory)

    first = await agent.run(AgentContext(user_query=QUESTION, tenant_id="tenant-once", user_id="u"))
    assert first.metadata["missing_fields"] == ["immunization_status", "nutrition_status"]

    # The reply answers one question; the other is recorded as not known, not asked again.
    reply = "Immunization status: Up to date"
    second = await agent.run(AgentContext(
        user_query=reply, tenant_id="tenant-once", user_id="u",
        conversation_history=[{"role": "user", "content": QUESTION}, {"role": "user", "content": reply}],
        metadata={"previous_completeness": first.metadata["completeness"]},
    ))

    info = second.metadata["completeness"]
    assert info["missing_fields"] == []
    assert info["unknown_fields"] == ["nutrition_status"]
    assert info["complete"] is True


@pytest.mark.asyncio
async def test_a_value_that_is_not_accepted_is_asked_again(db_session) -> None:
    factory = _factory(db_session)
    await _workflow(factory, "tenant-invalid", "wf-invalid", "Sick child", ["child_age", "immunization_status"])
    agent = _agent(factory)
    question = "Child has cough"
    first = await agent.run(AgentContext(user_query=question, tenant_id="tenant-invalid", user_id="u"))

    reply = "Child's age: 250 years\nImmunization status: Not known"
    second = await agent.run(AgentContext(
        user_query=reply, tenant_id="tenant-invalid", user_id="u",
        conversation_history=[{"role": "user", "content": question}, {"role": "user", "content": reply}],
        metadata={"previous_completeness": first.metadata["completeness"]},
    ))

    info = second.metadata["completeness"]
    assert info["missing_fields"] == ["child_age"]
    assert info["invalid_fields"] == ["child_age"]
    assert info["unknown_fields"] == ["immunization_status"]
    assert "not accepted" in second.answer
    # The form gets the field records it needs to ask again.
    assert [field["key"] for field in info["fields"]] == ["child_age", "immunization_status"]


@pytest.mark.asyncio
async def test_tenant_wording_is_used(db_session) -> None:
    factory = _factory(db_session)
    await _workflow(factory, "tenant-words", "wf-words", "Sick child", ["immunization_status"])
    async with factory() as session:
        await WorkflowFieldService(session).update(
            "tenant-words", "immunization_status",
            FieldDefinition(label="Vaccines", question="Are the vaccines up to date for age?", answer_type="text"),
            "admin-1",
        )
        await session.commit()

    result = await _agent(factory).run(AgentContext(user_query="Child has cough", tenant_id="tenant-words", user_id="u"))

    assert "Are the vaccines up to date for age?" in result.answer


@pytest.mark.asyncio
async def test_the_picker_chooses_from_the_shortlist(db_session) -> None:
    factory = _factory(db_session)
    await _workflow(factory, "tenant-pick", "wf-cough", "Cough or difficult breathing", ["child_age"],
                    description="Child with cough")
    await _workflow(factory, "tenant-pick", "wf-ear", "Ear problem", ["child_age"], description="Ear pain")
    model = FakeProvider(replies=['{"workflow": 2, "reason": "ear pain"}'])

    result = await _agent(factory, mode="llm", provider_factory=lambda: model, embedder_factory=lambda: None).run(
        AgentContext(user_query="Child has ear pain", tenant_id="tenant-pick", user_id="u")
    )

    shortlist = [item["workflow_id"] for item in result.metadata["selection"]["shortlist"]]
    assert result.metadata["workflow_id"] == shortlist[1]
    assert result.metadata["selection"]["reason"] == "ear pain"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider",
    [
        FakeProvider(replies=['{"workflow": null, "reason": "general question"}']),
        FakeProvider(replies=['{"workflow": 9, "reason": "not listed"}']),
        FakeProvider(replies=["not json"]),
        FailingProvider(),
    ],
)
async def test_no_pick_means_no_workflow(db_session, provider) -> None:
    factory = _factory(db_session)
    tenant = f"tenant-nopick-{id(provider)}"
    await _workflow(factory, tenant, f"wf-{id(provider)}", "Cough", ["child_age"])

    result = await _agent(factory, mode="llm", provider_factory=lambda: provider, embedder_factory=lambda: None).run(
        AgentContext(user_query="What is ORS?", tenant_id=tenant, user_id="u")
    )

    assert result.metadata["completeness"] is None


class _FakeKnowledge:
    def __init__(self):
        self.contexts = []

    async def run(self, context):
        self.contexts.append(context)
        return AgentResult(answer="Give ORS.", sources=["document-guide"], agent_name="knowledge", metadata={})


@pytest.fixture
def orchestrator(db_session, monkeypatch):
    factory = _factory(db_session)
    monkeypatch.setattr(orchestrator_module.settings, "workflow_selection_mode", "fields")
    agent = OrchestratorAgent()
    agent._completeness = _agent(factory)
    agent._knowledge = _FakeKnowledge()
    agent.factory = factory
    return agent


@pytest.mark.asyncio
async def test_a_complete_case_is_answered_with_a_note(orchestrator) -> None:
    await _workflow(orchestrator.factory, "tenant-answer", "wf-answer", "Sick child", ["child_age", "immunization_status"])
    question = "Check missing information: the child is 3 years old with cough"
    first = await orchestrator.run(AgentContext(user_query=question, tenant_id="tenant-answer", user_id="u"))
    assert first.agent_name == "completeness" and first.metadata["missing_fields"] == ["immunization_status"]

    reply = "Immunization status: Up to date"
    second = await orchestrator.run(AgentContext(
        user_query=reply, tenant_id="tenant-answer", user_id="u",
        conversation_history=[{"role": "user", "content": question}, {"role": "user", "content": reply}],
        metadata={"previous_completeness": first.metadata["completeness"]},
    ))

    # The question is answered from the documents with every detail of the case.
    asked = orchestrator._knowledge.contexts[-1].user_query
    assert question in asked and reply in asked
    assert second.answer.startswith("Give ORS.")
    assert "## Required information" in second.answer
    assert "approved workflow **Sick child**" in second.answer
    assert second.metadata["completeness"]["complete"] is True
    assert second.requires_human_review is True


@pytest.mark.asyncio
async def test_without_a_workflow_the_question_is_answered_normally(orchestrator) -> None:
    result = await orchestrator.run(
        AgentContext(user_query="Check missing information for my report", tenant_id="tenant-none", user_id="u")
    )

    assert result.answer == "Give ORS."
    assert "completeness" not in result.metadata
