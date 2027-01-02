"""Persist the adopted video for each shot."""
import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("shots")}
    for name, size in (("selected_video_source", 20), ("selected_video_job_id", 36), ("selected_video_filename", 255)):
        if name not in existing:
            op.add_column("shots", sa.Column(name, sa.String(size), nullable=True))


def downgrade():
    with op.batch_alter_table("shots") as batch:
        for name in ("selected_video_filename", "selected_video_job_id", "selected_video_source"):
            batch.drop_column(name)
