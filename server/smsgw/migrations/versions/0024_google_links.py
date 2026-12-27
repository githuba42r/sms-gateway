"""google_links: the Google accounts an account signs in with (docs/superpowers/specs/2026-12-26-google-account-linking-design.md §3.1)

New table ``google_links`` (one row per linked Google account: Firebase uid, unique server-wide; the verified Google email,
EnvelopeCrypto-encrypted; how it was linked; when it was linked and last used). ``accounts.external_id`` is no longer read or
written (pre-production: nothing is copied). Portable SQL (SQLite, PostgreSQL, MariaDB).

Revision ID: 0024
Revises: 0022
"""
from alembic import op
import sqlalchemy as sa

revision = '0024'
down_revision = '0022'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'google_links',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('uid', sa.String(length=128), nullable=False),
        sa.Column('email_enc', sa.LargeBinary(), nullable=True),
        sa.Column('via', sa.String(length=10), nullable=False),
        sa.Column('linked_ts', sa.BigInteger(), nullable=False),
        sa.Column('last_used_ts', sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('uid'),
    )
    op.create_index('ix_google_links_account_id', 'google_links', ['account_id'])


def downgrade() -> None:
    # (downgrades are not supported in production, see docs/self-hosting.md; kept for the test round-trips.) The table goes with its
    # index in one step (MySQL/MariaDB refuse to drop an index a foreign key needs).
    op.drop_table('google_links')
