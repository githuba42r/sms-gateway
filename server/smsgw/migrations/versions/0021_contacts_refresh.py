"""contacts_refresh: the server rings the ``contacts`` doorbell periodically (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §8.1)

``contact_syncs.refresh_ring_ts``: when the ``contacts`` doorbell was last rung for the device (by the periodic refresh, or a
successful ring from the web). The refresh never rings again within ``CONTACTS_REFRESH_S`` of it, so there is at most one ring
per interval per device and none while one is outstanding. A time only (no contact data). Portable SQL.

Revision ID: 0021
Revises: 0020
"""
from alembic import op
import sqlalchemy as sa

revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('contact_syncs') as b:
        b.add_column(sa.Column('refresh_ring_ts', sa.BigInteger(), nullable=True))


def downgrade() -> None:
    # (downgrades are not supported in production, see docs/self-hosting.md; kept for the test round-trips)
    with op.batch_alter_table('contact_syncs') as b:
        b.drop_column('refresh_ring_ts')
