"""Choose the approved workflow a question is about, or none.

1. Shortlist: the eligible workflows most similar to the question (embeddings of each
   workflow's name, description and steps), so the same question always gets the
   same candidates. If embedding fails, every eligible workflow up to the limit.
2. Pick: the chat model chooses one candidate or none, with a short reason.

Never raises: a failed call, unreadable output or an unknown choice all mean "no
workflow", so chat goes on without follow-up questions.
"""
from __future__ import annotations

import json
import math
import re
import textwrap
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog

from backend.ai.base import BaseAIProvider, ChatMessage

logger = structlog.get_logger(__name__)

_STEPS_CHARS = 600
_MAX_CACHED = 2000
# Workflow text -> embedding. A workflow's text changes only when it is edited, which
# changes the key, so entries never go stale.
_EMBEDDINGS: dict[str, list[float]] = {}

PICKER_PROMPT = textwrap.dedent(
    """
    You match a user's question to at most one assessment workflow.

    Choose the workflow whose assessment the question is about, using each
    workflow's name, description and steps. If no workflow in the list covers the
    question, or the question asks for general information rather than about a
    specific case, answer null. Do not pick a workflow just because it shares a word
    with the question.

    WORKFLOWS:
    {workflows}

    Respond only with JSON, no markdown:
    {{"workflow": <number from the list, or null>, "reason": "<at most 12 words>"}}
    """
).strip()


class WorkflowLike(Protocol):
    workflow_id: str
    name: str
    description: str
    steps: list
    required_fields: list
    status: str


@dataclass
class Pick:
    workflow: Any | None
    record: dict[str, Any] = field(default_factory=dict)


def workflow_text(workflow: WorkflowLike) -> str:
    """What a workflow is about: its name, description and steps."""
    parts = [workflow.name or "", workflow.description or "", " / ".join(workflow.steps or [])]
    return "\n".join(part for part in parts if part)[:2000]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


async def shortlist(
    question: str,
    workflows: Sequence[WorkflowLike],
    embedder: BaseAIProvider | None,
    limit: int,
) -> tuple[list[tuple[WorkflowLike, float | None]], str]:
    """The eligible workflows most similar to the question, and how they were chosen."""
    if not workflows:
        return [], "none eligible"
    if embedder is None:
        return [(w, None) for w in workflows[:limit]], "first eligible (no embedding provider)"
    texts = [workflow_text(w) for w in workflows]
    try:
        query = (await embedder.embed([question], input_type="query"))[0]
        stale = [text for text, vector in _EMBEDDINGS.items() if len(vector) != len(query)]
        for text in stale:  # another embedding model: re-embed
            del _EMBEDDINGS[text]
        new = [text for text in dict.fromkeys(texts) if text not in _EMBEDDINGS]
        if new:
            if len(_EMBEDDINGS) + len(new) > _MAX_CACHED:
                _EMBEDDINGS.clear()
            for text, vector in zip(new, await embedder.embed(new, input_type="document"), strict=True):
                _EMBEDDINGS[text] = list(vector)
        scored = [(w, _cosine(query, _EMBEDDINGS[text])) for w, text in zip(workflows, texts, strict=True)]
    except Exception as exc:  # noqa: BLE001 - fall back to an unranked shortlist
        logger.warning("workflow_shortlist_embedding_failed", error=type(exc).__name__)
        return [(w, None) for w in workflows[:limit]], "first eligible (similarity unavailable)"
    # Stable sort: equal scores keep the given order.
    scored.sort(key=lambda item: -item[1])
    return scored[:limit], "similarity to the question"


def _parse(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


async def pick_workflow(
    question: str,
    workflows: Sequence[WorkflowLike],
    provider: BaseAIProvider,
    embedder: BaseAIProvider | None,
    limit: int = 8,
) -> Pick:
    """The workflow the chat model picks from the shortlist, and what it did (for traces)."""
    candidates, method = await shortlist(question, workflows, embedder, limit)
    record: dict[str, Any] = {
        "method": "llm",
        "shortlist_method": method,
        "shortlist": [
            {"workflow_id": w.workflow_id, "name": w.name, **({"similarity": round(s, 3)} if s is not None else {})}
            for w, s in candidates
        ],
    }
    if not candidates:
        record["reason"] = "No approved workflow with required fields, so the picker was not called."
        return Pick(None, record)
    listing = "\n".join(
        f"[{number}] {w.name}\n"
        f"    Description: {w.description or 'not written'}\n"
        f"    Steps: {' / '.join(w.steps or [])[:_STEPS_CHARS]}"
        for number, (w, _) in enumerate(candidates, start=1)
    )
    started = time.perf_counter()
    try:
        response = await provider.chat(
            [
                ChatMessage(role="system", content=PICKER_PROMPT.format(workflows=listing)),
                ChatMessage(role="user", content=question),
            ],
            temperature=0,
            # Room for models that think before answering (see gemini.py).
            max_tokens=512,
        )
        data = _parse(response.content)
        choice = data.get("workflow")
        reason = str(data.get("reason", ""))[:200]
    except Exception as exc:  # noqa: BLE001 - any failure means "no workflow"
        logger.warning("workflow_picker_failed", error=type(exc).__name__)
        record.update(
            reason="The picker failed, so no workflow was chosen.",
            error=type(exc).__name__,
            seconds=round(time.perf_counter() - started, 3),
        )
        return Pick(None, record)
    record["seconds"] = round(time.perf_counter() - started, 3)
    if choice is None:
        record["reason"] = reason or "No workflow covers the question."
        return Pick(None, record)
    number = int(choice) if isinstance(choice, (int, float)) or re.fullmatch(r"\d+", str(choice)) else 0
    if not 1 <= number <= len(candidates):
        record.update(reason=f"Picked {choice!r}, which is not on the shortlist.", error="not_on_shortlist")
        return Pick(None, record)
    chosen = candidates[number - 1][0]
    record.update(reason=reason, choice=chosen.workflow_id)
    return Pick(chosen, record)
