"""per-doctor weekly trending topics from real news

Revision ID: d4f6a2b8c913
Revises: c7d3e9a1f254
Create Date: 2026-10-23 10:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'd4f6a2b8c913'
down_revision: Union[str, None] = 'c7d3e9a1f254'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The old shared rows stay (doctor_id NULL); the API no longer shows them.
    op.add_column('trending_topics', sa.Column('doctor_id', sa.Integer(), nullable=True))
    op.add_column('trending_topics', sa.Column('week_start', sa.Date(), nullable=True))
    op.add_column('trending_topics', sa.Column('specialization', sa.String(length=255), nullable=True))
    op.add_column('trending_topics', sa.Column('rank', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('trending_topics', sa.Column('description', sa.Text(), nullable=True))
    op.add_column('trending_topics', sa.Column('source_url', sa.String(length=1000), nullable=True))
    op.add_column('trending_topics', sa.Column('source_name', sa.String(length=255), nullable=True))
    op.add_column('trending_topics', sa.Column('published_at', sa.String(length=64), nullable=True))
    op.create_foreign_key(
        'fk_trending_topics_doctor_id', 'trending_topics', 'doctors', ['doctor_id'], ['id'], ondelete='CASCADE'
    )
    op.create_index(op.f('ix_trending_topics_doctor_id'), 'trending_topics', ['doctor_id'], unique=False)
    op.create_index(op.f('ix_trending_topics_week_start'), 'trending_topics', ['week_start'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_trending_topics_week_start'), table_name='trending_topics')
    op.drop_index(op.f('ix_trending_topics_doctor_id'), table_name='trending_topics')
    op.drop_constraint('fk_trending_topics_doctor_id', 'trending_topics', type_='foreignkey')
    for column in ('published_at', 'source_name', 'source_url', 'description', 'rank', 'specialization', 'week_start', 'doctor_id'):
        op.drop_column('trending_topics', column)
