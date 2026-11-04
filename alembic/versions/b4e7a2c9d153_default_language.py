"""Doctor settings: the language last picked on the create page

Revision ID: b4e7a2c9d153
Revises: f6b2d8a4c931
Create Date: 2026-11-03

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = 'b4e7a2c9d153'
down_revision: Union[str, None] = 'f6b2d8a4c931'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'doctor_settings',
        sa.Column('default_language', sa.String(length=20), nullable=False, server_default='English'),
    )


def downgrade() -> None:
    op.drop_column('doctor_settings', 'default_language')
