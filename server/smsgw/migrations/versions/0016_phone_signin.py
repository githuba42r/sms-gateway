"""phone_signin: phone-approved sign-in (docs/superpowers/specs/2026-12-25-phone-auth-design.md §8)

login_requests + login_request_targets are new. accounts gain the optional encrypted mobile number, its unique server-wide
lookup index and the phone sign-in suspension; sims gain the (non-unique) lookup index of their number, backfilled from
number_enc when the master key is passed to the migration (``run_migrations(url, master_key=..., region=...)``; the
application also backfills at start, so a CLI migration without the key is fine). auth_settings JSON gains
``phone_signin_enabled`` (no schema change).

Revision ID: 0016
Revises: 0015
"""
from alembic import context, op
import sqlalchemy as sa

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('accounts') as b:
        b.add_column(sa.Column('mobile_enc', sa.LargeBinary(), nullable=True))
        b.add_column(sa.Column('mobile_bidx', sa.String(length=64), nullable=True))
        b.add_column(sa.Column('phone_auth_suspended_until', sa.BigInteger(), nullable=True))
    op.create_index('uq_accounts_mobile_bidx', 'accounts', ['mobile_bidx'], unique=True)
    with op.batch_alter_table('sims') as b:
        b.add_column(sa.Column('login_bidx', sa.String(length=64), nullable=True))
    op.create_index('ix_sims_login_bidx', 'sims', ['login_bidx'])

    op.create_table(
        'login_requests',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=True),
        sa.Column('client', sa.String(length=10), nullable=False),
        sa.Column('label', sa.String(length=40), nullable=True),
        sa.Column('poll_secret_hash', sa.String(length=64), nullable=False),
        sa.Column('binding_hash', sa.String(length=64), nullable=True),
        sa.Column('number', sa.SmallInteger(), nullable=False),
        sa.Column('via', sa.String(length=6), nullable=False),
        sa.Column('status', sa.String(length=14), nullable=False),
        sa.Column('reason', sa.String(length=16), nullable=True),
        sa.Column('uv', sa.Boolean(), nullable=True),
        sa.Column('requester_ip', sa.String(length=45), nullable=False),
        sa.Column('requester_ua', sa.String(length=80), nullable=True),
        sa.Column('rings', sa.SmallInteger(), nullable=False, server_default='0'),
        sa.Column('last_ring_ts', sa.BigInteger(), nullable=True),
        sa.Column('created_ts', sa.BigInteger(), nullable=False),
        sa.Column('expires_ts', sa.BigInteger(), nullable=False),
        sa.Column('decided_ts', sa.BigInteger(), nullable=True),
        sa.Column('completed_ts', sa.BigInteger(), nullable=True),
        sa.Column('code_deadline_ts', sa.BigInteger(), nullable=True),
        sa.Column('decided_device_id', sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_login_requests_account_status', 'login_requests', ['account_id', 'status'])
    op.create_index('ix_login_requests_status_expires', 'login_requests', ['status', 'expires_ts'])
    op.create_index('ix_login_requests_created', 'login_requests', ['created_ts'])
    op.create_table(
        'login_request_targets',
        sa.Column('request_id', sa.String(length=32), nullable=False),
        sa.Column('device_id', sa.String(length=32), nullable=False),
        sa.Column('state_hash', sa.String(length=64), nullable=False),
        sa.Column('state_enc', sa.LargeBinary(), nullable=False),
        sa.Column('mobile_enc', sa.LargeBinary(), nullable=True),
        sa.Column('used', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.ForeignKeyConstraint(['request_id'], ['login_requests.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('request_id', 'device_id'),
    )
    op.create_index('ix_login_request_targets_device', 'login_request_targets', ['device_id'])

    key = context.config.attributes.get("master_key")
    if key:
        from smsgw.crypto.envelope import EnvelopeCrypto
        from smsgw.loginindex import backfill_sims
        backfill_sims(op.get_bind(), EnvelopeCrypto(key), context.config.attributes.get("region") or "AU")


def downgrade() -> None:
    # dropping the tables drops their indexes (MySQL refuses to drop an index a foreign key still needs)
    op.drop_table('login_request_targets')
    op.drop_table('login_requests')
    op.drop_index('ix_sims_login_bidx', table_name='sims')
    with op.batch_alter_table('sims') as b:
        b.drop_column('login_bidx')
    op.drop_index('uq_accounts_mobile_bidx', table_name='accounts')
    with op.batch_alter_table('accounts') as b:
        b.drop_column('phone_auth_suspended_until')
        b.drop_column('mobile_bidx')
        b.drop_column('mobile_enc')
