"""project slide count

Revision ID: d2e9b7c4a618
Revises: c8d1f4a6e297
Create Date: 2026-11-04 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'd2e9b7c4a618'
down_revision: Union[str, None] = 'c8d1f4a6e297'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # How many slides the carousel is written with (the closing contact slide isn't counted).
    op.add_column('content_projects', sa.Column('slide_count', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('content_projects', 'slide_count')
