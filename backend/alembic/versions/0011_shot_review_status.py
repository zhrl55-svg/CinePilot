"""Add per-shot review status and notes."""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("shots")}
    if "review_status" not in cols:
        op.add_column("shots", sa.Column("review_status", sa.String(20), nullable=False, server_default="pending"))
    if "review_note" not in cols:
        op.add_column("shots", sa.Column("review_note", sa.Text(), nullable=False, server_default=""))


def downgrade():
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("shots")}
    if "review_note" in cols:
        op.drop_column("shots", "review_note")
    if "review_status" in cols:
        op.drop_column("shots", "review_status")
