"""weekly-plan days planned as a trending topic's series

Revision ID: a9c2e7f4b318
Revises: f3b8d1e6a742
Create Date: 2026-10-27 10:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'a9c2e7f4b318'
down_revision: Union[str, None] = 'f3b8d1e6a742'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('weekly_plan_days', sa.Column('trend_id', sa.Integer(), nullable=True))
    op.create_foreign_key(
        'fk_weekly_plan_days_trend_id', 'weekly_plan_days', 'trending_topics', ['trend_id'], ['id'], ondelete='SET NULL'
    )


def downgrade() -> None:
    op.drop_constraint('fk_weekly_plan_days_trend_id', 'weekly_plan_days', type_='foreignkey')
    op.drop_column('weekly_plan_days', 'trend_id')
