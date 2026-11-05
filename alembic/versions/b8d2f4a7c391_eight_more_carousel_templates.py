"""Eight more designed carousel templates

Revision ID: b8d2f4a7c391
Revises: a3c7e1f9b246
Create Date: 2026-11-05 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'b8d2f4a7c391'
down_revision: Union[str, None] = 'a3c7e1f9b246'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Kept in step with app/services/carousel_templates.py.
DESIGNED = [
    ('Mono Bold', 'FREE', 'mono',
     'Pale grey with huge uppercase headlines that run from light into bold, italic notes and big faded tip numbers: a cover, five tips and a closing line.'),
    ('Simple Serif', 'FREE', 'serif',
     'Off-white with huge black serif headlines, an italic line under each and a purple hashtag: a cover, five tips and a save-this-post page.'),
    ('Circled Tips', 'FREE', 'circled',
     'Off-white with elegant serif headlines, a hand-drawn lime circle around a key word and each tip number, and a lime arrow button: a cover, four tips and a closing question.'),
    ('Violet Highlight', 'PRO', 'violet',
     'Pale grey with bold headlines that open on a violet word, a tilted violet sticker and a progress tick down the edge: a cover, five tips and a closing line.'),
    ('Soft Bloom', 'PRO', 'bloom',
     'Warm light grey with an elegant serif headline and one italic phrase, a lime asterisk, an orange dot and a lilac flower: a cover and four tips in rounded outline boxes.'),
    ('Phone Frame', 'PRO', 'phone',
     'Dusty pink with a black phone on every slide and tall condensed capitals on its screen: a hook, what it can mean, a key fact, two reframes and a closing question.'),
    ('Golden Principle', 'PRO', 'sunrise',
     'Warm cream with a golden sun in thin rings moving across the slides, classic serif headlines and a ruled footer: a cover, three principles and a closing question.'),
    ('Note to Self', 'PRO', 'note',
     'Cream and orange slides cut by slanted bands running across the carousel, tall condensed serif headlines and a hand-drawn ring: a cover, three tips and a closing question.'),
]


def upgrade() -> None:
    conn = op.get_bind()
    for name, tier, layout, description in DESIGNED:
        conn.execute(sa.text(
            "INSERT INTO templates (name, category, required_tier, description, layout, active) "
            "SELECT :name, 'CAROUSEL', CAST(:tier AS plan_tier), :description, CAST(:layout AS varchar), true "
            "WHERE NOT EXISTS (SELECT 1 FROM templates WHERE layout = CAST(:layout AS varchar))"
        ), {"name": name, "tier": tier, "description": description, "layout": layout})


def downgrade() -> None:
    # Projects made with one keep it; it's only retired from the library.
    for _, _, layout, _ in DESIGNED:
        op.execute(sa.text(
            "DELETE FROM templates WHERE layout = :layout AND NOT EXISTS "
            "(SELECT 1 FROM content_projects p WHERE p.template_id = templates.id)"
        ).bindparams(layout=layout))
        op.execute(sa.text("UPDATE templates SET active = false WHERE layout = :layout").bindparams(layout=layout))
