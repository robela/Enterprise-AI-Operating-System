"""Persistence and review of document workflows (extracted, edited or hand-written).

Review rules:
- Re-extraction replaces only untouched extracted drafts. Approved, rejected, edited
  and manual workflows are kept, and their pages are skipped so reviewed work is
  never duplicated.
- Any edit sends a workflow back to draft: an approval covers the version reviewed.
- Required fields must be known workflow fields when saved and when approved.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.graph.workflow_extraction import ExtractionReport, WorkflowDraft, extract_workflow_report
from backend.core.exceptions.base import NotFoundException, ValidationException
from backend.domains.documents.application.services.workflow_field_service import load_specs
from backend.infrastructure.persistence.models import ExtractedWorkflowModel


class ExtractedWorkflowService:
    def __init__(self, db: AsyncSession):
        self._db = db

    async def extract(
        self, tenant_id: str, document_id: str, pages: list[str]
    ) -> tuple[list[ExtractedWorkflowModel], ExtractionReport, list[int]]:
        """Replace untouched drafts with a fresh extraction.

        Returns all the document's workflows, the extraction report and the pages
        skipped because they hold reviewed or edited work.
        """
        existing = await self.list(tenant_id, document_id)
        replaceable = [w for w in existing if w.status == "draft" and (w.origin or "extracted") == "extracted"]
        kept_pages = sorted({page for w in existing if w not in replaceable for page in (w.source_pages or [])})
        report = extract_workflow_report(pages, skip_pages=set(kept_pages))
        # Nothing is deleted until extraction has finished.
        for workflow in replaceable:
            await self._db.delete(workflow)
        await self._db.flush()
        self._db.add_all(self._records(tenant_id, document_id, report.drafts))
        await self._db.flush()
        skipped = [page for page in kept_pages if 1 <= page <= len(pages) and pages[page - 1].strip()]
        return await self.list(tenant_id, document_id), report, skipped

    async def replace_drafts(
        self, tenant_id: str, document_id: str, drafts: list[WorkflowDraft]
    ) -> list[ExtractedWorkflowModel]:
        """Replace untouched extracted drafts with ``drafts`` (used after upload)."""
        existing = await self.list(tenant_id, document_id)
        kept_pages = {
            page
            for w in existing
            if not (w.status == "draft" and (w.origin or "extracted") == "extracted")
            for page in (w.source_pages or [])
        }
        for workflow in existing:
            if workflow.status == "draft" and (workflow.origin or "extracted") == "extracted":
                await self._db.delete(workflow)
        records = self._records(
            tenant_id, document_id, [d for d in drafts if not set(d.source_pages) & kept_pages]
        )
        self._db.add_all(records)
        await self._db.flush()
        return records

    async def create(
        self,
        tenant_id: str,
        document_id: str,
        *,
        name: str,
        description: str = "",
        steps: list[str] | None = None,
        required_fields: list[str] | None = None,
        source_pages: list[int] | None = None,
    ) -> ExtractedWorkflowModel:
        """A hand-written workflow; it starts as a draft for review."""
        fields = _clean(required_fields or [])
        await self._check_fields(tenant_id, fields)
        now = datetime.now(timezone.utc)
        steps = _clean(steps or [])
        workflow = ExtractedWorkflowModel(
            workflow_id=str(uuid4()), tenant_id=tenant_id, document_id=document_id,
            name=name.strip(), description=description.strip(), workflow_type="assessment",
            steps=steps, required_fields=fields, source_pages=sorted(set(source_pages or [])),
            source_excerpt=" ".join(steps)[:1500], confidence="manual", origin="manual",
            status="draft", created_at=now, updated_at=now,
        )
        self._db.add(workflow)
        await self._db.flush()
        return workflow

    async def list(self, tenant_id: str, document_id: str) -> list[ExtractedWorkflowModel]:
        result = await self._db.execute(
            select(ExtractedWorkflowModel).where(
                ExtractedWorkflowModel.tenant_id == tenant_id,
                ExtractedWorkflowModel.document_id == document_id,
            ).order_by(ExtractedWorkflowModel.created_at)
        )
        return list(result.scalars().all())

    async def get(self, tenant_id: str, workflow_id: str) -> ExtractedWorkflowModel:
        workflow = await self._db.scalar(
            select(ExtractedWorkflowModel).where(
                ExtractedWorkflowModel.tenant_id == tenant_id,
                ExtractedWorkflowModel.workflow_id == workflow_id,
            )
        )
        if not workflow:
            raise NotFoundException(f"Extracted workflow {workflow_id!r} not found")
        return workflow

    async def update(
        self, tenant_id: str, workflow_id: str, *, name: str | None = None,
        steps: list[str] | None = None, required_fields: list[str] | None = None,
        description: str | None = None, source_pages: list[int] | None = None,
    ) -> ExtractedWorkflowModel:
        workflow = await self.get(tenant_id, workflow_id)
        if required_fields is not None:
            fields = _clean(required_fields)
            await self._check_fields(tenant_id, fields)
            workflow.required_fields = fields
        if name is not None:
            workflow.name = name.strip()
        if description is not None:
            workflow.description = description.strip()
        if steps is not None:
            workflow.steps = _clean(steps)
        if source_pages is not None:
            workflow.source_pages = sorted(set(source_pages))
        if workflow.origin == "extracted":
            # Admin edits survive re-extraction from now on.
            workflow.origin = "edited"
        # Editing invalidates an approval or rejection: the new version needs review.
        workflow.status = "draft"
        workflow.reviewed_by = None
        workflow.reviewed_at = None
        workflow.updated_at = datetime.now(timezone.utc)
        await self._db.flush()
        return workflow

    async def set_status(
        self, tenant_id: str, workflow_id: str, status: str, reviewer_id: str
    ) -> ExtractedWorkflowModel:
        workflow = await self.get(tenant_id, workflow_id)
        if status == "approved":
            if not (workflow.name or "").strip():
                raise ValidationException("A workflow needs a name before approval")
            await self._check_fields(tenant_id, workflow.required_fields or [])
        workflow.status = status
        workflow.reviewed_by = reviewer_id
        workflow.reviewed_at = datetime.now(timezone.utc)
        workflow.updated_at = workflow.reviewed_at
        await self._db.flush()
        return workflow

    async def _check_fields(self, tenant_id: str, fields: list[str]) -> None:
        specs = await load_specs(self._db, tenant_id)
        unknown = [field for field in fields if field not in specs]
        if unknown:
            raise ValidationException(
                f"Unknown workflow fields: {unknown}. Add them under Workflow fields first."
            )

    @staticmethod
    def _records(
        tenant_id: str, document_id: str, drafts: list[WorkflowDraft]
    ) -> list[ExtractedWorkflowModel]:
        now = datetime.now(timezone.utc)
        return [
            ExtractedWorkflowModel(
                workflow_id=str(uuid4()), tenant_id=tenant_id, document_id=document_id,
                name=draft.name, description="", workflow_type=draft.workflow_type, steps=draft.steps,
                required_fields=draft.required_fields, source_pages=draft.source_pages,
                source_excerpt=draft.source_excerpt, confidence=draft.confidence, origin="extracted",
                status="draft", created_at=now, updated_at=now,
            )
            for draft in drafts
        ]


def _clean(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value.strip() for value in values if value and value.strip()))
