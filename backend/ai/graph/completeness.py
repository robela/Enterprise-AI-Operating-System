"""Extract review candidates for completeness rules from source PDF text."""
from __future__ import annotations

import re
from dataclasses import dataclass


_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n+")
_BULLET = re.compile(r"^\s*(?:[■▼➤—•*-]|\d+[.)])\s*")
# A line ending in one of these words continues on the next line.
_CONTINUES = re.compile(
    r"(?:,|\b(?:and|or|the|a|an|of|to|for|with|if|whether|in|on|at|by|is|are))$",
    re.IGNORECASE,
)
_REQUIREMENT_INSTRUCTION = re.compile(
    r"^(?:[■▼➤—-]\s*)*(?:assess|ask|check|determine|measure|look for|evaluate|record)\b",
    re.IGNORECASE,
)
# Training guides address the class, not the case ("Ask the learners to form
# groups"). Those are facilitation steps, never requirements.
_FACILITATION = re.compile(
    r"\b(?:learners?|participants?|trainees?|students?|facilitators?|trainers?|"
    r"(?:each|the|small|other) groups?|groups of|flip ?charts?|in the app|"
    r"(?:this|the|next) (?:session|unit|module|exercise)|"
    r"ask (?:them|everyone|a volunteer|volunteers) to)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RequirementCandidate:
    """A source-backed item that must be approved before becoming a rule."""

    text: str
    page_number: int


def join_wrapped_lines(page_text: str) -> str:
    """Rejoin one instruction that the PDF layout wrapped onto several lines.

    A line continues the previous one when the previous line has no closing
    punctuation and either ends in a connecting word or the new line starts in lower
    case. Bullets and capitalized lines still start a new instruction.
    """
    lines: list[str] = []
    for raw in page_text.splitlines():
        line = raw.strip()
        if not line:
            lines.append("")
            continue
        previous = lines[-1] if lines else ""
        if (
            previous
            and not _BULLET.match(line)
            and not re.search(r"[.!?:;]$", previous)
            and (line[0].islower() or _CONTINUES.search(previous))
        ):
            lines[-1] = f"{previous} {line}"
        else:
            lines.append(line)
    return "\n".join(lines)


def page_instructions(page_text: str) -> list[str]:
    """Explicit instructions on one page, in order."""
    instructions: list[str] = []
    for raw_sentence in _SENTENCE_BOUNDARY.split(join_wrapped_lines(page_text)):
        sentence = " ".join(raw_sentence.split())
        if (
            len(sentence) >= 12
            and _REQUIREMENT_INSTRUCTION.search(sentence)
            and not _FACILITATION.search(sentence)
        ):
            instructions.append(sentence)
    return instructions


def extract_requirement_candidates(pages: list[str], limit: int = 50) -> list[RequirementCandidate]:
    """Return unique, explicit assessment candidates with their PDF page number.

    This deliberately does not infer clinical requirements. Its output is a review
    queue for a clinician or guideline owner to approve and structure as rules.
    """
    candidates: list[RequirementCandidate] = []
    seen: set[str] = set()

    for page_number, page_text in enumerate(pages, start=1):
        for sentence in page_instructions(page_text):
            normalized = sentence.casefold()
            if normalized in seen:
                continue
            seen.add(normalized)
            candidates.append(RequirementCandidate(text=sentence, page_number=page_number))
            if len(candidates) >= limit:
                return candidates

    return candidates
