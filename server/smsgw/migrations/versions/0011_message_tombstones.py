"""message_tombstones: dedupe keys of messages deleted from the gateway (Task 55)

No content is kept: the phone's own message key, or (for a deleted gateway-sent job) the recipient blind index, a keyed
body hash and the time. Rows cascade with their device and account.

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'message_tombstones',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('device_id', sa.String(length=32), nullable=False),
        sa.Column('kind', sa.String(length=8), nullable=False),
        sa.Column('device_msg_id', sa.String(length=128), nullable=True),
        sa.Column('address_blind', sa.String(length=64), nullable=True),
        sa.Column('body_blind', sa.String(length=64), nullable=True),
        sa.Column('ts_ms', sa.BigInteger(), nullable=True),
        sa.Column('deleted_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('device_id', 'device_msg_id', name='uq_tombstones_device_msg'),
    )
    op.create_index('ix_tombstones_job', 'message_tombstones', ['device_id', 'address_blind'])
    op.create_index('ix_tombstones_account', 'message_tombstones', ['account_id'])


def downgrade() -> None:
    op.drop_index('ix_tombstones_account', table_name='message_tombstones')
    op.drop_index('ix_tombstones_job', table_name='message_tombstones')
    op.drop_table('message_tombstones')
