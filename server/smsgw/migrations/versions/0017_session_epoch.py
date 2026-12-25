"""session_epoch: server-side revocation of cookie sessions (Task 71, review L3)

accounts gain ``session_epoch`` (an integer, 0 for every existing account). The signed session cookie carries the epoch it
was issued under; ``resolve_principal`` refuses a cookie whose epoch is not the account's current one. "Sign out other
sessions", a password change (web or CLI) and turning two-factor on or off bump it. Existing cookies carry no epoch and
count as 0, so nobody is signed out by the upgrade.

Revision ID: 0017
Revises: 0016
"""
from alembic import op
import sqlalchemy as sa

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('accounts') as b:
        b.add_column(sa.Column('session_epoch', sa.Integer(), nullable=False, server_default='0'))


def downgrade() -> None:
    with op.batch_alter_table('accounts') as b:
        b.drop_column('session_epoch')
