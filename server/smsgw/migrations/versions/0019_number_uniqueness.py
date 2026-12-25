"""number_uniqueness: a phone number is registered on one account only (final-review-phoneauth.md H2/M1, user design, Task 74b)

``devices.number_alert_ts`` marks a device whose number another account tried to register (the web Devices page shows a
one-line alert until it is dismissed; deleting the device clears it). ``number_notices`` rate-limits the ``notice`` doorbell to
one per (holding account, attempting account) per 24 h. Ids and times only: never the number. The uniqueness itself is a check
inside the writing transaction, serialised on a lock row in ``settings`` (created on first use), so no index changes.

Revision ID: 0019
Revises: 0018 (re-chained by the controller at the merge, like 0018)
"""
from alembic import op
import sqlalchemy as sa

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('devices') as b:
        b.add_column(sa.Column('number_alert_ts', sa.BigInteger(), nullable=True))
    op.create_table(
        'number_notices',
        sa.Column('holder_account_id', sa.String(length=32), nullable=False),
        sa.Column('attempting_account_id', sa.String(length=32), nullable=False),
        sa.Column('last_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['holder_account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['attempting_account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('holder_account_id', 'attempting_account_id'),
    )
    op.create_index('ix_number_notices_attempting', 'number_notices', ['attempting_account_id'])


def downgrade() -> None:
    # (downgrades are not supported in production, see docs/self-hosting.md; kept for the test round-trips.) Drop the table with its
    # index in one step: MySQL/MariaDB refuse to drop an index a foreign key needs.
    op.drop_table('number_notices')
    with op.batch_alter_table('devices') as b:
        b.drop_column('number_alert_ts')
