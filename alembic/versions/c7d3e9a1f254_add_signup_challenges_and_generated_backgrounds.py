"""signup email verification and AI carousel backgrounds

Revision ID: c7d3e9a1f254
Revises: b9e4d2c7a613
Create Date: 2026-10-15 10:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'c7d3e9a1f254'
down_revision: Union[str, None] = 'b9e4d2c7a613'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'signup_challenges',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=False),
        sa.Column('profile', sa.JSON(), nullable=False),
        sa.Column('challenge_hash', sa.String(length=64), nullable=False),
        sa.Column('code_hash', sa.String(length=64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('failed_attempts', sa.Integer(), nullable=False),
        sa.Column('sends', sa.Integer(), nullable=False),
        sa.Column('last_sent_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('device_label', sa.String(length=255), nullable=True),
        sa.Column('client_platform', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_signup_challenges_email'), 'signup_challenges', ['email'], unique=False)
    op.create_index(op.f('ix_signup_challenges_challenge_hash'), 'signup_challenges', ['challenge_hash'], unique=True)
    op.add_column(
        'project_studio_images', sa.Column('generated', sa.Boolean(), server_default='false', nullable=False)
    )


def downgrade() -> None:
    op.drop_column('project_studio_images', 'generated')
    op.drop_index(op.f('ix_signup_challenges_challenge_hash'), table_name='signup_challenges')
    op.drop_index(op.f('ix_signup_challenges_email'), table_name='signup_challenges')
    op.drop_table('signup_challenges')
