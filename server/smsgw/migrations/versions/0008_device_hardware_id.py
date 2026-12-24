"""devices.hardware_id + UNIQUE(account_id, hardware_id) (duplicate-free pairing; Task 45)

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('devices') as b:
        b.add_column(sa.Column('hardware_id', sa.String(length=64), nullable=True))
        b.create_unique_constraint('uq_devices_account_hardware', ['account_id', 'hardware_id'])


def downgrade() -> None:
    with op.batch_alter_table('devices') as b:
        b.drop_constraint('uq_devices_account_hardware', type_='unique')
        b.drop_column('hardware_id')
