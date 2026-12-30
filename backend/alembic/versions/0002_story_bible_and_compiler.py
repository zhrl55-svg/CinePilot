"""Add characters, scenes, shot links, model registry extras and compiled prompts.

Revision ID: 0002
Revises: 0001
"""
from datetime import datetime, timezone
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _has_table(insp, name: str) -> bool:
    return name in insp.get_table_names()


def _has_column(insp, table: str, column: str) -> bool:
    return any(c["name"] == column for c in insp.get_columns(table))


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    utc_now = datetime.now(timezone.utc)

    if not _has_table(insp, "characters"):
        op.create_table(
            "characters",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("appearance_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("wardrobe_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("locked_fields_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    if not _has_table(insp, "scenes"):
        op.create_table(
            "scenes",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("location", sa.String(200), nullable=False, server_default=""),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("environment_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("lighting_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("locked_fields_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    insp = sa.inspect(bind)
    if not _has_column(insp, "shots", "scene_id"):
        with op.batch_alter_table("shots") as batch:
            batch.add_column(sa.Column("scene_id", sa.String(36), nullable=True))
            batch.create_foreign_key("fk_shots_scene_id_scenes", "scenes", ["scene_id"], ["id"], ondelete="SET NULL")
    if not _has_column(insp, "shots", "created_at"):
        with op.batch_alter_table("shots") as batch:
            batch.add_column(sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
        op.execute(sa.text("UPDATE shots SET created_at = :ts WHERE created_at IS NULL").bindparams(ts=utc_now))
        with op.batch_alter_table("shots") as batch:
            batch.alter_column("created_at", existing_type=sa.DateTime(timezone=True), nullable=False)
    if not _has_column(insp, "shots", "updated_at"):
        with op.batch_alter_table("shots") as batch:
            batch.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
        op.execute(sa.text("UPDATE shots SET updated_at = :ts WHERE updated_at IS NULL").bindparams(ts=utc_now))
        with op.batch_alter_table("shots") as batch:
            batch.alter_column("updated_at", existing_type=sa.DateTime(timezone=True), nullable=False)

    existing_indexes = {idx["name"] for idx in sa.inspect(bind).get_indexes("shots")}
    if "ix_shots_project_order" not in existing_indexes:
        op.create_index("ix_shots_project_order", "shots", ["project_id", "order_index"])

    if not _has_table(insp, "shot_characters"):
        op.create_table(
            "shot_characters",
            sa.Column("shot_id", sa.String(36), sa.ForeignKey("shots.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("character_id", sa.String(36), sa.ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("role_note", sa.Text(), nullable=False, server_default=""),
        )

    insp = sa.inspect(bind)
    mv_cols = {c["name"] for c in insp.get_columns("model_versions")}
    added_mv_cols = False
    for col in [
        sa.Column("support_level", sa.String(30), nullable=False, server_default="prompt_export"),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("documentation_url", sa.String(500), nullable=True),
        sa.Column("constraints_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    ]:
        if col.name not in mv_cols:
            with op.batch_alter_table("model_versions") as batch:
                batch.add_column(col)
            added_mv_cols = True
    insp = sa.inspect(bind)
    if "updated_at" in {c["name"] for c in insp.get_columns("model_versions")}:
        op.execute(sa.text("UPDATE model_versions SET updated_at = COALESCE(updated_at, :ts)").bindparams(ts=utc_now))
        with op.batch_alter_table("model_versions") as batch:
            batch.alter_column("updated_at", existing_type=sa.DateTime(timezone=True), nullable=False)
    insp = sa.inspect(bind)
    mv_cols = {c["name"] for c in insp.get_columns("model_versions")}
    if "capability_json" not in mv_cols and "capabilities" in mv_cols:
        with op.batch_alter_table("model_versions") as batch:
            batch.alter_column("capabilities", new_column_name="capability_json", existing_type=sa.JSON(), nullable=False)

    if not _has_table(insp, "compiled_prompts"):
        op.create_table(
            "compiled_prompts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("shot_id", sa.String(36), sa.ForeignKey("shots.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("model_version_id", sa.String(36), sa.ForeignKey("model_versions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("template_version", sa.String(20), nullable=False, server_default="v1"),
            sa.Column("shot_snapshot_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("positive_prompt", sa.Text(), nullable=False),
            sa.Column("negative_prompt", sa.Text(), nullable=True),
            sa.Column("required_assets_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("suggested_parameters_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("warnings_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_compiled_shot_created", "compiled_prompts", ["shot_id", "created_at"])


def downgrade():
    op.drop_index("ix_compiled_shot_created", table_name="compiled_prompts")
    op.drop_table("compiled_prompts")
    with op.batch_alter_table("model_versions") as batch:
        for col in ["support_level", "verified_at", "documentation_url", "constraints_json", "updated_at"]:
            try:
                batch.drop_column(col)
            except Exception:
                pass
    op.drop_table("shot_characters")
    with op.batch_alter_table("shots") as batch:
        for col in ["scene_id", "created_at", "updated_at"]:
            try:
                batch.drop_column(col)
            except Exception:
                pass
    op.drop_table("scenes")
    op.drop_table("characters")
