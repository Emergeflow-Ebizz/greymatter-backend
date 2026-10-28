"""several content types per project

Revision ID: f3b8d1e6a742
Revises: e7a1c4d9b205
Create Date: 2026-10-23 15:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'f3b8d1e6a742'
down_revision: Union[str, None] = 'e7a1c4d9b205'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The content types picked when there were several; existing projects keep their one type.
    op.add_column('content_projects', sa.Column('content_types', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('content_projects', 'content_types')
