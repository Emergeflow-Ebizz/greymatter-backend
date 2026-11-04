"""Projects: the create page as the doctor left it, saved as they go

Revision ID: c8d1f4a6e297
Revises: b4e7a2c9d153
Create Date: 2026-11-03

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = 'c8d1f4a6e297'
down_revision: Union[str, None] = 'b4e7a2c9d153'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('content_projects', sa.Column('draft_state', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('content_projects', 'draft_state')
