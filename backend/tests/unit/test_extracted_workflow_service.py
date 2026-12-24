"""Workflow review lifecycle: edits need re-review, re-extraction keeps reviewed work."""
import pytest

from backend.core.exceptions.base import ValidationException
from backend.domains.documents.application.services.extracted_workflow_service import ExtractedWorkflowService

PAGES = [
    "Ask the child's age. Check immunization status.",
    "Ask about main symptoms. Check nutrition status.",
]


@pytest.mark.asyncio
async def test_editing_an_approved_workflow_sends_it_back_to_draft(db_session) -> None:
    service = ExtractedWorkflowService(db_session)
    workflows, _, _ = await service.extract("tenant-life-1", "doc-1", PAGES)
    approved = await service.set_status("tenant-life-1", workflows[0].workflow_id, "approved", "reviewer-1")
    assert approved.status == "approved"

    edited = await service.update("tenant-life-1", approved.workflow_id, description="Sick child visit")

    assert edited.status == "draft"
    assert edited.reviewed_by is None
    assert edited.origin == "edited"


@pytest.mark.asyncio
async def test_re_extraction_keeps_reviewed_and_edited_work(db_session) -> None:
    service = ExtractedWorkflowService(db_session)
    workflows, _, _ = await service.extract("tenant-life-2", "doc-2", PAGES)
    first, second = workflows
    await service.set_status("tenant-life-2", first.workflow_id, "approved", "reviewer-1")
    await service.update("tenant-life-2", second.workflow_id, name="Symptoms and nutrition")

    again, report, skipped = await service.extract("tenant-life-2", "doc-2", PAGES)

    # Both reviewed pages are skipped, so nothing is duplicated or lost.
    assert {w.workflow_id for w in again} == {first.workflow_id, second.workflow_id}
    assert report.drafts == []
    assert skipped == [1, 2]


@pytest.mark.asyncio
async def test_re_extraction_replaces_untouched_drafts(db_session) -> None:
    service = ExtractedWorkflowService(db_session)
    first, _, _ = await service.extract("tenant-life-3", "doc-3", PAGES)

    again, report, _ = await service.extract("tenant-life-3", "doc-3", PAGES)

    assert len(again) == 2 and len(report.drafts) == 2
    assert not {w.workflow_id for w in first} & {w.workflow_id for w in again}


@pytest.mark.asyncio
async def test_unknown_fields_are_rejected(db_session) -> None:
    service = ExtractedWorkflowService(db_session)
    workflows, _, _ = await service.extract("tenant-life-4", "doc-4", PAGES)

    with pytest.raises(ValidationException, match="Unknown workflow fields"):
        await service.update("tenant-life-4", workflows[0].workflow_id, required_fields=["shoe_size"])
    with pytest.raises(ValidationException, match="Unknown workflow fields"):
        await service.create("tenant-life-4", "doc-4", name="Manual", required_fields=["shoe_size"])


@pytest.mark.asyncio
async def test_manual_workflows_start_as_drafts_and_survive_extraction(db_session) -> None:
    service = ExtractedWorkflowService(db_session)
    manual = await service.create(
        "tenant-life-5", "doc-5", name="Follow-up visit", description="Second visit for the same illness",
        steps=["Ask whether the child is better."], required_fields=["child_age"], source_pages=[1],
    )
    assert (manual.status, manual.origin) == ("draft", "manual")

    workflows, report, skipped = await service.extract("tenant-life-5", "doc-5", PAGES)

    assert manual.workflow_id in {w.workflow_id for w in workflows}
    assert skipped == [1]
    assert [d.source_pages for d in report.drafts] == [[2]]
