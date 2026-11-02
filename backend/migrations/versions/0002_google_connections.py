"""google sheet log connections

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'google_connections',
        sa.Column('user_id', sa.UUID(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('google_email', sa.String(length=320), nullable=True),
        sa.Column('refresh_token_enc', sa.Text(), nullable=False),
        sa.Column('spreadsheet_id', sa.String(length=200), nullable=True),
        sa.Column('spreadsheet_url', sa.String(length=500), nullable=True),
        sa.Column('log_cursor', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_synced_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )


def downgrade():
    op.drop_table('google_connections')
