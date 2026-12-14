"""Add unique idempotency and single-use approval constraints.

Revision ID: 0002_remediation_constraints
Revises: 0001_initial_schema
Create Date: 2026-12-13 00:05:00
"""

from __future__ import annotations

from alembic import op

revision = "0002_remediation_constraints"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE approvals
            ADD CONSTRAINT uq_approvals_proposal_id UNIQUE (proposal_id);
        ALTER TABLE executions
            ADD CONSTRAINT uq_executions_idempotency_key UNIQUE (idempotency_key);
        ALTER TABLE approvals
            ADD CONSTRAINT chk_approvals_operator_nonempty CHECK (length(trim(operator)) > 0);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE approvals DROP CONSTRAINT IF EXISTS chk_approvals_operator_nonempty;
        ALTER TABLE executions DROP CONSTRAINT IF EXISTS uq_executions_idempotency_key;
        ALTER TABLE approvals DROP CONSTRAINT IF EXISTS uq_approvals_proposal_id;
        """
    )
