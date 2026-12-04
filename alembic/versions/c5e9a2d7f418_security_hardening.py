"""Security hardening: payment webhook events, refresh-token reuse detection

Revision ID: c5e9a2d7f418
Revises: b8d2f4a7c391
Create Date: 2026-11-30 12:00:00.000000

Additive only (a new table, two nullable columns), so the code before this migration keeps
working against the upgraded schema.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'c5e9a2d7f418'
down_revision: Union[str, None] = 'b8d2f4a7c391'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'payment_webhook_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('provider', sa.String(length=32), nullable=False),
        sa.Column('event_id', sa.String(length=128), nullable=False),
        sa.Column('event_type', sa.String(length=64), nullable=False),
        sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('doctors.id', ondelete='SET NULL'), nullable=True),
        sa.Column('target_tier', sa.String(length=16), nullable=True),
        sa.Column('amount_paise', sa.Integer(), nullable=True),
        sa.Column('currency', sa.String(length=8), nullable=True),
        sa.Column('outcome', sa.String(length=32), nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('provider', 'event_id', name='uq_payment_webhook_event'),
    )
    op.create_index('ix_payment_webhook_events_doctor_id', 'payment_webhook_events', ['doctor_id'])
    op.add_column('doctor_sessions', sa.Column('previous_refresh_jti', sa.String(length=64), nullable=True))
    op.add_column('doctor_sessions', sa.Column('refresh_rotated_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_doctor_sessions_previous_refresh_jti', 'doctor_sessions', ['previous_refresh_jti'])


def downgrade() -> None:
    op.drop_index('ix_doctor_sessions_previous_refresh_jti', table_name='doctor_sessions')
    op.drop_column('doctor_sessions', 'refresh_rotated_at')
    op.drop_column('doctor_sessions', 'previous_refresh_jti')
    op.drop_index('ix_payment_webhook_events_doctor_id', table_name='payment_webhook_events')
    op.drop_table('payment_webhook_events')
