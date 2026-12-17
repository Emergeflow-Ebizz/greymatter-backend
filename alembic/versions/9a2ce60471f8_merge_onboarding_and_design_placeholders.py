"""merge onboarding and template design placeholders heads

Joins the passwordless onboarding head (980f5c306fb2, from docore-backend) and the
template design placeholders head (d7c3e9a1b582), so `alembic upgrade head` has one head.

Revision ID: 9a2ce60471f8
Revises: 980f5c306fb2, d7c3e9a1b582
Create Date: 2026-12-17 11:57:15.000000

"""
from typing import Sequence, Union


revision: str = '9a2ce60471f8'
down_revision: Union[str, None] = ('980f5c306fb2', 'd7c3e9a1b582')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
