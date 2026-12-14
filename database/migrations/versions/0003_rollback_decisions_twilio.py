"""Add rollback tracking columns, decision_logs, and phone_call_logs tables."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_rollback_decisions_twilio"
down_revision = "0002_remediation_constraints"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "executions",
        sa.Column("rollback_status", sa.Text(), nullable=False, server_default="none"),
    )
    op.add_column(
        "executions",
        sa.Column(
            "rollback_result",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "executions",
        sa.Column("rolled_back_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "decision_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "incident_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("incidents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("agent_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "proposal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("remediation_proposals.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("chosen_action", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "rejected_options",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("policy_status", sa.Text(), nullable=False, server_default="n/a"),
        sa.Column(
            "policy_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("langfuse_trace_id", sa.Text(), nullable=True),
        sa.Column("langfuse_url", sa.Text(), nullable=True),
        sa.Column("grafana_trace_id", sa.Text(), nullable=True),
        sa.Column("grafana_url", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("idx_decision_logs_incident", "decision_logs", ["incident_id", "created_at"])

    op.create_table(
        "phone_call_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "incident_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("incidents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "proposal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("remediation_proposals.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("trigger_reason", sa.Text(), nullable=False),
        sa.Column("to_number", sa.Text(), nullable=False),
        sa.Column("call_sid", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("dtmf_digit", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "idx_phone_call_logs_cooldown",
        "phone_call_logs",
        ["incident_id", "trigger_reason", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_phone_call_logs_cooldown", table_name="phone_call_logs")
    op.drop_table("phone_call_logs")
    op.drop_index("idx_decision_logs_incident", table_name="decision_logs")
    op.drop_table("decision_logs")
    op.drop_column("executions", "rolled_back_at")
    op.drop_column("executions", "rollback_result")
    op.drop_column("executions", "rollback_status")
