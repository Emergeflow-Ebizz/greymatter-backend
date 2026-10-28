"""add content studio design and language variants

Revision ID: e4b19c7d2a58
Revises: d8e3b6a41f27
Create Date: 2026-10-12 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'e4b19c7d2a58'
down_revision: Union[str, None] = 'd8e3b6a41f27'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The "language" enum type already exists (content_projects.language) - reuse it.
_language = postgresql.ENUM('ENGLISH', 'HINDI', 'MARATHI', name='language', create_type=False)


def upgrade() -> None:
    op.add_column('content_projects', sa.Column('design', sa.JSON(), nullable=True))
    op.create_table(
        'project_language_variants',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('language', _language, nullable=False),
        sa.Column('slides', sa.JSON(), nullable=False),
        sa.Column('caption', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['content_projects.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_id', 'language', name='uq_project_language_variants_project_language'),
    )
    op.create_index(
        op.f('ix_project_language_variants_project_id'), 'project_language_variants', ['project_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_project_language_variants_project_id'), table_name='project_language_variants')
    op.drop_table('project_language_variants')
    op.drop_column('content_projects', 'design')
