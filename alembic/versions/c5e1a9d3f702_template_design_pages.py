"""Uploaded template designs: the page images of a template's design

Revision ID: c5e1a9d3f702
Revises: b8d2f4a7c391
Create Date: 2026-12-02 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = 'c5e1a9d3f702'
down_revision: Union[str, None] = 'b8d2f4a7c391'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('templates', sa.Column('design_pages', postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column('templates', 'design_pages')
