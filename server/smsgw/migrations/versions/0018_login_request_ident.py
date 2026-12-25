"""login_request_ident: phone sign-in supersession by identifier (final-review-phoneauth.md H1, Task 74a)

login_requests gains ``ident_bidx``, the identifier's login index (the HMAC already used as the rate-limit bucket, never the
raw email or number), with an (ident_bidx, status) index. A new start supersedes the pending requests of the same identifier,
phantom or real, instead of the pending requests of the matched account, so supersession no longer reveals that an account
exists or that an email and a mobile number belong to one account. Existing rows (at most a few minutes old) keep NULL.

Revision ID: 0018
Revises: 0016 (written next to Task 71's 0017; re-chained onto it at the merge)
"""
from alembic import op
import sqlalchemy as sa

revision = '0018'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('login_requests') as b:
        b.add_column(sa.Column('ident_bidx', sa.String(length=64), nullable=True))
    op.create_index('ix_login_requests_ident_status', 'login_requests', ['ident_bidx', 'status'])


def downgrade() -> None:
    op.drop_index('ix_login_requests_ident_status', table_name='login_requests')
    with op.batch_alter_table('login_requests') as b:
        b.drop_column('ident_bidx')
