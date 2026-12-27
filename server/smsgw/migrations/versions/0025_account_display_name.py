"""account_display_name: an optional display name of the account (plain text, 1-100 characters, NULL = none)

``accounts`` gains ``display_name`` (nullable). Edited by the account itself (the "Your account" dialog) and, for user accounts,
by an administrator; shown in the account dialog, the Users list and the user-detail page. Nothing is copied. Portable SQL.

Revision ID: 0025
Revises: 0024
"""
from alembic import op
import sqlalchemy as sa

revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('accounts') as b:
        b.add_column(sa.Column('display_name', sa.String(length=100), nullable=True))


def downgrade() -> None:
    # (downgrades are not supported in production, see docs/self-hosting.md; kept for the test round-trips)
    with op.batch_alter_table('accounts') as b:
        b.drop_column('display_name')
