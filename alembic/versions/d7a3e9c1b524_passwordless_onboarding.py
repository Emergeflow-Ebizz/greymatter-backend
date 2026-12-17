"""Passwordless onboarding: email-code sign-in, onboarding completion and privacy consent

Revision ID: d7a3e9c1b524
Revises: c5e9a2d7f418
Create Date: 2026-12-10 12:00:00.000000

Additive only (nullable columns, one NOT NULL relaxed), so the code before this migration
keeps working against the upgraded schema.

- doctors.onboarding_completed_at: set when the new sign-up flow finishes ("Let me in").
  Accounts made before this migration went through the old one-page form, which asked for
  everything up front, so they are marked finished as of their creation.
- doctors.privacy_consent_at: when the doctor ticked the privacy policy box.
- login_challenges.doctor_id may be empty and login_challenges.email is new: an email-code
  sign-in for an address with no account gets a stand-in challenge that no code ever opens,
  so the answer can't tell anyone which addresses have accounts.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'd7a3e9c1b524'
down_revision: Union[str, None] = 'c5e9a2d7f418'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('doctors', sa.Column('onboarding_completed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('doctors', sa.Column('privacy_consent_at', sa.DateTime(timezone=True), nullable=True))
    op.execute('UPDATE doctors SET onboarding_completed_at = created_at WHERE onboarding_completed_at IS NULL')
    op.alter_column('login_challenges', 'doctor_id', existing_type=sa.Integer(), nullable=True)
    op.add_column('login_challenges', sa.Column('email', sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column('login_challenges', 'email')
    op.execute('DELETE FROM login_challenges WHERE doctor_id IS NULL')
    op.alter_column('login_challenges', 'doctor_id', existing_type=sa.Integer(), nullable=False)
    op.drop_column('doctors', 'privacy_consent_at')
    op.drop_column('doctors', 'onboarding_completed_at')
