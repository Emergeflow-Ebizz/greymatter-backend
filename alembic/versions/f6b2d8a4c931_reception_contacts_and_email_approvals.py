"""reception contact details and doctor approval by email link

Revision ID: f6b2d8a4c931
Revises: e2a6c9d4b815
Create Date: 2026-11-02 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f6b2d8a4c931'
down_revision: Union[str, None] = 'e2a6c9d4b815'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The new status is only used by later requests, never in this transaction, so adding it
    # here is safe on PostgreSQL 12+ (as in a3f7c2e91b40).
    op.execute("ALTER TYPE project_status ADD VALUE IF NOT EXISTS 'AWAITING_APPROVAL' AFTER 'IN_REVIEW'")

    op.add_column('doctors', sa.Column('reception_phone', sa.String(length=30), nullable=True))
    op.add_column('doctors', sa.Column('reception_email', sa.String(length=255), nullable=True))
    op.add_column('content_projects', sa.Column('approval_comment', sa.Text(), nullable=True))
    op.add_column('content_projects', sa.Column('approval_requested_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('content_projects', sa.Column('approval_sent_to', sa.String(length=255), nullable=True))

    op.create_table(
        'approval_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('doctor_id', sa.Integer(), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('sent_to', sa.String(length=255), nullable=False),
        sa.Column('message', sa.Text(), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['doctor_id'], ['doctors.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_approval_requests_doctor_id'), 'approval_requests', ['doctor_id'], unique=False)
    op.create_index(op.f('ix_approval_requests_token_hash'), 'approval_requests', ['token_hash'], unique=True)

    op.create_table(
        'approval_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('request_id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('decision', sa.String(length=20), nullable=False),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('voided_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['request_id'], ['approval_requests.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['content_projects.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_approval_items_request_id'), 'approval_items', ['request_id'], unique=False)
    op.create_index(op.f('ix_approval_items_project_id'), 'approval_items', ['project_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_approval_items_project_id'), table_name='approval_items')
    op.drop_index(op.f('ix_approval_items_request_id'), table_name='approval_items')
    op.drop_table('approval_items')
    op.drop_index(op.f('ix_approval_requests_token_hash'), table_name='approval_requests')
    op.drop_index(op.f('ix_approval_requests_doctor_id'), table_name='approval_requests')
    op.drop_table('approval_requests')

    op.drop_column('content_projects', 'approval_sent_to')
    op.drop_column('content_projects', 'approval_requested_at')
    op.drop_column('content_projects', 'approval_comment')
    op.drop_column('doctors', 'reception_email')
    op.drop_column('doctors', 'reception_phone')

    # PostgreSQL can't drop an enum value. Projects waiting on an email go back to In Review,
    # and the unused value stays in the type.
    op.execute("UPDATE content_projects SET status = 'IN_REVIEW' WHERE status = 'AWAITING_APPROVAL'")
