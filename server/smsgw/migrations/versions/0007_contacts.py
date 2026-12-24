"""contacts + contact_syncs (synced phone contacts, encrypted at rest; Task 41)

Revision ID: 0007
Revises: 0006
"""
from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'contacts',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('device_id', sa.String(length=32), nullable=False),
        sa.Column('source_id', sa.String(length=128), nullable=False),
        sa.Column('sync_id', sa.String(length=64), nullable=False),
        sa.Column('name_enc', sa.LargeBinary(), nullable=False),
        sa.Column('numbers_enc', sa.LargeBinary(), nullable=False),
        sa.Column('number_blinds', sa.Text(), nullable=False),
        sa.Column('updated_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('device_id', 'source_id', name='uq_contacts_device_source'),
    )
    op.create_index('ix_contacts_account', 'contacts', ['account_id'])
    op.create_index('ix_contacts_device_sync', 'contacts', ['device_id', 'sync_id'])
    op.create_table(
        'contact_syncs',
        sa.Column('device_id', sa.String(length=32), nullable=False),
        sa.Column('sync_id', sa.String(length=64), nullable=False),
        sa.Column('started_ts', sa.BigInteger(), nullable=False),
        sa.Column('updated_ts', sa.BigInteger(), nullable=False),
        sa.Column('last_complete_ts', sa.BigInteger(), nullable=True),
        sa.Column('count', sa.Integer(), server_default='0', nullable=False),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('device_id'),
    )


def downgrade() -> None:
    op.drop_table('contact_syncs')
    op.drop_index('ix_contacts_device_sync', table_name='contacts')
    op.drop_index('ix_contacts_account', table_name='contacts')
    op.drop_table('contacts')
