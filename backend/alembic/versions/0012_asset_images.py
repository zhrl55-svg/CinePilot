"""Persist character and scene concept images."""
import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    if "asset_images" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "asset_images",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asset_type", sa.String(20), nullable=False),
        sa.Column("asset_id", sa.String(36), nullable=False),
        sa.Column("original_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("stored_path", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.String(40), nullable=False, server_default="image/png"),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_confirmed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_asset_images_project_id", "asset_images", ["project_id"])
    op.create_index("ix_asset_images_asset_type", "asset_images", ["asset_type"])
    op.create_index("ix_asset_images_asset_id", "asset_images", ["asset_id"])


def downgrade():
    op.drop_index("ix_asset_images_asset_id", table_name="asset_images")
    op.drop_index("ix_asset_images_asset_type", table_name="asset_images")
    op.drop_index("ix_asset_images_project_id", table_name="asset_images")
    op.drop_table("asset_images")
