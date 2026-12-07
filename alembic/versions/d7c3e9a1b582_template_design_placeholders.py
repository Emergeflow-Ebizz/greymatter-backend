"""Template design placeholders: the text boxes found in an uploaded PDF design

Also joins the two heads that branched from b8d2f4a7c391 (template design pages and the
security hardening), so `alembic upgrade head` has one head again.

Revision ID: d7c3e9a1b582
Revises: c5e1a9d3f702, c5e9a2d7f418
Create Date: 2026-12-04 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = 'd7c3e9a1b582'
down_revision: Union[str, Sequence[str], None] = ('c5e1a9d3f702', 'c5e9a2d7f418')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('templates', sa.Column('design_spec', postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column('templates', 'design_spec')
