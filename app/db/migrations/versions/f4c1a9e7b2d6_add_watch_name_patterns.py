"""add_watch_name_patterns

Revision ID: f4c1a9e7b2d6
Revises: a6c4e2f8b1d3
Create Date: 2026-12-03 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f4c1a9e7b2d6'
down_revision: Union[str, Sequence[str], None] = 'a6c4e2f8b1d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Прежние значения по умолчанию SUSPICIOUS_NAME_PATTERNS; дальше список живёт в БД
SEED_PATTERNS = (
    r"(ищу|нужн[а-я]*|требу[а-я]*)\s*(курьер|админ|кладм|минер|минёр|склад|сотрудник)",
    r"кладмен",
    r"закладк",
)


def upgrade() -> None:
    """Upgrade schema."""
    table = op.create_table(
        'watch_name_patterns',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('pattern', sa.Text(), nullable=False),
        sa.Column('is_enabled', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('pattern'),
    )
    op.bulk_insert(table, [{'pattern': p, 'is_enabled': True} for p in SEED_PATTERNS])
    op.add_column(
        'users', sa.Column('can_edit_watch_rules', sa.Boolean(), server_default='false', nullable=False)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'can_edit_watch_rules')
    op.drop_table('watch_name_patterns')
