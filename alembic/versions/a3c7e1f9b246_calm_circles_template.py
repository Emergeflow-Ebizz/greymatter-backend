"""Calm Circles carousel template

Revision ID: a3c7e1f9b246
Revises: d2e9b7c4a618
Create Date: 2026-11-04 18:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'a3c7e1f9b246'
down_revision: Union[str, None] = 'd2e9b7c4a618'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Kept in step with app/services/carousel_templates.py.
NAME = "Calm Circles"
LAYOUT = "circles"
DESCRIPTION = (
    "Soft grey with big blue and teal circles flowing across the slides and tall bold headlines: a cover and three tips."
)


def upgrade() -> None:
    op.get_bind().execute(sa.text(
        "INSERT INTO templates (name, category, required_tier, description, layout, active) "
        "SELECT :name, 'CAROUSEL', CAST('PRO' AS plan_tier), :description, CAST(:layout AS varchar), true "
        "WHERE NOT EXISTS (SELECT 1 FROM templates WHERE layout = :layout)"
    ), {"name": NAME, "description": DESCRIPTION, "layout": LAYOUT})


def downgrade() -> None:
    # Projects made with it keep it; it's only retired from the library.
    op.execute(sa.text(
        "DELETE FROM templates WHERE layout = :layout AND NOT EXISTS "
        "(SELECT 1 FROM content_projects p WHERE p.template_id = templates.id)"
    ).bindparams(layout=LAYOUT))
    op.execute(sa.text("UPDATE templates SET active = false WHERE layout = :layout").bindparams(layout=LAYOUT))
