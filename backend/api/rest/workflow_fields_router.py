"""Workflow fields: the details workflows can require, managed per tenant."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.workflows.fields import FieldDefinition, FieldSpec
from backend.core.database.session import get_db
from backend.core.security.oauth2 import CurrentUser, get_current_user
from backend.domains.documents.application.services.workflow_field_service import WorkflowFieldService

router = APIRouter(prefix="/workflow-fields", tags=["workflow-fields"])


def _require_tenant_admin(current_user: CurrentUser) -> None:
    if not ({"admin", "tenant_admin"} & set(current_user.roles or [])):
        raise HTTPException(status_code=403, detail="Tenant administrator access is required")


@router.get("")
async def list_workflow_fields(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Built-in fields (or the tenant's edited version) plus the tenant's own fields."""
    return {"items": await WorkflowFieldService(db).list(current_user.tenant_id)}


@router.post("", status_code=201)
async def create_workflow_field(
    body: FieldSpec,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    _require_tenant_admin(current_user)
    spec = await WorkflowFieldService(db).create(current_user.tenant_id, body, current_user.user_id)
    return spec.model_dump()


@router.put("/{key}")
async def update_workflow_field(
    key: str,
    body: FieldDefinition,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Replace a field's definition. The key never changes."""
    _require_tenant_admin(current_user)
    spec = await WorkflowFieldService(db).update(current_user.tenant_id, key, body, current_user.user_id)
    return spec.model_dump()


@router.delete("/{key}", status_code=204)
async def reset_workflow_field(
    key: str,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Restore a built-in field to its built-in definition."""
    _require_tenant_admin(current_user)
    await WorkflowFieldService(db).reset(current_user.tenant_id, key)
