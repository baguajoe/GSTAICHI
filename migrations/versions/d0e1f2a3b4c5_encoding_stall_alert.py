"""Remember when the admin was told a video has waited over an hour for the worker

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-12-03 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd0e1f2a3b4c5'
down_revision = 'c9d0e1f2a3b4'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('encoding_job', schema=None) as batch_op:
        batch_op.add_column(sa.Column('stall_alerted_at', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('encoding_job', schema=None) as batch_op:
        batch_op.drop_column('stall_alerted_at')
