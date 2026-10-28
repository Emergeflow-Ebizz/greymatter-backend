"""add project reference images and session client platform

Revision ID: c5a2f08d71e3
Revises: b7d41e9c2a10
Create Date: 2026-10-09 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c5a2f08d71e3'
down_revision: Union[str, None] = 'b7d41e9c2a10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'project_reference_images',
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
    op.create_index(op.f('ix_project_reference_images_doctor_id'), 'project_reference_images', ['doctor_id'], unique=False)
    op.create_index(op.f('ix_project_reference_images_project_id'), 'project_reference_images', ['project_id'], unique=False)

    op.add_column(
        'doctor_sessions',
        sa.Column('client_platform', sa.String(length=16), server_default='unknown', nullable=False),
    )
    # The web app has always logged in with device_label "Web browser", so existing web
    # sessions keep Content Studio access without signing in again. Everything else stays
    # 'unknown' and is decided per request from its headers.
    op.execute("UPDATE doctor_sessions SET client_platform = 'web' WHERE device_label = 'Web browser'")


def downgrade() -> None:
    op.drop_column('doctor_sessions', 'client_platform')
    op.drop_index(op.f('ix_project_reference_images_project_id'), table_name='project_reference_images')
    op.drop_index(op.f('ix_project_reference_images_doctor_id'), table_name='project_reference_images')
    op.drop_table('project_reference_images')
