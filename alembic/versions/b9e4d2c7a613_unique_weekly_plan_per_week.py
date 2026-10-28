"""one weekly plan per doctor per week

Revision ID: b9e4d2c7a613
Revises: a3f7c2e91b40
Create Date: 2026-10-14 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = 'b9e4d2c7a613'
down_revision: Union[str, None] = 'a3f7c2e91b40'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Concurrent first loads could build the same week twice. Keep the copy the doctor has
    # used (accepted days or linked projects), else the oldest; days go with their plan.
    op.execute("""
        DELETE FROM weekly_plans WHERE id IN (
            SELECT id FROM (
                SELECT p.id, ROW_NUMBER() OVER (
                    PARTITION BY p.doctor_id, p.week_start
                    ORDER BY (
                        SELECT COUNT(*) FROM weekly_plan_days d
                        WHERE d.plan_id = p.id AND (d.status <> 'SUGGESTED' OR d.project_id IS NOT NULL)
                    ) DESC, p.id
                ) AS rank
                FROM weekly_plans p
            ) ranked
            WHERE ranked.rank > 1
        )
    """)
    op.create_unique_constraint('uq_weekly_plans_doctor_week', 'weekly_plans', ['doctor_id', 'week_start'])


def downgrade() -> None:
    op.drop_constraint('uq_weekly_plans_doctor_week', 'weekly_plans', type_='unique')
