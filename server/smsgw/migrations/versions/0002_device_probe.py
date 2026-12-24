"""device liveness probe tracking

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('devices', sa.Column('probe_sent_ts', sa.BigInteger(), nullable=True))
    op.add_column('devices', sa.Column('offline_notified', sa.Boolean(), server_default=sa.false(),
                                       nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('devices') as batch:  # portable (SQLite) column drop
        batch.drop_column('offline_notified')
        batch.drop_column('probe_sent_ts')
