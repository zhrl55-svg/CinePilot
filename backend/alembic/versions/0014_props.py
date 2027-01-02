"""Add visual props and their shot associations."""
import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "props" not in tables:
        op.create_table(
            "props",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("asset_code", sa.String(20), nullable=False),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("category", sa.String(40), nullable=False, server_default="prop"),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("design_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("locked_fields_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("project_id", "asset_code", name="uq_props_project_asset_code"),
        )
        op.create_index("ix_props_project_id", "props", ["project_id"])
    if "shot_props" not in tables:
        op.create_table(
            "shot_props",
            sa.Column("shot_id", sa.String(36), sa.ForeignKey("shots.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("prop_id", sa.String(36), sa.ForeignKey("props.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("role_note", sa.Text(), nullable=False, server_default=""),
        )


def downgrade():
    op.drop_table("shot_props")
    op.drop_index("ix_props_project_id", table_name="props")
    op.drop_table("props")
