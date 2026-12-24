"""accounts.activated_ts; rejected accounts that were in use become disabled

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

_USED = " OR ".join(
    f"EXISTS (SELECT 1 FROM {t} WHERE {t}.account_id = accounts.id)"
    for t in ("devices", "jobs", "messages", "webhooks", "api_tokens"))


def upgrade() -> None:
    op.add_column('accounts', sa.Column('activated_ts', sa.BigInteger(), nullable=True))
    # a "rejected" account with devices/jobs/messages/webhooks/tokens was an active account an admin disabled
    op.execute(sa.text(f"UPDATE accounts SET status = 'disabled', activated_ts = created_ts "
                       f"WHERE status = 'rejected' AND ({_USED})"))
    op.execute(sa.text("UPDATE accounts SET activated_ts = created_ts "
                       "WHERE status IN ('active', 'disabled') AND activated_ts IS NULL"))


def downgrade() -> None:
    with op.batch_alter_table('accounts') as batch:  # portable (SQLite) column drop
        batch.drop_column('activated_ts')
