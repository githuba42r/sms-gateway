"""oauth_phone_grant: the extension's authorization code is granted by a phone approval (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §9.1)

``login_requests`` gains ``code_challenge`` and ``key_thumbprint`` (43-char base64url, nullable): a request of client ``oauth``
(``POST /oauth/phone/start``) carries the PKCE S256 challenge and the browser key thumbprint that the one-time code issued by
``complete`` is bound to. Both are public values (never the verifier, the key or the code). Web rows keep NULL. Portable SQL.

Revision ID: 0022
Revises: 0021
"""
from alembic import op
import sqlalchemy as sa

revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('login_requests') as b:
        b.add_column(sa.Column('code_challenge', sa.String(length=43), nullable=True))
        b.add_column(sa.Column('key_thumbprint', sa.String(length=43), nullable=True))


def downgrade() -> None:
    # (downgrades are not supported in production, see docs/self-hosting.md; kept for the test round-trips)
    with op.batch_alter_table('login_requests') as b:
        b.drop_column('key_thumbprint')
        b.drop_column('code_challenge')
