"""mms_attachments: MMS receive and send (docs/superpowers/specs/2026-12-25-mms-design.md, there numbered 0013)

jobs/messages gain kind (sms|mms), an encrypted subject and a blind index of the MMSC Message-ID; messages also gain the
encrypted group participants and a pending-parts counter. devices.caps / sims.mms_max_bytes carry what the phone reports
in its heartbeat. attachments (one row per use) and attachment_blobs (ciphertext) are new; both cascade with the account,
attachment rows also with their job, message and device. A deleted MMS job's tombstone keeps the Message-ID blind index.

Revision ID: 0015
Revises: 0014 (written against 0011, re-chained onto 0014 at the merge)
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import LONGBLOB

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('jobs') as b:
        b.add_column(sa.Column('kind', sa.String(length=8), nullable=False, server_default='sms'))
        b.add_column(sa.Column('subject_enc', sa.LargeBinary(), nullable=True))
        b.add_column(sa.Column('mms_message_id_blind', sa.String(length=64), nullable=True))
    with op.batch_alter_table('messages') as b:
        b.add_column(sa.Column('kind', sa.String(length=8), nullable=False, server_default='sms'))
        b.add_column(sa.Column('subject_enc', sa.LargeBinary(), nullable=True))
        b.add_column(sa.Column('participants_enc', sa.LargeBinary(), nullable=True))
        b.add_column(sa.Column('mms_message_id_blind', sa.String(length=64), nullable=True))
        b.add_column(sa.Column('parts_pending', sa.Integer(), nullable=False, server_default='0'))
    op.create_index('ix_messages_device_mmsid', 'messages', ['device_id', 'mms_message_id_blind'])
    with op.batch_alter_table('devices') as b:
        b.add_column(sa.Column('caps', sa.String(length=255), nullable=True))
    with op.batch_alter_table('sims') as b:
        b.add_column(sa.Column('mms_max_bytes', sa.Integer(), nullable=True))
    with op.batch_alter_table('message_tombstones') as b:
        b.add_column(sa.Column('mms_message_id_blind', sa.String(length=64), nullable=True))

    op.create_table(
        'attachment_blobs',
        sa.Column('blob_id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('data', sa.LargeBinary().with_variant(LONGBLOB(), 'mysql'), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=False),
        sa.Column('created_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('blob_id'),
    )
    op.create_index('ix_attachment_blobs_account', 'attachment_blobs', ['account_id'])
    op.create_table(
        'attachments',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('job_id', sa.String(length=32), nullable=True),
        sa.Column('message_id', sa.String(length=32), nullable=True),
        sa.Column('device_id', sa.String(length=32), nullable=True),
        sa.Column('ordinal', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('role', sa.String(length=8), nullable=False, server_default='content'),
        sa.Column('thumb_of', sa.String(length=32), nullable=True),
        sa.Column('content_type', sa.String(length=100), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=False),
        sa.Column('name_enc', sa.LargeBinary(), nullable=True),
        sa.Column('digest_enc', sa.LargeBinary(), nullable=True),
        sa.Column('blob_id', sa.String(length=32), nullable=True),
        sa.Column('state', sa.String(length=8), nullable=False),
        sa.Column('created_ts', sa.BigInteger(), nullable=False),
        sa.Column('expires_ts', sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['message_id'], ['messages.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_attachments_account_state', 'attachments', ['account_id', 'state'])
    op.create_index('ix_attachments_job', 'attachments', ['job_id'])
    op.create_index('ix_attachments_message', 'attachments', ['message_id', 'ordinal'])
    op.create_index('ix_attachments_blob', 'attachments', ['blob_id'])
    op.create_index('ix_attachments_thumb', 'attachments', ['thumb_of'])


def downgrade() -> None:
    for ix in ('ix_attachments_thumb', 'ix_attachments_blob', 'ix_attachments_message', 'ix_attachments_job',
               'ix_attachments_account_state'):
        op.drop_index(ix, table_name='attachments')
    op.drop_table('attachments')
    op.drop_index('ix_attachment_blobs_account', table_name='attachment_blobs')
    op.drop_table('attachment_blobs')
    with op.batch_alter_table('message_tombstones') as b:
        b.drop_column('mms_message_id_blind')
    with op.batch_alter_table('sims') as b:
        b.drop_column('mms_max_bytes')
    with op.batch_alter_table('devices') as b:
        b.drop_column('caps')
    op.drop_index('ix_messages_device_mmsid', table_name='messages')
    with op.batch_alter_table('messages') as b:
        for c in ('parts_pending', 'mms_message_id_blind', 'participants_enc', 'subject_enc', 'kind'):
            b.drop_column(c)
    with op.batch_alter_table('jobs') as b:
        for c in ('mms_message_id_blind', 'subject_enc', 'kind'):
            b.drop_column(c)
