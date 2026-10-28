"""every scheduled Indian language Sarvam translates

Revision ID: b1d5e8f2c047
Revises: a9c2e7f4b318
Create Date: 2026-10-28 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = 'b1d5e8f2c047'
down_revision: Union[str, None] = 'a9c2e7f4b318'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_LANGUAGES = (
    'BENGALI', 'GUJARATI', 'KANNADA', 'MALAYALAM', 'ODIA', 'PUNJABI', 'TAMIL', 'TELUGU', 'ASSAMESE', 'BODO',
    'DOGRI', 'KONKANI', 'KASHMIRI', 'MAITHILI', 'MANIPURI', 'NEPALI', 'SANSKRIT', 'SANTALI', 'SINDHI', 'URDU',
)


def upgrade() -> None:
    # ADD VALUE can't be used in the transaction that adds it, so each runs on its own.
    with op.get_context().autocommit_block():
        for name in NEW_LANGUAGES:
            op.execute(f"ALTER TYPE language ADD VALUE IF NOT EXISTS '{name}'")


def downgrade() -> None:
    # Postgres can't drop enum values: rows in these languages are removed from the type
    # by recreating it, so they must be gone first.
    op.execute("ALTER TYPE language RENAME TO language_old")
    op.execute("CREATE TYPE language AS ENUM ('ENGLISH', 'HINDI', 'MARATHI')")
    for table in ('content_projects', 'project_language_variants'):
        op.execute(f"ALTER TABLE {table} ALTER COLUMN language TYPE language USING language::text::language")
    op.execute("DROP TYPE language_old")
