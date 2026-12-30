"""Add user_feedback table for in-app trial feedback collection (T506).

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "user_feedback" not in insp.get_table_names():
        op.create_table(
            "user_feedback",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True),
            sa.Column("page_area", sa.String(60), nullable=False, server_default="general"),
            sa.Column("category", sa.String(40), nullable=False, server_default="experience"),
            sa.Column("rating", sa.Integer(), nullable=True),
            sa.Column("title", sa.String(120), nullable=False, server_default=""),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("contact", sa.String(120), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade():
    op.drop_table("user_feedback")
