"""Workflow fields per tenant; workflow description and origin.

Revision ID: 0003_workflow_fields
Revises: 0002_request_traces
Create Date: 2026-12-14

Additive only. Existing workflows become origin "extracted" (approved and rejected
ones are kept by re-extraction anyway) with an empty description. Databases built by
create_all already have these; each step is skipped when it exists.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_workflow_fields"
down_revision: str | None = "0002_request_traces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_COLUMNS = (
    sa.Column("description", sa.Text(), nullable=False, server_default=""),
    sa.Column("origin", sa.String(20), nullable=False, server_default="extracted"),
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {column["name"] for column in inspector.get_columns("extracted_workflows")}
    missing = [column for column in _NEW_COLUMNS if column.name not in existing]
    if missing:
        # Batch mode so SQLite (tests, local) can alter the table too.
        with op.batch_alter_table("extracted_workflows") as batch:
            for column in missing:
                batch.add_column(column)
        with op.batch_alter_table("extracted_workflows") as batch:
            for column in missing:
                batch.alter_column(column.name, server_default=None)

    if not inspector.has_table("workflow_fields"):
        op.create_table(
            "workflow_fields",
            sa.Column("field_id", sa.String(36), primary_key=True),
            sa.Column("tenant_id", sa.String(36), nullable=False),
            sa.Column("key", sa.String(64), nullable=False),
            sa.Column("definition", sa.JSON(), nullable=False),
            sa.Column("updated_by", sa.String(36), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "key", name="uq_workflow_fields_tenant_key"),
        )
        op.create_index("ix_workflow_fields_tenant_id", "workflow_fields", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("workflow_fields")
    with op.batch_alter_table("extracted_workflows") as batch:
        batch.drop_column("origin")
        batch.drop_column("description")
