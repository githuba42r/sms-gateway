"""web_contacts + contact_changes (two-way contacts: web adds/edits/deletes queued for the phone; Task 58)

Revision ID: 0014
Revises: 0011

NOTE: written against the base that ends at 0011; the merge re-chains down_revision behind the other new migrations.
"""
from alembic import op
import sqlalchemy as sa

revision = '0014'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'web_contacts',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('device_id', sa.String(length=32), nullable=True),
        sa.Column('phone_key', sa.String(length=128), nullable=True),
        sa.Column('name_enc', sa.LargeBinary(), nullable=False),
        sa.Column('numbers_enc', sa.LargeBinary(), nullable=False),
        sa.Column('notes_enc', sa.LargeBinary(), nullable=True),
        sa.Column('number_blinds', sa.Text(), nullable=False),
        sa.Column('deleted', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('created_ts', sa.BigInteger(), nullable=False),
        sa.Column('updated_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_web_contacts_account', 'web_contacts', ['account_id'])
    op.create_index('ix_web_contacts_device', 'web_contacts', ['device_id'])
    op.create_table(
        'contact_changes',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('device_id', sa.String(length=32), nullable=False),
        sa.Column('web_contact_id', sa.String(length=32), nullable=True),
        sa.Column('contact_key', sa.String(length=128), nullable=True),
        sa.Column('op', sa.String(length=8), nullable=False),
        sa.Column('payload_enc', sa.LargeBinary(), nullable=True),
        sa.Column('state', sa.String(length=12), nullable=False),
        sa.Column('reason', sa.String(length=64), nullable=True),
        sa.Column('seq', sa.BigInteger(), nullable=False),
        sa.Column('offered_ts', sa.BigInteger(), nullable=True),
        sa.Column('created_ts', sa.BigInteger(), nullable=False),
        sa.Column('updated_ts', sa.BigInteger(), nullable=False),
        sa.Column('applied_ts', sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['web_contact_id'], ['web_contacts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_contact_changes_device', 'contact_changes', ['device_id', 'state'])
    op.create_index('ix_contact_changes_account', 'contact_changes', ['account_id'])
    op.create_index('ix_contact_changes_web', 'contact_changes', ['web_contact_id'])


def downgrade() -> None:
    op.drop_index('ix_contact_changes_web', table_name='contact_changes')
    op.drop_index('ix_contact_changes_account', table_name='contact_changes')
    op.drop_index('ix_contact_changes_device', table_name='contact_changes')
    op.drop_table('contact_changes')
    op.drop_index('ix_web_contacts_device', table_name='web_contacts')
    op.drop_index('ix_web_contacts_account', table_name='web_contacts')
    op.drop_table('web_contacts')
