"""Record WSL heat advancement

Revision ID: f6bdf54dc49a
Revises: 9bd534a4f694
Create Date: 2026-12-28 20:05:06.682236

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "f6bdf54dc49a"
down_revision = "9bd534a4f694"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("heat_result", schema=None) as batch_op:
        batch_op.add_column(sa.Column("advanced", sa.Boolean(), nullable=True))


def downgrade():
    with op.batch_alter_table("heat_result", schema=None) as batch_op:
        batch_op.drop_column("advanced")
