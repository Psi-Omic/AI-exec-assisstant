"""two-way google sheet sync: snapshot of written rows + user's notes tab

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('google_connections', sa.Column('tasks_snapshot', JSONB(), nullable=True))
    op.add_column('google_connections', sa.Column('notes', sa.Text(), nullable=True))


def downgrade():
    op.drop_column('google_connections', 'notes')
    op.drop_column('google_connections', 'tasks_snapshot')
