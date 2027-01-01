"""Add vision_json column to shot_reference_images for cached vision descriptions of reference images.

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "shot_reference_images" not in insp.get_table_names():
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("shot_reference_images")}
    if "vision_json" not in cols:
        op.add_column("shot_reference_images", sa.Column("vision_json", sa.Text(), nullable=True))


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "shot_reference_images" not in insp.get_table_names():
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("shot_reference_images")}
    if "vision_json" in cols:
        op.drop_column("shot_reference_images", "vision_json")
