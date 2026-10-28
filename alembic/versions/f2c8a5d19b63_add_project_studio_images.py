"""add content studio background images

Revision ID: f2c8a5d19b63
Revises: e4b19c7d2a58
Create Date: 2026-10-13 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f2c8a5d19b63'
down_revision: Union[str, None] = 'e4b19c7d2a58'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'project_studio_images',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('doctor_id', sa.Integer(), nullable=False),
        sa.Column('storage_key', sa.String(length=500), nullable=False),
        sa.Column('content_type', sa.String(length=50), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('original_filename', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['doctor_id'], ['doctors.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['content_projects.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_project_studio_images_doctor_id'), 'project_studio_images', ['doctor_id'], unique=False)
    op.create_index(op.f('ix_project_studio_images_project_id'), 'project_studio_images', ['project_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_project_studio_images_project_id'), table_name='project_studio_images')
    op.drop_index(op.f('ix_project_studio_images_doctor_id'), table_name='project_studio_images')
    op.drop_table('project_studio_images')
