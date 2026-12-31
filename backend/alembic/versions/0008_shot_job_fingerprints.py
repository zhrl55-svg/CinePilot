"""Add shot_fingerprint column to tela_jobs and comfy_jobs to detect stale generated videos.

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for table in ("tela_jobs", "comfy_jobs"):
        if table not in insp.get_table_names():
            continue
        cols = {c["name"] for c in sa.inspect(bind).get_columns(table)}
        if "shot_fingerprint" not in cols:
            op.add_column(table, sa.Column("shot_fingerprint", sa.String(64), nullable=True))


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for table in ("tela_jobs", "comfy_jobs"):
        if table not in insp.get_table_names():
            continue
        cols = {c["name"] for c in sa.inspect(bind).get_columns(table)}
        if "shot_fingerprint" in cols:
            op.drop_column(table, "shot_fingerprint")
