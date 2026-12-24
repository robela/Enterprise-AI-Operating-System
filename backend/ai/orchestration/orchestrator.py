"""Agent orchestrator — routes tasks to specialised agents."""
from __future__ import annotations

import re

import structlog

from backend.ai.agents.base_agent import AgentContext, AgentResult
from backend.ai.agents.completeness_agent import (
    CompletenessAgent,
    completeness_note,
    has_danger_sign,
    is_follow_up_form_answer,
)
from backend.ai.agents.knowledge_agent import KnowledgeAgent
from backend.ai.agents.translation_agent import TranslationAgent
from backend.ai.agents.validation_agent import ValidationAgent
from backend.ai.language import base_language
from backend.ai.multilingual import localize_answer
from backend.ai.providers import get_provider
from backend.ai.workflows.fields import DEFAULT_SPECS, FieldSpec
from backend.core.config.settings import settings

logger = structlog.get_logger(__name__)


class OrchestratorAgent:
    """
    Top-level agent that:
    1. Classifies the user intent.
    2. Routes to the appropriate specialist agent(s).
    3. Assembles the final response.

    Reads context.metadata["language"] (answer language),
    context.metadata["english_query"] (English translation) and
    context.metadata["previous_completeness"] (the follow-up form the last answer
    asked, if any) when the caller provides them.
    """

    def __init__(self):
        self._knowledge = KnowledgeAgent()
        self._validation = ValidationAgent()
        self._translation = TranslationAgent()
        self._completeness = CompletenessAgent()

    async def run(self, context: AgentContext) -> AgentResult:
        language = context.metadata.get("language")
        # Log sizes and codes only; the query itself may contain health information.
        logger.info("orchestrator_run", query_chars=len(context.user_query), language=language)

        intent = await self._classify_intent(context)
        logger.info("intent_classified", intent=intent)

        if intent == "completeness":
            return await self._run_workflow_check(context, language)
        if intent == "validation":
            return await self._validation.run(context)
        if intent == "translation":
            return await self._translation.run(context)
        if await self._picker_applies(context):
            # With approved workflows, the picker decides whether any applies; if none
            # does, the question is answered normally.
            return await self._run_workflow_check(context, language)
        return await self._knowledge.run(context)

    async def _run_workflow_check(self, context: AgentContext, language: str | None) -> AgentResult:
        result = await self._completeness.run(context)
        info = result.metadata.get("completeness")
        if info is None:
            # No workflow applies: answer normally, keeping how the choice was made.
            answer = await self._knowledge.run(context)
            answer.metadata = {**answer.metadata, "workflow_selection": result.metadata.get("selection")}
            return answer
        if info["missing_fields"]:
            return await self._localize(result, language)
        return await self._answer_complete_case(context, result, language)

    async def _answer_complete_case(
        self, context: AgentContext, check: AgentResult, language: str | None
    ) -> AgentResult:
        """Answer the case's question from the documents, with every detail given,
        then note which required details were recorded."""
        info = check.metadata["completeness"]
        case: list[str] = check.metadata.get("case_texts") or [context.user_query]
        case_context = AgentContext(
            user_query="\n".join(case),
            tenant_id=context.tenant_id,
            user_id=context.user_id,
            conversation_history=context.conversation_history,
            metadata={
                **context.metadata,
                # The translation covers only the current message, so it fits the case
                # only when the case is that one message.
                "english_query": context.metadata.get("english_query") if len(case) == 1 else None,
            },
        )
        answer = await self._knowledge.run(case_context)
        note = completeness_note(info)
        if language and base_language(language) != "en":
            note = await localize_answer(note, language, get_provider()) or note
        answer.answer += note
        answer.requires_human_review = True
        answer.metadata = {
            **answer.metadata,
            "workflow_id": info["workflow_id"],
            "missing_fields": [],
            "unknown_fields": info["unknown_fields"],
            "source_pages": info["source_pages"],
            "completeness": info,
            "workflow_selection": check.metadata.get("selection"),
        }
        answer.sources = list(dict.fromkeys([*answer.sources, *check.sources]))
        return answer

    async def _picker_applies(self, context: AgentContext) -> bool:
        if settings.workflow_selection_mode != "llm":
            return False
        try:
            return await self._completeness.has_approved_workflows(context.tenant_id)
        except Exception as exc:  # noqa: BLE001 - never block an ordinary answer
            logger.warning("workflow_check_unavailable", error=type(exc).__name__)
            return False

    async def _classify_intent(self, context: AgentContext) -> str:
        """Simple keyword-based intent classifier — replace with LLM call in production.

        Also checks the English translation, so non-English questions route the same way.
        """
        queries = [context.user_query.lower()]
        english_query = context.metadata.get("english_query")
        if english_query:
            queries.append(english_query.lower())

        if _answers_pending_form(context):
            return "completeness"
        if any(_is_translation(q) for q in queries):
            return "translation"
        if any(_is_completeness(q) for q in queries):
            return "completeness"
        if any(any(w in q for w in ["validate", "check", "verify", "is valid"]) for q in queries):
            return "validation"
        return "knowledge"

    async def _localize(self, result: AgentResult, language: str | None) -> AgentResult:
        """Translate a fixed English answer. Keeps the English original so a reviewer can
        compare, since these answers support clinical follow-up."""
        if not language or base_language(language) == "en":
            return result
        translated = await localize_answer(result.answer, language, get_provider())
        if not translated:
            return result
        result.answer = f"{translated}\n\n---\n\n*English original:*\n\n{result.answer}"
        result.metadata = {**result.metadata, "machine_translated": True, "language": language}
        return result


def _answers_pending_form(context: AgentContext) -> bool:
    """The last answer asked for details and this message gives them as "Label: value"."""
    previous = context.metadata.get("previous_completeness")
    if not isinstance(previous, dict) or not previous.get("missing_fields"):
        return False
    specs: dict[str, FieldSpec] = dict(DEFAULT_SPECS)
    for field in previous.get("fields") or []:
        try:
            specs[field["key"]] = FieldSpec.model_validate(field)
        except Exception:  # noqa: BLE001 - an old or edited record; use the rest
            continue
    return is_follow_up_form_answer(context.user_query, specs)


def _is_translation(q: str) -> bool:
    return any(w in q for w in ["translate", "translation", "in french", "in spanish"])


def _is_completeness(q: str) -> bool:
    if any(phrase in q for phrase in ["missing information", "missing questions", "missed questions", "check missing", "check missed"]):
        return True
    if "child" in q and re.search(
        r"\b(?:cough|fever|diarrh(?:ea|oea)|vomiting|difficulty breathing|breathing problem)\b", q
    ):
        return True
    if "child" in q and has_danger_sign(q):
        return True
    return is_follow_up_form_answer(q)
