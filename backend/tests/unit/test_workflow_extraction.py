from backend.ai.graph.completeness import join_wrapped_lines, page_instructions
from backend.ai.graph.workflow_extraction import extract_workflow_drafts, extract_workflow_report


def test_extract_workflow_drafts_groups_same_page_instructions() -> None:
    drafts = extract_workflow_drafts(
        [
            "Ask the child's age. Check for general danger signs. "
            "Ask about main symptoms. Check nutrition and immunization status.",
        ]
    )

    assert len(drafts) == 1
    assert drafts[0].source_pages == [1]
    assert drafts[0].required_fields == [
        "child_age",
        "general_danger_signs",
        "main_symptoms",
        "nutrition_status",
        "immunization_status",
    ]
    assert len(drafts[0].steps) == 4


def test_extract_workflow_drafts_skips_single_instruction_pages() -> None:
    assert extract_workflow_drafts(["Ask the child's age."]) == []


def test_wrapped_instructions_are_rejoined() -> None:
    page = "Ask the mother whether the child is able\nto drink or breastfeed.\nCheck the child's\nimmunization status."

    assert join_wrapped_lines(page).splitlines() == [
        "Ask the mother whether the child is able to drink or breastfeed.",
        "Check the child's immunization status.",
    ]


def test_bullets_still_start_a_new_instruction() -> None:
    page = "Ask about cough and\n- Check for fever."

    assert len(join_wrapped_lines(page).splitlines()) == 2


def test_facilitation_steps_are_not_workflow_steps() -> None:
    page = (
        "Ask the learners to form groups of three. Check that each group has a flip chart. "
        "Ask the child's age. Check for general danger signs."
    )

    assert page_instructions(page) == ["Ask the child's age.", "Check for general danger signs."]


def test_fields_are_matched_as_whole_words() -> None:
    # "page" and "dosage" contain "age" but are not the child's age.
    drafts = extract_workflow_drafts(["Check the dosage on the next page. Record the dose given."])

    assert drafts[0].required_fields == []


def test_limits_apply_per_page_and_are_reported() -> None:
    long_page = " ".join(f"Check item number {n} carefully." for n in range(40))
    report = extract_workflow_report([long_page, "Ask the child's age. Check immunization status."], per_page=30)

    # The long first page does not stop the second page being read.
    assert [draft.source_pages for draft in report.drafts] == [[1], [2]]
    assert len(report.drafts[0].steps) == 30
    assert report.truncated_pages == [1]
    assert report.pages_with_instructions == [1, 2]


def test_skip_pages_leaves_reviewed_pages_alone() -> None:
    pages = ["Ask the child's age. Check immunization status.", "Ask about symptoms. Check nutrition."]

    report = extract_workflow_report(pages, skip_pages={1})

    assert [draft.source_pages for draft in report.drafts] == [[2]]
