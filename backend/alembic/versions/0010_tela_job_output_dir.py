"""Add output_dir column to tela_jobs for the user-chosen video output folder.

Revision ID: 0010
Revises: 0009
"""
import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "tela_jobs" not in insp.get_table_names():
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("tela_jobs")}
    if "output_dir" not in cols:
        op.add_column("tela_jobs", sa.Column("output_dir", sa.String(length=500), nullable=True))


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "tela_jobs" not in insp.get_table_names():
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("tela_jobs")}
    if "output_dir" in cols:
        op.drop_column("tela_jobs", "output_dir")
