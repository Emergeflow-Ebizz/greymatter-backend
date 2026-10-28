"""add login challenges for email two-factor authentication

Revision ID: d8e3b6a41f27
Revises: c5a2f08d71e3
Create Date: 2026-10-12 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd8e3b6a41f27'
down_revision: Union[str, None] = 'c5a2f08d71e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'login_challenges',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('doctor_id', sa.Integer(), nullable=False),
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
        sa.ForeignKeyConstraint(['doctor_id'], ['doctors.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_login_challenges_doctor_id'), 'login_challenges', ['doctor_id'], unique=False)
    op.create_index(op.f('ix_login_challenges_challenge_hash'), 'login_challenges', ['challenge_hash'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_login_challenges_challenge_hash'), table_name='login_challenges')
    op.drop_index(op.f('ix_login_challenges_doctor_id'), table_name='login_challenges')
    op.drop_table('login_challenges')
