"""designed carousel templates

Revision ID: e7a1c4d9b205
Revises: d4f6a2b8c913
Create Date: 2026-10-23 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'e7a1c4d9b205'
down_revision: Union[str, None] = 'd4f6a2b8c913'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Kept in step with app/services/carousel_templates.py (and scripts/seed.py).
DESIGNED = [
    ("Vital Signs", "FREE", "vitals",
     "Dark monitor look with a running ECG line: readings, steps, range cards and a fill-in health card."),
    ("Warm Explainer", "FREE", "warm",
     "Soft peach and plum with a heartbeat line: a friendly cover, causes, signs and a key takeaway."),
    ("Health Guide", "PRO", "guide",
     "Calm sage and serif type with a flowing line: a guide cover, a comparison table, four ways to act."),
    ("Pastel Panels", "PRO", "pastel",
     "A different pastel for every slide with a dotted line running through: icon cards and a side-by-side."),
    ("Lab Snapshot", "PREMIUM", "snapshot",
     "Deep navy grid and lime with a progress bar: a three-step timeline, a colour-coded range scale."),
]


def upgrade() -> None:
    op.add_column('templates', sa.Column('layout', sa.String(length=32), nullable=True))
    op.add_column('templates', sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.text('true')))
    # The old carousel entries were names only (nothing drew them): projects that used one
    # keep it, but the library now offers the designed templates instead.
    op.execute("UPDATE templates SET active = false WHERE category = 'CAROUSEL' AND layout IS NULL")
    conn = op.get_bind()
    for name, tier, layout, description in DESIGNED:
        conn.execute(sa.text(
            "INSERT INTO templates (name, category, required_tier, description, layout, active) "
            "VALUES (:name, 'CAROUSEL', CAST(:tier AS plan_tier), :description, :layout, true)"
        ), {"name": name, "tier": tier, "description": description, "layout": layout})


def downgrade() -> None:
    op.execute("DELETE FROM templates WHERE layout IS NOT NULL AND NOT EXISTS "
                "(SELECT 1 FROM content_projects p WHERE p.template_id = templates.id)")
    op.execute("UPDATE templates SET active = true")
    op.drop_column('templates', 'active')
    op.drop_column('templates', 'layout')
