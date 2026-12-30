"""Add comfy_workflow_templates and comfy_jobs tables for local ComfyUI integration (F012).

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if "comfy_workflow_templates" not in tables:
        op.create_table(
            "comfy_workflow_templates",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("model_family", sa.String(60), nullable=False, server_default="custom"),
            sa.Column("source_format", sa.String(20), nullable=False, server_default="api"),
            sa.Column("workflow_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("slot_mapping", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("cloud_risk_nodes", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("is_preset", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "comfy_jobs" not in tables:
        op.create_table(
            "comfy_jobs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("shot_id", sa.String(36), sa.ForeignKey("shots.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("template_id", sa.String(36), sa.ForeignKey("comfy_workflow_templates.id", ondelete="SET NULL"), nullable=True),
            sa.Column("prompt_id", sa.String(80), nullable=True, index=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
            sa.Column("submitted_workflow", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("compiled_prompt_text", sa.Text(), nullable=False, server_default=""),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("result_files", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_comfy_jobs_project_status", "comfy_jobs", ["project_id", "status"])


def downgrade():
    op.drop_index("ix_comfy_jobs_project_status", table_name="comfy_jobs")
    op.drop_table("comfy_jobs")
    op.drop_table("comfy_workflow_templates")
