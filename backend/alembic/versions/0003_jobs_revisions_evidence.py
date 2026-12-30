"""Add shot_revisions, ai_jobs and model_capability_evidence tables.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if "shot_revisions" not in tables:
        op.create_table(
            "shot_revisions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("shot_id", sa.String(36), sa.ForeignKey("shots.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("revision_no", sa.Integer(), nullable=False),
            sa.Column("snapshot_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("change_reason", sa.String(200), nullable=False, server_default="manual_edit"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("shot_id", "revision_no", name="uq_shot_revision_no"),
        )
        op.create_index("ix_shot_revisions_shot_rev", "shot_revisions", ["shot_id", "revision_no"])

    if "ai_jobs" not in tables:
        op.create_table(
            "ai_jobs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("job_type", sa.String(40), nullable=False, server_default="storyboard_generate"),
            sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
            sa.Column("input_hash", sa.String(80), nullable=False, server_default=""),
            sa.Column("idempotency_key", sa.String(120), nullable=True),
            sa.Column("request_payload_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("result_json", sa.JSON(), nullable=True),
            sa.Column("error_code", sa.String(60), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("cancel_requested", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("project_id", "idempotency_key", name="uq_job_project_idempotency"),
        )
        op.create_index("ix_ai_jobs_project_status", "ai_jobs", ["project_id", "status"])

    if "model_capability_evidence" not in tables:
        op.create_table(
            "model_capability_evidence",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("model_version_id", sa.String(36), sa.ForeignKey("model_versions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("capability_key", sa.String(80), nullable=False),
            sa.Column("source_url", sa.String(800), nullable=False),
            sa.Column("source_type", sa.String(40), nullable=False, server_default="official_doc"),
            sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_evidence_model_key", "model_capability_evidence", ["model_version_id", "capability_key"])


def downgrade():
    op.drop_index("ix_evidence_model_key", table_name="model_capability_evidence")
    op.drop_table("model_capability_evidence")
    op.drop_index("ix_ai_jobs_project_status", table_name="ai_jobs")
    op.drop_table("ai_jobs")
    op.drop_index("ix_shot_revisions_shot_rev", table_name="shot_revisions")
    op.drop_table("shot_revisions")
