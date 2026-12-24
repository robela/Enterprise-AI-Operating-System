"""Deterministic extraction of reviewable workflow drafts from PDF pages.

Pages are numbered from 1 in PDF order. Limits apply per page, so one long page
cannot stop later pages from being read.
"""
from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass

from backend.ai.graph.completeness import page_instructions

# Whole words only: "age" must not match "page" or "dosage".
_FIELD_ALIASES = {
    r"ages?": "child_age",
    r"danger signs?": "general_danger_signs",
    r"symptoms?": "main_symptoms",
    r"nutrition(?:al)?": "nutrition_status",
    r"immuni[sz]ations?": "immunization_status",
    r"other problems?": "other_problems",
}
_FIELD_PATTERNS = [(re.compile(rf"\b{pattern}\b"), field) for pattern, field in _FIELD_ALIASES.items()]
_TITLE_PREFIX = re.compile(r"^(?:[■▼➤—-]\s*)*", re.IGNORECASE)


@dataclass(frozen=True)
class WorkflowDraft:
    name: str
    workflow_type: str
    steps: list[str]
    required_fields: list[str]
    source_pages: list[int]
    source_excerpt: str
    confidence: str


@dataclass(frozen=True)
class ExtractionReport:
    """Drafts plus which pages had instructions or were cut short."""

    drafts: list[WorkflowDraft]
    pages_with_instructions: list[int]
    # Pages whose instructions were cut by the per-page limit, or never turned into
    # drafts because the draft limit was reached first.
    truncated_pages: list[int]

    @property
    def truncated(self) -> bool:
        return bool(self.truncated_pages)


def _draft(page_number: int, steps: list[str]) -> WorkflowDraft:
    title = _TITLE_PREFIX.sub("", steps[0]).rstrip(".")[:120]
    normalized_steps = list(dict.fromkeys(steps))
    source_excerpt = " ".join(normalized_steps)[:1500]
    return WorkflowDraft(
        name=title or f"Assessment workflow (page {page_number})",
        workflow_type="assessment",
        steps=normalized_steps,
        required_fields=_infer_required_fields(source_excerpt),
        source_pages=[page_number],
        source_excerpt=source_excerpt,
        confidence="medium",
    )


def extract_workflow_report(
    pages: list[str],
    limit: int = 100,
    per_page: int = 30,
    skip_pages: Collection[int] = (),
) -> ExtractionReport:
    """Group at least two explicit instructions per page into review drafts.

    ``skip_pages`` are pages that already have reviewed, edited or hand-written
    workflows, so re-extraction cannot duplicate reviewed work.
    """
    drafts: list[WorkflowDraft] = []
    with_instructions: list[int] = []
    truncated: list[int] = []
    seen: set[str] = set()
    for page_number, page_text in enumerate(pages, start=1):
        if page_number in skip_pages:
            continue
        steps = []
        for sentence in page_instructions(page_text):
            if sentence.casefold() not in seen:
                seen.add(sentence.casefold())
                steps.append(sentence)
        if len(steps) < 2:
            continue
        with_instructions.append(page_number)
        if len(drafts) >= limit:
            truncated.append(page_number)
            continue
        if len(steps) > per_page:
            truncated.append(page_number)
        drafts.append(_draft(page_number, steps[:per_page]))
    return ExtractionReport(drafts, with_instructions, truncated)


def extract_workflow_drafts(pages: list[str], limit: int = 100) -> list[WorkflowDraft]:
    """Drafts only; see extract_workflow_report for what was cut short."""
    if limit <= 0:
        return []
    return extract_workflow_report(pages, limit=limit).drafts


def _infer_required_fields(source_text: str) -> list[str]:
    normalized = source_text.casefold()
    return list(dict.fromkeys(field for pattern, field in _FIELD_PATTERNS if pattern.search(normalized)))
