"""merge onboarding and template design heads

Revision ID: 980f5c306fb2
Revises: c5e1a9d3f702, d7a3e9c1b524
Create Date: 2026-12-11 12:57:18.738094

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '980f5c306fb2'
down_revision: Union[str, None] = ('c5e1a9d3f702', 'd7a3e9c1b524')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
