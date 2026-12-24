"""Reading workflow field answers, and validating field records."""
import pytest
from pydantic import ValidationError

from backend.ai.workflows.answers import detect, detect_case, fact_clauses, is_labeled_reply
from backend.ai.workflows.fields import DEFAULT_SPECS, FieldDefinition, FieldSpec

SPECS = dict(DEFAULT_SPECS)


@pytest.mark.parametrize(
    "reply",
    [
        "Child's age: 2 years",
        "Child's age (years): 2",  # the unit named in the label note
        "Child's age: 2",  # the field's default unit
        "Child's age: 18 months",
        "Age: 30 weeks",
    ],
)
def test_labeled_numbers_with_units_are_accepted(reply) -> None:
    assert detect(reply, SPECS).answered == {"child_age"}


@pytest.mark.parametrize("reply", ["Child's age: 250 years", "Child's weight: 300 kg", "Child's age: two"])
def test_values_the_record_does_not_accept_are_invalid(reply) -> None:
    found = detect(reply, SPECS)

    assert found.answered == set()
    assert len(found.invalid) == 1


def test_grams_convert_to_the_canonical_unit() -> None:
    assert detect("Child's weight: 11500 g", SPECS).answered == {"child_weight"}
    assert detect("Child's weight: 150000 g", SPECS).invalid == {"child_weight"}


@pytest.mark.parametrize("value", ["Not known", "unknown", "not sure", "I don't know", "-"])
def test_not_known_is_recorded_separately(value) -> None:
    found = detect(f"Immunization status: {value}", SPECS)

    assert found.unknown == {"immunization_status"}
    assert found.answered == set()


def test_an_answer_later_in_the_case_wins_over_not_known() -> None:
    found = detect_case(["Child's age: Not known", "Child's age: 3 years"], SPECS)

    assert found.answered == {"child_age"}
    assert found.unknown == set()


def test_choice_fields_accept_only_their_answers_unless_other_text_is_allowed() -> None:
    strict = FieldSpec(
        key="visit_type", label="Visit type", question="Is this a first or follow-up visit?",
        answer_type="choice", choices=["First visit", "Follow-up visit"],
    )
    specs = {**SPECS, "visit_type": strict}

    assert detect("Visit type: Follow-up visit", specs).answered == {"visit_type"}
    assert detect("Visit type: sometime", specs).invalid == {"visit_type"}
    # General danger signs allow typed answers ("none"), as they always have.
    assert detect("General danger signs: none", specs).answered == {"general_danger_signs"}


def test_multi_choice_and_yes_no() -> None:
    specs = {
        **SPECS,
        "symptoms_seen": FieldSpec(
            key="symptoms_seen", label="Symptoms seen", question="Which symptoms?",
            answer_type="multi_choice", choices=["Cough", "Rash"], exclusive_choices=["None of these"],
        ),
        "referred": FieldSpec(key="referred", label="Referred", question="Referred?", answer_type="yes_no"),
    }

    assert detect("Symptoms seen: Cough, Rash", specs).answered == {"symptoms_seen"}
    assert detect("Symptoms seen: None of these", specs).answered == {"symptoms_seen"}
    assert detect("Referred: Yes", specs).answered == {"referred"}
    assert detect("Referred: maybe", specs).invalid == {"referred"}


def test_free_text_still_counts_for_unlabeled_messages() -> None:
    assert detect("The child is 3 years old and has fever", SPECS).answered >= {"child_age", "main_symptoms"}


def test_questions_are_not_answers_but_a_described_case_is() -> None:
    assert list(fact_clauses("Is the child 3 years old?")) == []
    assert list(fact_clauses("What should I do for a 3 year old child with fever?")) == [
        "a 3 year old child with fever"
    ]
    assert list(fact_clauses("Child is lethargic what should I do")) == ["Child is lethargic"]


def test_labeled_replies_are_recognized() -> None:
    assert is_labeled_reply("Child's age: 2 years\nImmunization status: Up to date", SPECS)
    assert is_labeled_reply("Child's age (years): 2. Other danger signs: No other danger signs", SPECS)
    # A typed answer can have more than one sentence.
    assert is_labeled_reply("Nutrition or feeding status: Eats well. Drinks well.\nChild's age: 2 years", SPECS)
    assert not is_labeled_reply("My child has a cough", SPECS)
    assert not is_labeled_reply("Child's age: 2 years. What should I give?", SPECS)


@pytest.mark.parametrize(
    "definition, error",
    [
        ({"answer_type": "number"}, "at least one unit"),
        ({"answer_type": "number", "units": [{"name": "kg", "factor": 0.5}], "min_value": 1}, "canonical unit"),
        ({"answer_type": "choice", "choices": ["Only one"]}, "at least two"),
        ({"answer_type": "text", "min_value": 1}, "number fields only"),
        ({"answer_type": "choice", "choices": ["Yes: really", "No"]}, "cannot contain"),
        ({"answer_type": "yes_no", "choices": ["Yes", "No"]}, "fixed answers"),
        (
            {"answer_type": "choice", "choices": ["A", "B"], "translations": {"am": {"choices": ["ሀ"]}}},
            "one per English answer",
        ),
    ],
)
def test_field_records_are_validated(definition, error) -> None:
    with pytest.raises(ValidationError, match=error):
        FieldDefinition(label="Detail", question="What is it?", **definition)


def test_field_keys_are_snake_case() -> None:
    with pytest.raises(ValidationError):
        FieldSpec(key="Child Age", label="Age", question="Age?", answer_type="text")
