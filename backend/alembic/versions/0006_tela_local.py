"""Add tela_jobs table for local tela (MiniMax-H3) generation integration.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if "tela_jobs" not in tables:
        op.create_table(
            "tela_jobs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("shot_id", sa.String(36), sa.ForeignKey("shots.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("mode", sa.String(20), nullable=False, server_default="t2va"),
            sa.Column("remote_video_id", sa.String(80), nullable=True, index=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
            sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("compiled_prompt_text", sa.Text(), nullable=False, server_default=""),
            sa.Column("request_payload", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("result_files", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_tela_jobs_project_status", "tela_jobs", ["project_id", "status"])


def downgrade():
    op.drop_index("ix_tela_jobs_project_status", table_name="tela_jobs")
    op.drop_table("tela_jobs")
