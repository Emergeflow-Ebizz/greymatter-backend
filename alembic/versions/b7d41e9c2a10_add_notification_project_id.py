"""add notification project_id

Revision ID: b7d41e9c2a10
Revises: 63a9e134fc71
Create Date: 2026-10-09 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7d41e9c2a10'
down_revision: Union[str, None] = '63a9e134fc71'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('notifications', sa.Column('project_id', sa.Integer(), nullable=True))
    op.create_foreign_key(
        'fk_notifications_project_id', 'notifications', 'content_projects', ['project_id'], ['id'], ondelete='SET NULL'
    )


def downgrade() -> None:
    op.drop_constraint('fk_notifications_project_id', 'notifications', type_='foreignkey')
    op.drop_column('notifications', 'project_id')
