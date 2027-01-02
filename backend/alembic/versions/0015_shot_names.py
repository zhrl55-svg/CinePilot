"""Add independent, editable shot names and label existing shots."""
import re

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("shots")}
    if "name" not in columns:
        op.add_column("shots", sa.Column("name", sa.String(80), nullable=False, server_default=""))
    shots = sa.table("shots", sa.column("id", sa.String), sa.column("name", sa.String), sa.column("action", sa.Text))
    connection = op.get_bind()
    for row in connection.execute(sa.select(shots.c.id, shots.c.action).where(shots.c.name == "")).all():
        first = re.split(r"[，。；、：,.!?！？;:\n\r]", (row.action or "").strip(), maxsplit=1)[0].strip()
        connection.execute(shots.update().where(shots.c.id == row.id).values(name=first[:16] or "镜头"))


def downgrade():
    with op.batch_alter_table("shots") as batch:
        batch.drop_column("name")
