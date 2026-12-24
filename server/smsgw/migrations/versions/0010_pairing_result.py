"""pairing_tokens.device_id + repaired: which device a code paired, stored with the registration (Task 39)

The pairing panel's status poll (GET /api/v1/pairing/<id>) reads the outcome from the database, so every worker process
(and a restarted server) can name the paired device. No foreign key: a removed device simply resolves to nothing.

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('pairing_tokens') as b:
        b.add_column(sa.Column('device_id', sa.String(length=32), nullable=True))
        b.add_column(sa.Column('repaired', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table('pairing_tokens') as b:
        b.drop_column('repaired')
        b.drop_column('device_id')
