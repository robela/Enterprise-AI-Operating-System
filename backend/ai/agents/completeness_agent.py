"""Chat agent for source-backed missing-information checks.

For a case (the latest question plus the follow-up form replies after it) the agent
chooses the approved workflow that applies, reads which of its required fields the
user has given, and asks for the rest. Rules:

- Field wording, answer types, units and ranges come from the tenant's workflow
  field records (backend/ai/workflows/fields.py), so admins can change them.
- A labeled answer that the field's record does not accept (wrong unit, out of
  range) is asked again. "Not known" is accepted and recorded as not known.
- Questions are asked once per case: on the reply, whatever is still not given is
  recorded as not known and the case is complete, so a user is never stuck.
- A complete case is answered normally by the orchestrator, with a note of the
  required information (see ``completeness_note``).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.agents.base_agent import AgentContext, AgentResult, BaseAgent
from backend.ai.base import BaseAIProvider
from backend.ai.workflows.answers import FREE_TEXT_PATTERNS, Detected, detect, detect_case, is_labeled_reply
from backend.ai.workflows.fields import DEFAULT_SPECS, FieldSpec
from backend.ai.workflows.picker import pick_workflow
from backend.core.config.settings import settings
from backend.core.database.session import AsyncSessionLocal
from backend.domains.documents.application.services.workflow_field_service import load_specs
from backend.infrastructure.persistence.models import ExtractedWorkflowModel

logger = structlog.get_logger(__name__)

# Built-in rule: when a general danger sign is reported, ask these regardless of the
# tenant's approved workflows.
_DANGER_SIGN_PATTERN = re.compile(
    r"\b(?:lethargic|lethargy|unconscious|convulsions?|convulsing|seizures?|fits"
    r"|(?:unable to|not able to|cannot|can't) (?:drink|breastfeed|breast feed)"
    r"|vomit(?:s|ing)? everything)\b",
    re.IGNORECASE,
)
DANGER_SIGN_CHECKLIST_ID = "builtin:danger-signs"
_DANGER_SIGN_NAME = "built-in danger-sign checklist"
_DANGER_SIGN_FIELDS = ["child_age", "other_danger_signs", "symptom_assessment", "child_weight"]

_NEGATION_BEFORE = re.compile(r"\b(?:no|not|without|denies|never)\s+(?:\w+\s+)?$", re.IGNORECASE)

# The labels the follow-up form has used, kept so replies to forms saved before field
# records existed still route to this agent.
FOLLOW_UP_FORM_PREFIXES = (
    "child's age:",
    "child's age (years):",
    "general danger signs:",
    "main symptoms:",
    "nutrition or feeding status:",
    "immunization status:",
    "other problems:",
    "other danger signs:",
    "cough, diarrhoea, malnutrition, ear problems:",
    "child's weight (kg):",
)


def has_danger_sign(text: str) -> bool:
    """True when a general danger sign is reported and not negated ("no convulsions")."""
    return any(
        not _NEGATION_BEFORE.search(text[max(0, match.start() - 20) : match.start()])
        for match in _DANGER_SIGN_PATTERN.finditer(text)
    )


def is_follow_up_form_answer(text: str, specs: Mapping[str, FieldSpec] | None = None) -> bool:
    """A reply made of labeled field answers ("Immunization status: Up to date")."""
    return text.strip().lower().startswith(FOLLOW_UP_FORM_PREFIXES) or is_labeled_reply(
        text, DEFAULT_SPECS if specs is None else specs
    )


def current_case(user_query: str, history: list[str], specs: Mapping[str, FieldSpec] | None = None) -> list[str]:
    """The user messages of the latest case, oldest first.

    A case is the last message that is not a follow-up form reply, plus the form replies
    after it. A new question later in the same chat starts a new case, so facts from an
    earlier case never count as answers.
    """
    messages = [text for text in history if text.strip()]
    # The chat endpoint's history already includes the current message.
    if messages and messages[-1].strip() == user_query.strip():
        messages.pop()
    messages.append(user_query)
    start = len(messages) - 1
    while start > 0 and is_follow_up_form_answer(messages[start], specs):
        start -= 1
    return messages[start:]


def _spec(specs: Mapping[str, FieldSpec], key: str) -> FieldSpec | None:
    return specs.get(key) or DEFAULT_SPECS.get(key)


def _question(specs: Mapping[str, FieldSpec], key: str) -> str:
    spec = _spec(specs, key)
    return spec.question if spec else f"Please provide: {key.replace('_', ' ')}."


def _label(specs: Mapping[str, FieldSpec], key: str) -> str:
    spec = _spec(specs, key)
    return spec.label if spec else key.replace("_", " ")


def evaluate(
    *,
    workflow_id: str,
    workflow_name: str,
    required: Sequence[str],
    source_pages: Sequence[int],
    specs: Mapping[str, FieldSpec],
    found: Detected,
    current: Detected,
    asked_before: bool,
) -> dict[str, Any]:
    """Which required fields are missing, not known or not accepted.

    ``asked_before``: this case already asked for this workflow's fields. Then only a
    value typed now that could not be accepted is asked again; everything else still
    not given counts as not known.
    """
    given = found.answered | found.unknown
    missing = [key for key in required if key not in given]
    unknown = [key for key in required if key in found.unknown]
    if asked_before:
        unknown += [key for key in missing if key not in current.invalid]
        missing = [key for key in missing if key in current.invalid]
    invalid = [key for key in missing if key in found.invalid]
    fields = [spec.model_dump() for key in [*missing, *unknown] if (spec := _spec(specs, key))]
    return {
        "workflow_id": workflow_id,
        "workflow_name": workflow_name,
        "missing_fields": missing,
        "unknown_fields": unknown,
        "invalid_fields": invalid,
        "fields": fields,
        "source_pages": list(source_pages),
        "complete": not missing,
    }


def completeness_note(info: Mapping[str, Any]) -> str:
    """Fixed text appended to an answer once a workflow's details are recorded.

    It reports which details were given; it is not clinical validation.
    """
    labels = {field["key"]: field.get("label") or field["key"] for field in info.get("fields", [])}
    unknown = [labels.get(key, key.replace("_", " ")) for key in info.get("unknown_fields", [])]
    text = (
        f"Required information is recorded (this is not clinical validation). Not known: {', '.join(unknown)}."
        if unknown
        else "All required information is recorded (this is not clinical validation)."
    )
    pages = ", ".join(str(page) for page in info.get("source_pages", [])) or "not recorded"
    name = info.get("workflow_name") or info.get("workflow_id")
    source = (
        "built-in danger-sign checklist (not from an approved document)"
        if info.get("workflow_id") == DANGER_SIGN_CHECKLIST_ID
        else f"approved workflow **{name}**, document pages {pages}"
    )
    return f"\n\n## Required information\n\n{text}\n\nSource: {source}."


class CompletenessAgent(BaseAgent):
    agent_name = "completeness"

    def __init__(
        self,
        session_factory: Callable[[], AsyncSession] = AsyncSessionLocal,
        provider_factory: Callable[[], BaseAIProvider] | None = None,
        embedder_factory: Callable[[], BaseAIProvider] | None = None,
        selection_mode: str | None = None,
    ):
        self._session_factory = session_factory
        self._provider_factory = provider_factory
        self._embedder_factory = embedder_factory
        self._selection_mode = selection_mode

    async def has_approved_workflows(self, tenant_id: str) -> bool:
        async with self._session_factory() as db:
            return (
                await db.scalar(
                    select(ExtractedWorkflowModel.workflow_id).where(
                        ExtractedWorkflowModel.tenant_id == tenant_id,
                        ExtractedWorkflowModel.status == "approved",
                    ).limit(1)
                )
            ) is not None

    async def run(self, context: AgentContext) -> AgentResult:
        # The field patterns are English, so also read the English translation of a
        # non-English message. Earlier turns are not translated.
        english_query = context.metadata.get("english_query") or ""
        previous = context.metadata.get("previous_completeness") or None
        history = [
            str(message.get("content", ""))
            for message in context.conversation_history
            if message.get("role", "user") == "user"
        ]
        async with self._session_factory() as db:
            specs = await load_specs(db, context.tenant_id)
            workflows = list(
                (
                    await db.execute(
                        select(ExtractedWorkflowModel).where(
                            ExtractedWorkflowModel.tenant_id == context.tenant_id,
                            ExtractedWorkflowModel.status == "approved",
                        ).order_by(ExtractedWorkflowModel.updated_at.desc())
                    )
                ).scalars().all()
            )

        case = current_case(context.user_query, history, specs)
        case_texts = case + ([english_query] if english_query else [])
        found = detect_case(case_texts, specs)
        current = detect("\n".join(filter(None, [context.user_query, english_query])), specs)
        combined_text = "\n".join(case_texts)
        used_translated = bool(english_query)

        pending_id = previous.get("workflow_id") if isinstance(previous, dict) and previous.get("missing_fields") else None
        is_reply = len(case) > 1 or is_follow_up_form_answer(context.user_query, specs)

        # The built-in danger-sign checklist (existing rule) takes precedence.
        if has_danger_sign(combined_text) or (pending_id == DANGER_SIGN_CHECKLIST_ID and is_reply):
            info = evaluate(
                workflow_id=DANGER_SIGN_CHECKLIST_ID, workflow_name=_DANGER_SIGN_NAME,
                required=_DANGER_SIGN_FIELDS, source_pages=[], specs=specs, found=found, current=current,
                asked_before=pending_id == DANGER_SIGN_CHECKLIST_ID and is_reply,
            )
            return self._result(info, specs, case, used_translated, {"method": "danger_sign_rule"})

        eligible = [w for w in workflows if w.required_fields]
        if not eligible:
            return self._no_workflow(
                "No approved workflow is available for this tenant. Approve an extracted workflow in "
                "Documents before checking missing information.",
                case,
                {"reason": "no_approved_workflows"},
            )

        workflow = None
        selection: dict[str, Any]
        continued = next((w for w in eligible if w.workflow_id == pending_id), None) if is_reply else None
        if continued is not None:
            # A reply to a pending form continues it without choosing again.
            workflow = continued
            selection = {"method": "continued", "reason": "Reply to a pending form."}
        elif (self._selection_mode or settings.workflow_selection_mode) == "fields":
            workflow = max(eligible, key=lambda w: _field_match_score(w.required_fields or [], found))
            selection = {"method": "fields", "reason": "Best match between required fields and details given."}
        else:
            pick = await pick_workflow(
                combined_text, eligible, self._provider(), self._embedder(), settings.workflow_shortlist_size
            )
            workflow, selection = pick.workflow, pick.record

        if workflow is None:
            return self._no_workflow("", case, selection)

        info = evaluate(
            workflow_id=workflow.workflow_id, workflow_name=workflow.name,
            required=[key for key in workflow.required_fields if _spec(specs, key)],
            source_pages=workflow.source_pages or [], specs=specs, found=found, current=current,
            asked_before=continued is not None,
        )
        unavailable = [key for key in workflow.required_fields if not _spec(specs, key)]
        if unavailable:
            # Saving and approval block unknown fields; skip rather than ask an
            # unanswerable question.
            logger.warning("workflow_requires_unknown_fields", workflow_id=workflow.workflow_id, fields=unavailable)
        result = self._result(info, specs, case, used_translated, selection)
        result.sources = [workflow.document_id]
        return result

    def _provider(self) -> BaseAIProvider:
        if self._provider_factory:
            return self._provider_factory()
        from backend.ai.providers import get_provider

        return get_provider()

    def _embedder(self) -> BaseAIProvider | None:
        try:
            if self._embedder_factory:
                return self._embedder_factory()
            from backend.ai.providers import get_embedding_provider

            return get_embedding_provider()
        except Exception:  # noqa: BLE001 - the picker falls back to an unranked shortlist
            return None

    def _no_workflow(self, answer: str, case_texts: list[str], selection: dict) -> AgentResult:
        return AgentResult(
            answer=answer,
            agent_name=self.agent_name,
            requires_human_review=True,
            metadata={
                "workflow_id": None,
                "missing_fields": [],
                "source_pages": [],
                "completeness": None,
                "selection": selection,
                "case_texts": case_texts,
            },
        )

    def _result(
        self,
        info: dict[str, Any],
        specs: Mapping[str, FieldSpec],
        case_texts: list[str],
        used_translated: bool,
        selection: dict,
    ) -> AgentResult:
        builtin = info["workflow_id"] == DANGER_SIGN_CHECKLIST_ID
        pages = ", ".join(str(page) for page in info["source_pages"]) or "not recorded"
        source = (
            "Source: built-in danger-sign checklist (not from an approved document)."
            if builtin
            else f"Source: document pages {pages}."
        )
        if info["missing_fields"]:
            questions = []
            for key in info["missing_fields"]:
                line = f"- {_question(specs, key)}"
                if key in info["invalid_fields"]:
                    line += " (The answer given was not accepted; check the unit or the allowed range.)"
                questions.append(line)
            intro = (
                "A general danger sign was reported. Please provide:"
                if builtin
                else f"Based on the approved **{info['workflow_name']}** workflow, please provide:"
            )
            answer = f"## Missing information\n\n{intro}\n\n" + "\n".join(questions) + f"\n\n{source}"
        else:
            done = (
                "All details in the danger-sign checklist are present."
                if builtin
                else f"All required fields in **{info['workflow_name']}** are present."
            )
            if info["unknown_fields"]:
                done += " Not known: " + ", ".join(_label(specs, key) for key in info["unknown_fields"]) + "."
            answer = f"## Completeness check\n\n{done}\n\n{source}"
        return AgentResult(
            answer=answer,
            agent_name=self.agent_name,
            requires_human_review=True,
            metadata={
                "workflow_id": info["workflow_id"],
                "missing_fields": info["missing_fields"],
                "unknown_fields": info["unknown_fields"],
                "source_pages": info["source_pages"],
                "used_translated_input": used_translated,
                "completeness": info,
                "selection": selection,
                "case_texts": case_texts,
            },
        )


def _field_match_score(required_fields: list[str], found: Detected) -> tuple[int, int]:
    """Prefer the approved workflow with the strongest observed fact match."""
    return len(set(required_fields) & found.answered), len(required_fields)


__all__ = [
    "CompletenessAgent",
    "DANGER_SIGN_CHECKLIST_ID",
    "FREE_TEXT_PATTERNS",
    "completeness_note",
    "current_case",
    "has_danger_sign",
    "is_follow_up_form_answer",
]
