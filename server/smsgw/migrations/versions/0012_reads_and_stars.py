"""conversation_reads and message_stars (Task 56)

Read markers (per account and conversation blind index) and starred entries. No content is kept. Both cascade with the
account; stars also with their device.

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'conversation_reads',
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('conv_blind', sa.String(length=64), nullable=False),
        sa.Column('read_up_to_ts', sa.BigInteger(), nullable=False),
        sa.Column('updated_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('account_id', 'conv_blind'),
    )
    op.create_table(
        'message_stars',
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('entry_id', sa.String(length=32), nullable=False),
        sa.Column('device_id', sa.String(length=32), nullable=False),
        sa.Column('starred_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('account_id', 'entry_id'),
    )
    op.create_index('ix_stars_device', 'message_stars', ['device_id'])


def downgrade() -> None:
    op.drop_index('ix_stars_device', table_name='message_stars')
    op.drop_table('message_stars')
    op.drop_table('conversation_reads')
