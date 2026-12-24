"""account TOTP two-factor state

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('accounts', sa.Column('totp_secret_enc', sa.LargeBinary(), nullable=True))
    op.add_column('accounts', sa.Column('totp_enabled', sa.Boolean(), server_default=sa.false(),
                                        nullable=False))
    op.add_column('accounts', sa.Column('totp_last_step', sa.BigInteger(), nullable=True))
    op.add_column('accounts', sa.Column('recovery_hashes', sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('accounts') as batch:  # portable (SQLite) column drop
        batch.drop_column('recovery_hashes')
        batch.drop_column('totp_last_step')
        batch.drop_column('totp_enabled')
        batch.drop_column('totp_secret_enc')
