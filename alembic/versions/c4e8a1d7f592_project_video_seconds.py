"""how long a project's video script runs, as the doctor chose

Revision ID: c4e8a1d7f592
Revises: b1d5e8f2c047
Create Date: 2026-10-28 14:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'c4e8a1d7f592'
down_revision: Union[str, None] = 'b1d5e8f2c047'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('content_projects', sa.Column('video_seconds', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('content_projects', 'video_seconds')
