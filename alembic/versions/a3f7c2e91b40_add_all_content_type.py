"""add the "All" content type

Revision ID: a3f7c2e91b40
Revises: f2c8a5d19b63
Create Date: 2026-10-14 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = 'a3f7c2e91b40'
down_revision: Union[str, None] = 'f2c8a5d19b63'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Adding a value is safe inside the migration's transaction on PostgreSQL 12+; the value
    # is only used by later requests, never in this transaction.
    op.execute("ALTER TYPE content_type ADD VALUE IF NOT EXISTS 'ALL'")


def downgrade() -> None:
    # PostgreSQL can't drop an enum value. Move any "All" projects to Carousel and leave the
    # unused value in the type.
    op.execute("UPDATE content_projects SET content_type = 'CAROUSEL' WHERE content_type = 'ALL'")
