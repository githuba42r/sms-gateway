"""account email, account_tokens, outbox

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('accounts', sa.Column('email', sa.String(length=254), nullable=True))
    op.add_column('accounts', sa.Column('email_norm', sa.String(length=254), nullable=True))
    op.add_column('accounts', sa.Column('email_verified', sa.Boolean(), server_default=sa.false(),
                                        nullable=False))
    # a plain unique index: NULLs never collide on SQLite, PostgreSQL or MariaDB
    op.create_index('uq_accounts_email_norm', 'accounts', ['email_norm'], unique=True)
    op.create_table(
        'account_tokens',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('expires_ts', sa.BigInteger(), nullable=False),
        sa.Column('used_ts', sa.BigInteger(), nullable=True),
        sa.Column('meta', sa.Text(), nullable=True),
        sa.Column('created_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index('ix_account_tokens_acct_kind', 'account_tokens', ['account_id', 'kind'])
    op.create_table(
        'outbox',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('payload_enc', sa.LargeBinary(), nullable=False),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('next_attempt_ts', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
        sa.Column('created_ts', sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_outbox_due', 'outbox', ['status', 'next_attempt_ts'])


def downgrade() -> None:
    op.drop_index('ix_outbox_due', table_name='outbox')
    op.drop_table('outbox')
    op.drop_index('ix_account_tokens_acct_kind', table_name='account_tokens')
    op.drop_table('account_tokens')
    op.drop_index('uq_accounts_email_norm', table_name='accounts')
    with op.batch_alter_table('accounts') as batch:  # portable (SQLite) column drop
        batch.drop_column('email_verified')
        batch.drop_column('email_norm')
        batch.drop_column('email')
