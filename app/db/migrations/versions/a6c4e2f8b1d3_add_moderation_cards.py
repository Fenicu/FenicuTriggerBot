"""add_moderation_cards

Revision ID: a6c4e2f8b1d3
Revises: c8e2f1a7d3b9
Create Date: 2026-12-03 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a6c4e2f8b1d3'
down_revision: Union[str, Sequence[str], None] = 'c8e2f1a7d3b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'moderation_cards',
        sa.Column('id', sa.BigInteger(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('chat_id', sa.BigInteger(), nullable=False),
        sa.Column('trigger_id', sa.Integer(), nullable=True),
        sa.Column('channel_id', sa.BigInteger(), nullable=False),
        sa.Column('message_id', sa.BigInteger(), nullable=False),
        sa.Column('html', sa.Text(), nullable=False),
        sa.Column('media_file_id', sa.String(), nullable=True),
        sa.Column('media_type', sa.String(length=16), nullable=True),
        sa.Column('is_open', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('final_status', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('uq_moderation_cards_message', 'moderation_cards', ['channel_id', 'message_id'], unique=True)
    op.create_index(
        'ix_moderation_cards_open_trigger',
        'moderation_cards',
        ['trigger_id'],
        postgresql_where=sa.text('is_open'),
    )
    op.create_index(
        'ix_moderation_cards_open_chat',
        'moderation_cards',
        ['chat_id'],
        postgresql_where=sa.text('is_open'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_moderation_cards_open_chat', table_name='moderation_cards')
    op.drop_index('ix_moderation_cards_open_trigger', table_name='moderation_cards')
    op.drop_index('uq_moderation_cards_message', table_name='moderation_cards')
    op.drop_table('moderation_cards')
