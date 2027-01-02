"""Track local ComfyUI character and scene image generation jobs."""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    if "asset_image_generation_jobs" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "asset_image_generation_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asset_type", sa.String(20), nullable=False),
        sa.Column("asset_id", sa.String(36), nullable=False),
        sa.Column("prompt_id", sa.String(80), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False, server_default="768"),
        sa.Column("height", sa.Integer(), nullable=False, server_default="1024"),
        sa.Column("seed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("result_image_id", sa.String(36), sa.ForeignKey("asset_images.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_asset_image_generation_jobs_project_id", "asset_image_generation_jobs", ["project_id"])
    op.create_index("ix_asset_image_generation_jobs_asset_id", "asset_image_generation_jobs", ["asset_id"])
    op.create_index("ix_asset_image_generation_jobs_prompt_id", "asset_image_generation_jobs", ["prompt_id"])


def downgrade():
    op.drop_index("ix_asset_image_generation_jobs_prompt_id", table_name="asset_image_generation_jobs")
    op.drop_index("ix_asset_image_generation_jobs_asset_id", table_name="asset_image_generation_jobs")
    op.drop_index("ix_asset_image_generation_jobs_project_id", table_name="asset_image_generation_jobs")
    op.drop_table("asset_image_generation_jobs")
