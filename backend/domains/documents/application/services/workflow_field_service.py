"""Workflow fields per tenant: the built-in set, overridden or extended by the tenant.

Edits apply straight away: chat and the follow-up form read the current record.
Keys never change, which keeps saved chats and workflows readable.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import structlog
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.workflows.fields import DEFAULT_SPECS, FieldDefinition, FieldSpec
from backend.core.exceptions.base import ConflictException, NotFoundException
from backend.infrastructure.persistence.models import ExtractedWorkflowModel, WorkflowFieldModel

logger = structlog.get_logger(__name__)


async def load_specs(db: AsyncSession, tenant_id: str) -> dict[str, FieldSpec]:
    """Field records by key for a tenant: the tenant's rows over the built-in set."""
    specs = dict(DEFAULT_SPECS)
    rows = (
        await db.execute(
            select(WorkflowFieldModel.key, WorkflowFieldModel.definition).where(
                WorkflowFieldModel.tenant_id == tenant_id
            )
        )
    ).all()
    for key, definition in rows:
        try:
            specs[key] = FieldSpec(key=key, **definition)
        except (TypeError, ValidationError):
            logger.error("workflow_field_invalid", tenant_id=tenant_id, key=key)
    return specs


class WorkflowFieldService:
    def __init__(self, db: AsyncSession):
        self._db = db

    async def list(self, tenant_id: str) -> list[dict]:
        """Every field the tenant can use, with where it comes from and how many
        of the tenant's workflows require it."""
        rows = {
            row.key: row
            for row in (
                await self._db.scalars(select(WorkflowFieldModel).where(WorkflowFieldModel.tenant_id == tenant_id))
            ).all()
        }
        specs = await load_specs(self._db, tenant_id)
        counts = await self._workflow_counts(tenant_id)
        return [
            {
                **spec.model_dump(),
                "source": ("custom" if key not in DEFAULT_SPECS else "edited") if key in rows else "built_in",
                "workflow_count": counts.get(key, 0),
                "updated_at": rows[key].updated_at.isoformat() if key in rows else None,
            }
            for key, spec in specs.items()
        ]

    async def create(self, tenant_id: str, spec: FieldSpec, editor_id: str) -> FieldSpec:
        """Add a new field; its key must not exist yet (built-in or the tenant's)."""
        if spec.key in DEFAULT_SPECS or await self._row(tenant_id, spec.key) is not None:
            raise ConflictException(f"Field key {spec.key!r} already exists")
        now = datetime.now(timezone.utc)
        self._db.add(
            WorkflowFieldModel(
                field_id=str(uuid4()),
                tenant_id=tenant_id,
                key=spec.key,
                definition=FieldDefinition(**spec.model_dump(exclude={"key"})).model_dump(),
                updated_by=editor_id,
                created_at=now,
                updated_at=now,
            )
        )
        await self._db.flush()
        return spec

    async def update(self, tenant_id: str, key: str, definition: FieldDefinition, editor_id: str) -> FieldSpec:
        """Replace a field's definition; the key stays. Editing a built-in field
        creates the tenant's own version of it."""
        row = await self._row(tenant_id, key)
        now = datetime.now(timezone.utc)
        if row is None:
            if key not in DEFAULT_SPECS:
                raise NotFoundException(f"Workflow field {key!r} not found")
            row = WorkflowFieldModel(
                field_id=str(uuid4()), tenant_id=tenant_id, key=key, definition={}, created_at=now, updated_at=now
            )
            self._db.add(row)
        row.definition = definition.model_dump()
        row.updated_by = editor_id
        row.updated_at = now
        await self._db.flush()
        return FieldSpec(key=key, **row.definition)

    async def reset(self, tenant_id: str, key: str) -> None:
        """Drop the tenant's version of a built-in field, restoring the built-in one."""
        if key not in DEFAULT_SPECS:
            raise ConflictException("Only built-in fields can be reset")
        row = await self._row(tenant_id, key)
        if row is not None:
            await self._db.delete(row)
            await self._db.flush()

    async def _row(self, tenant_id: str, key: str) -> WorkflowFieldModel | None:
        return await self._db.scalar(
            select(WorkflowFieldModel).where(WorkflowFieldModel.tenant_id == tenant_id, WorkflowFieldModel.key == key)
        )

    async def _workflow_counts(self, tenant_id: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for fields in (
            await self._db.scalars(
                select(ExtractedWorkflowModel.required_fields).where(ExtractedWorkflowModel.tenant_id == tenant_id)
            )
        ).all():
            for key in set(fields or []):
                counts[key] = counts.get(key, 0) + 1
        return counts
