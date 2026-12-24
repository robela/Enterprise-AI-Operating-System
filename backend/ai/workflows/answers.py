"""Read workflow field answers from user text.

Only user text is evidence: assistant questions, retrieved text and generated answers
never count as answers. A labeled answer ("Child's age: 2 years") is checked against
the field's record (answer type, choices, units, range). Free text is matched with
conservative per-field patterns. "Not known" is recorded separately and is never
treated as a normal or negative finding.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache

from backend.ai.workflows.fields import DEFAULT_SPECS, FieldSpec, FieldUnit

Specs = Mapping[str, FieldSpec]

# Free-text evidence for the built-in fields (labeled answers are read separately).
FREE_TEXT_PATTERNS: dict[str, re.Pattern[str]] = {
    "child_age": re.compile(
        r"\b(?:\d+\s*(?:years?|months?|weeks?)(?:\s+old)?|age\s*(?:\((?:years?|months?)\))?\s*(?:is|:)?\s*\d+)\b",
        re.IGNORECASE,
    ),
    "general_danger_signs": re.compile(
        r"\b(?:danger signs?|unable to drink|not able to drink|vomits? everything|convulsions?|seizures?|unconscious)\b",
        re.IGNORECASE,
    ),
    "main_symptoms": re.compile(
        r"\b(?:fever|cough|diarrh(?:ea|oea)|vomiting|difficulty breathing|breathing problem)\b",
        re.IGNORECASE,
    ),
    "nutrition_status": re.compile(r"\b(?:nutrition|weight|malnourished|feeding|appetite)\b", re.IGNORECASE),
    "immunization_status": re.compile(r"\b(?:immuni[sz]ation|vaccin(?:e|ated|ation))\b", re.IGNORECASE),
    "other_problems": re.compile(r"\b(?:other problem|additional problem|also has)\b", re.IGNORECASE),
    # A reported danger sign does not answer "other danger signs"; only an explicit
    # statement about other signs does.
    "other_danger_signs": re.compile(r"\b(?:other|additional|more|no|any)\s+danger\s+signs?\b", re.IGNORECASE),
    "symptom_assessment": re.compile(
        r"\b(?:cough|diarrh(?:ea|oea)|malnutrition|malnourished|ear (?:problem|pain|discharge|infection))\b",
        re.IGNORECASE,
    ),
    "child_weight": re.compile(
        r"\b\d+(?:\.\d+)?\s*(?:kg|kgs|kilograms?)\b|\bweight\s*(?:\(kg\))?\s*(?:is|:)?\s*\d", re.IGNORECASE
    ),
}

_UNKNOWN = re.compile(
    r"^(?:unknown|not known|not assessed|not provided|unsure|n/?a|none provided|"
    r"not sure|i don'?t know|[?_-]+)\.?$",
    re.IGNORECASE,
)
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_QUESTION = re.compile(
    r"^(?:what|which|how|why|when|where|are|is|was|were|does|do|did|can|could|should|if|please)\b",
    re.IGNORECASE,
)


def _label_names(key: str, label: str, aliases: Sequence[str]) -> list[str]:
    """Typed labels for a field: its key, form label and aliases."""
    label = re.sub(r"\s*\([^)]*\)\s*$", "", label)
    names = {key.replace("_", " "), label, *aliases}
    # Longest first, so "general danger signs" wins over "danger signs".
    return sorted({name.casefold() for name in names if name}, key=len, reverse=True)


@lru_cache(maxsize=64)
def _compiled_labels(
    signature: tuple[tuple[str, str, tuple[str, ...]], ...],
) -> tuple[dict[str, re.Pattern[str]], str]:
    """Per-field label matchers and one joined pattern for splitting clauses."""
    matchers: dict[str, re.Pattern[str]] = {}
    alternatives: list[str] = []
    for key, label, aliases in signature:
        names = "|".join(
            r"[ _]".join(re.escape(word) for word in name.split())
            for name in _label_names(key, label, aliases)
        )
        # An optional note such as "(years)" or "(kg)" may name the unit.
        matchers[key] = re.compile(rf"(?:{names})(?:\s*\(([^)]{{0,40}})\))?\s*[:=]\s*(.*)$", re.IGNORECASE)
        alternatives.append(rf"(?:{names})(?:\s*\([^)]{{0,40}}\))?")
    return matchers, "|".join(alternatives)


def _labels(specs: Specs) -> tuple[dict[str, re.Pattern[str]], str]:
    return _compiled_labels(tuple((spec.key, spec.label, tuple(spec.aliases)) for spec in specs.values()))


def fact_clauses(text: str, specs: Specs | None = None) -> Iterator[str]:
    """Clauses of user text that can state facts; questions are skipped.

    A question can still describe the case ("What should I do for a 3 year old child
    with fever?"); that description is kept. Yes/no and hypothetical questions are not.
    """
    labels = _labels(DEFAULT_SPECS if specs is None else specs)[1]
    for part in re.split(
        # Line breaks, semicolons, sentence ends (not decimals), a comma before another
        # label, and the start of a trailing "what should I do" question.
        rf"[\n;|]+|(?<=[.!?])\s+|,\s*(?=(?:{labels})\s*[:=])|"
        r",\s*(?=(?:what|how|should|can|could)\b)|"
        r"\s+(?=(?:what|how)\s+(?:should|shall|do|does|can|could|would|is|are|to)\b)",
        text,
        flags=re.IGNORECASE,
    ):
        part = (part or "").strip().lstrip("-*• ")
        if not part:
            continue
        if _QUESTION.match(part):
            if not re.match(r"(?:what|which|how)\b", part, re.IGNORECASE):
                continue
            embedded = re.search(
                r"\b(?:a|the|this|my|our)\s+(?:\d+(?:\.\d+)?[ -]*(?:years?|months?|weeks?|days?)[ -]+old\s+)?"
                r"(?:baby|child|infant|patient|person|client)\b.*",
                part,
                re.IGNORECASE,
            )
            if (
                not embedded
                or re.search(r"\b(?:if|whether|might|could|may)\b", part[: embedded.start()], re.IGNORECASE)
                or not re.search(r"\b(?:weighing|has|with|old|is)\b", embedded.group(), re.IGNORECASE)
            ):
                continue
            part = embedded.group().rstrip("?")
        elif "?" in part:
            continue
        yield part.rstrip(".")


def _unit(spec: FieldSpec, text: str | None) -> FieldUnit | None:
    """The unit a typed unit name or alias refers to."""
    if not text:
        return None
    folded = text.strip().casefold()
    for unit in spec.units:
        names = {unit.name.casefold(), *(alias.casefold() for alias in unit.aliases)}
        if folded in names or (folded.endswith("s") and folded[:-1] in names):
            return unit
    return None


def number_value(spec: FieldSpec, value: str, unit_hint: str | None = None) -> float | None:
    """The value in the canonical unit, or None if it is not an in-range number.

    The unit comes from the value, else a label note such as "(kg)", else the field's
    default unit. Without any of these the value is not accepted.
    """
    match = re.fullmatch(rf"({_NUMBER})\s*([A-Za-z]+)?(?:\s+old)?", value.strip(), re.IGNORECASE)
    if not match:
        return None
    unit = _unit(spec, match.group(2)) if match.group(2) else _unit(spec, unit_hint) or _unit(spec, spec.default_unit)
    if unit is None:
        return None
    canonical = float(match.group(1).replace(",", "")) * unit.factor
    # Small tolerance: unit factors such as 1/365.25 are not exact.
    if spec.min_value is not None and canonical < spec.min_value - 1e-9:
        return None
    if spec.max_value is not None and canonical > spec.max_value + 1e-9:
        return None
    return canonical


def accepted(spec: FieldSpec, value: str, unit_hint: str | None = None) -> bool:
    """Whether a labeled answer counts, under the field's record."""
    if spec.answer_type == "number":
        return number_value(spec, value, unit_hint) is not None
    if spec.answer_type == "yes_no":
        return value.casefold().rstrip(".") in {"yes", "no"}
    folded = value.casefold().rstrip(".")
    choices = {choice.casefold() for choice in spec.choices}
    exclusive = {choice.casefold() for choice in spec.exclusive_choices}
    if folded in choices or folded in exclusive:
        return True
    if spec.answer_type == "multi_choice" and all(item.strip() in choices for item in folded.split(",")):
        return True
    return spec.answer_type == "text" or spec.accept_other_text


@dataclass
class Detected:
    """Fields found in user text."""

    answered: set[str] = field(default_factory=set)
    unknown: set[str] = field(default_factory=set)
    # A labeled value the field's record does not accept (wrong unit, out of range,
    # not one of the choices): asked again rather than treated as answered.
    invalid: set[str] = field(default_factory=set)

    def __ior__(self, other: "Detected") -> "Detected":
        self.answered |= other.answered
        self.unknown |= other.unknown
        self.invalid |= other.invalid
        return self

    def settle(self) -> "Detected":
        """An answer anywhere in the case wins over "Not known" or an invalid value."""
        self.unknown -= self.answered
        self.invalid -= self.answered | self.unknown
        return self


def detect(text: str, specs: Specs) -> Detected:
    """Answered, not known and not accepted fields in one user text."""
    matchers, _ = _labels(specs)
    found = Detected()
    for part in fact_clauses(text, specs):
        labeled = False
        for key, matcher in matchers.items():
            match = matcher.match(part)
            if not match:
                continue
            labeled = True
            value = match.group(2).strip()
            if not value or "?" in value:
                continue
            if _UNKNOWN.fullmatch(value):
                found.unknown.add(key)
            elif accepted(specs[key], value, match.group(1)):
                found.answered.add(key)
            else:
                found.invalid.add(key)
        if labeled:
            continue
        for key, pattern in FREE_TEXT_PATTERNS.items():
            if key in specs and pattern.search(part):
                found.answered.add(key)
    return found.settle()


def detect_case(texts: Sequence[str], specs: Specs) -> Detected:
    """Fields across all user texts of one case."""
    found = Detected()
    for text in texts:
        found |= detect(text, specs)
    return found.settle()


def is_labeled_reply(text: str, specs: Specs) -> bool:
    """True for a form reply: it starts with a labeled answer to a known field and asks
    nothing. Later clauses may be unlabeled, as when a typed answer has two sentences."""
    matchers, _ = _labels(specs)
    parts = list(fact_clauses(text, specs))
    if not parts or "?" in text:
        return False
    return any(matcher.match(parts[0]) for matcher in matchers.values())


def form_reply(answers: Mapping[str, str], specs: Specs) -> str:
    """The reply text the follow-up form sends, one "Label: answer" per line."""
    return "\n".join(
        f"{specs[key].label if key in specs else key.replace('_', ' ')}: {value}"
        for key, value in answers.items()
        if str(value).strip()
    )
