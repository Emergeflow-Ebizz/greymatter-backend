"""languages back to English, Hindi and Marathi

Revision ID: e2a6c9d4b815
Revises: c4e8a1d7f592
Create Date: 2026-10-28 16:00:00.000000

"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'e2a6c9d4b815'
down_revision: Union[str, None] = 'c4e8a1d7f592'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KEPT = ('ENGLISH', 'HINDI', 'MARATHI')
KEPT_NAMES = ('English', 'Hindi', 'Marathi')
DROPPED = (
    'BENGALI', 'GUJARATI', 'KANNADA', 'MALAYALAM', 'ODIA', 'PUNJABI', 'TAMIL', 'TELUGU', 'ASSAMESE', 'BODO',
    'DOGRI', 'KONKANI', 'KASHMIRI', 'MAITHILI', 'MANIPURI', 'NEPALI', 'SANSKRIT', 'SANTALI', 'SINDHI', 'URDU',
)
TABLES = ('content_projects', 'project_language_variants')


def upgrade() -> None:
    bind = op.get_bind()
    # Content already made in a dropped language can't be kept in the narrower type: stop
    # rather than lose it.
    for table in TABLES:
        used = bind.execute(sa.text(f"SELECT count(*) FROM {table} WHERE language::text NOT IN :kept").bindparams(
            sa.bindparam('kept', expanding=True)), {'kept': list(KEPT)}).scalar()
        if used:
            raise RuntimeError(f"{used} row(s) in {table} use a language being removed; move or delete them first.")
    # Preferred languages are plain JSON: drop the removed ones.
    for doctor_id, chosen in bind.execute(sa.text("SELECT doctor_id, preferred_languages FROM doctor_settings")).all():
        chosen = chosen if isinstance(chosen, list) else json.loads(chosen or '[]')
        kept = [name for name in chosen if name in KEPT_NAMES]
        if kept != chosen:
            bind.execute(sa.text("UPDATE doctor_settings SET preferred_languages = CAST(:v AS JSON) WHERE doctor_id = :d"),
                         {'v': json.dumps(kept), 'd': doctor_id})
    op.execute("ALTER TYPE language RENAME TO language_old")
    op.execute(f"CREATE TYPE language AS ENUM ({', '.join(repr(v) for v in KEPT)})")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN language TYPE language USING language::text::language")
    op.execute("DROP TYPE language_old")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in DROPPED:
            op.execute(f"ALTER TYPE language ADD VALUE IF NOT EXISTS '{name}'")
