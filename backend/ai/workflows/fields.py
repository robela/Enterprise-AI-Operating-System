"""Details a workflow can require (workflow fields), as admin-managed records.

Each record says how the detail is asked (question, form label, help) and what an
accepted answer looks like (answer type, choices, units and range). Every detail can
also be answered "Not known": a user is never forced to provide information.

Tenants edit these records in the ``workflow_fields`` table; ``DEFAULT_FIELDS`` is the
built-in set every tenant starts with. Keys are permanent: saved chats and workflows
refer to them, so only the rest of a record can be edited. This module has no
database imports so schemas and agents can use it without import cycles.
"""
from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

FieldKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
AnswerType = Literal["number", "choice", "multi_choice", "yes_no", "text"]
_Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
_Word = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z]{1,20}$")]


class FieldUnit(BaseModel):
    """One accepted unit; ``factor`` converts a value into the canonical unit."""

    model_config = ConfigDict(extra="forbid")
    name: _Word
    factor: float = Field(gt=0)
    aliases: list[_Word] = Field(default_factory=list, max_length=10)


class FieldTranslation(BaseModel):
    """A field's form texts in one language.

    Display only: the form still sends the English answers, so the backend reads
    replies in English. An empty text or list keeps the English one.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(default="", max_length=120)
    question: str = Field(default="", max_length=500)
    help_text: str = Field(default="", max_length=500)
    # Same order as the English answers.
    choices: list[_Short] = Field(default_factory=list, max_length=20)
    exclusive_choices: list[_Short] = Field(default_factory=list, max_length=5)


class FieldDefinition(BaseModel):
    """Editable part of a field record (everything except its key)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=120)
    question: str = Field(min_length=1, max_length=500)
    help_text: str = Field(default="", max_length=500)
    answer_type: AnswerType
    # choice / multi_choice: the accepted answers. text: suggested answers.
    choices: list[_Short] = Field(default_factory=list, max_length=20)
    # multi_choice only: answers that must be chosen alone ("None of these").
    exclusive_choices: list[_Short] = Field(default_factory=list, max_length=5)
    units: list[FieldUnit] = Field(default_factory=list, max_length=8)
    # Unit assumed when a typed number has none. None means a unit is required.
    default_unit: Optional[str] = None
    # Inclusive limits in the canonical unit (the unit whose factor is 1).
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    # choice / multi_choice: also accept typed answers outside the choices.
    accept_other_text: bool = False
    # Extra labels recognized in typed replies.
    aliases: list[
        Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z][A-Za-z ]{0,59}$")]
    ] = Field(default_factory=list, max_length=10)
    # Form texts by ISO 639-1 language code, e.g. "am" for Amharic.
    translations: dict[
        Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")], FieldTranslation
    ] = Field(default_factory=dict)

    @field_validator("choices", "exclusive_choices")
    @classmethod
    def plain_choices(cls, values: list[str]) -> list[str]:
        """Reject answers that would break form replies ("Label: answer") or repeat."""
        for value in values:
            if any(mark in value for mark in ";:\n?"):
                raise ValueError("Answers cannot contain ; : ? or line breaks")
        if len({value.casefold() for value in values}) != len(values):
            raise ValueError("Duplicate answers are not allowed")
        return values

    @model_validator(mode="after")
    def consistent(self) -> "FieldDefinition":
        """Check that units, ranges and answers fit the answer type."""
        kind = self.answer_type
        if kind == "number":
            if not self.units:
                raise ValueError("Number fields need at least one unit")
            names = [unit.name.casefold() for unit in self.units]
            spelled = names + [alias.casefold() for unit in self.units for alias in unit.aliases]
            if len(set(spelled)) != len(spelled):
                raise ValueError("Unit names and aliases must be unique")
            if (self.min_value is not None or self.max_value is not None) and not any(
                unit.factor == 1 for unit in self.units
            ):
                raise ValueError("Ranges need a canonical unit with factor 1")
            if self.default_unit is not None and self.default_unit.casefold() not in names:
                raise ValueError("Default unit must be one of the units")
            if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
                raise ValueError("Minimum must not exceed maximum")
        elif self.units or self.default_unit or self.min_value is not None or self.max_value is not None:
            raise ValueError("Units and ranges apply to number fields only")
        if kind == "choice" and len(self.choices) < 2:
            raise ValueError("Choice fields need at least two answers")
        if kind == "multi_choice":
            if not self.choices:
                raise ValueError("Multiple-choice fields need answers")
            if any("," in value for value in self.choices):
                raise ValueError("Multiple-choice answers cannot contain commas")
        elif self.exclusive_choices:
            raise ValueError("Exclusive answers apply to multiple-choice only")
        if kind == "yes_no" and self.choices:
            raise ValueError("Yes/No fields have fixed answers")
        overlap = {value.casefold() for value in self.choices} & {
            value.casefold() for value in self.exclusive_choices
        }
        if overlap:
            raise ValueError("An answer cannot be both normal and exclusive")
        for language, translation in self.translations.items():
            for name in ("choices", "exclusive_choices"):
                translated, english = getattr(translation, name), getattr(self, name)
                if translated and len(translated) != len(english):
                    raise ValueError(
                        f"Translated answers ({language}) need one per English answer, in the same order"
                    )
        return self


class FieldSpec(FieldDefinition):
    """A complete field record as used by chat and the follow-up form."""

    key: FieldKey


# The fields this repository has always had. Wording is unchanged from the earlier
# hardcoded questions and form labels; tenants can reword them or add their own.
DEFAULT_FIELDS: list[FieldSpec] = [
    FieldSpec(
        key="child_age",
        label="Child's age",
        question="What is the child's age?",
        answer_type="number",
        units=[
            FieldUnit(name="years", factor=1, aliases=["year", "yrs", "yr"]),
            FieldUnit(name="months", factor=1 / 12, aliases=["month"]),
            FieldUnit(name="weeks", factor=7 / 365.25, aliases=["week"]),
            FieldUnit(name="days", factor=1 / 365.25, aliases=["day"]),
        ],
        # The form has always sent the age in years.
        default_unit="years",
        min_value=0,
        max_value=18,
        aliases=["age"],
    ),
    FieldSpec(
        key="general_danger_signs",
        label="General danger signs",
        question=(
            "Are there any general danger signs, such as inability to drink, vomiting everything, "
            "convulsions, or unconsciousness?"
        ),
        answer_type="choice",
        choices=["No danger signs", "Danger signs present"],
        # Typed answers such as "danger signs: none" have always counted.
        accept_other_text=True,
        aliases=["danger signs", "danger sign"],
    ),
    FieldSpec(
        key="main_symptoms",
        label="Main symptoms",
        question="What are the child's main symptoms?",
        answer_type="text",
        aliases=["main symptom", "symptoms"],
    ),
    FieldSpec(
        key="nutrition_status",
        label="Nutrition or feeding status",
        question="What is known about the child's nutrition or feeding status?",
        answer_type="text",
        aliases=["nutrition", "feeding status"],
    ),
    FieldSpec(
        key="immunization_status",
        label="Immunization status",
        question="What is the child's immunization status?",
        answer_type="text",
        choices=["Up to date", "Not up to date"],
        aliases=["immunisation status", "vaccination status"],
    ),
    FieldSpec(
        key="other_problems",
        label="Other problems",
        question="Are there any other problems that need assessment?",
        answer_type="text",
        aliases=["other problem", "additional problems"],
    ),
    FieldSpec(
        key="other_danger_signs",
        label="Other danger signs",
        question=(
            "Are there any other general danger signs (unable to drink or breastfeed, vomits everything, "
            "convulsions, lethargic or unconscious)?"
        ),
        answer_type="choice",
        choices=["No other danger signs", "Other danger signs present"],
        accept_other_text=True,
    ),
    FieldSpec(
        key="symptom_assessment",
        label="Cough, diarrhoea, malnutrition, ear problems",
        question=(
            "Assess for cough, diarrhoea, malnutrition, and ear problems, depending on the child's age. "
            "What did you find?"
        ),
        answer_type="text",
    ),
    FieldSpec(
        key="child_weight",
        label="Child's weight",
        question="What is the child's weight (kg)? It is needed for accurate drug dose calculation.",
        answer_type="number",
        units=[
            FieldUnit(name="kg", factor=1, aliases=["kgs", "kilogram", "kilograms"]),
            FieldUnit(name="g", factor=0.001, aliases=["gram", "grams"]),
        ],
        default_unit="kg",
        # The limits the follow-up form has always applied.
        min_value=0,
        max_value=100,
        aliases=["weight"],
    ),
]
DEFAULT_SPECS: dict[str, FieldSpec] = {spec.key: spec for spec in DEFAULT_FIELDS}
