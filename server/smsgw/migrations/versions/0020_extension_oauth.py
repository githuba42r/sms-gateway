"""extension_oauth: browser-extension OAuth 2.0 + PKCE registration and key-bound, separate-kind extension tokens
(docs/superpowers/specs/2026-12-26-extension-oauth-design.md §3.6, §6.1)

``api_tokens.bound_key`` (the public key every request with the token must be signed with) and ``api_tokens.kind`` (``api`` |
``extension``; every existing row becomes ``api``). Extension tokens come only from the OAuth flow and are always key-bound; the
unbound tokens the earlier phone sign-in issued to the extension (labelled ``Browser extension`` / ``Browser extension (...)``) are
revoked here (nothing is in production; there are no legacy extension tokens). New table ``oauth_codes`` (one-time authorization
codes, SHA-256 only). Portable SQL (SQLite, PostgreSQL, MariaDB).

Revision ID: 0020
Revises: 0019
"""
from alembic import op
import sqlalchemy as sa

revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('api_tokens') as b:
        b.add_column(sa.Column('bound_key', sa.String(length=128), nullable=True))
        b.add_column(sa.Column('kind', sa.String(length=10), nullable=False, server_default='api'))
    tokens = sa.table('api_tokens', sa.column('label', sa.String), sa.column('revoked', sa.Boolean))
    op.execute(tokens.update().where(sa.or_(tokens.c.label == 'Browser extension',
                                            tokens.c.label.like('Browser extension (%'))).values(revoked=True))
    op.create_table(
        'oauth_codes',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('code_hash', sa.String(length=64), nullable=False),
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('code_challenge', sa.String(length=64), nullable=False),
        sa.Column('key_thumbprint', sa.String(length=64), nullable=False),
        sa.Column('redirect_uri', sa.String(length=255), nullable=False),
        sa.Column('label', sa.String(length=40), nullable=True),
        sa.Column('scopes', sa.String(length=32), nullable=False),
        sa.Column('expires_ts', sa.BigInteger(), nullable=False),
        sa.Column('used_ts', sa.BigInteger(), nullable=True),
        sa.Column('token_id', sa.String(length=32), nullable=True),
        sa.Column('created_ts', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code_hash'),
    )
    op.create_index('ix_oauth_codes_account_id', 'oauth_codes', ['account_id'])
    op.create_index('ix_oauth_codes_created_ts', 'oauth_codes', ['created_ts'])


def downgrade() -> None:
    # (downgrades are not supported in production, see docs/self-hosting.md; kept for the test round-trips.) The table goes with its
    # indexes in one step (MySQL/MariaDB refuse to drop an index a foreign key needs).
    op.drop_table('oauth_codes')
    with op.batch_alter_table('api_tokens') as b:
        b.drop_column('kind')
        b.drop_column('bound_key')
