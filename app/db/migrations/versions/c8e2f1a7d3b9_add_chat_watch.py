"""add_chat_watch

Revision ID: c8e2f1a7d3b9
Revises: 5d7a1c9e4b20
Create Date: 2026-12-03 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c8e2f1a7d3b9'
down_revision: Union[str, Sequence[str], None] = '5d7a1c9e4b20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('chats', sa.Column('watch_status', sa.String(length=10), nullable=True))
    op.add_column('chats', sa.Column('watch_reason', sa.Text(), nullable=True))
    op.add_column('chats', sa.Column('watched_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('chats', 'watched_at')
    op.drop_column('chats', 'watch_reason')
    op.drop_column('chats', 'watch_status')
