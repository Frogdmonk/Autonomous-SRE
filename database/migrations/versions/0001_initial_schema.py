"""Initial v1 schema with pgvector extension and append-only audit_log trigger.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-13 00:00:00
"""

from __future__ import annotations

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector;")

    op.execute(
        """
        CREATE TABLE incidents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open' CHECK (
                status IN (
                    'open',
                    'investigating',
                    'awaiting_approval',
                    'remediating',
                    'resolved',
                    'escalated',
                    'closed'
                )
            ),
            severity TEXT NOT NULL DEFAULT 'warning' CHECK (
                severity IN ('info', 'warning', 'critical')
            ),
            primary_service TEXT NOT NULL,
            fingerprint TEXT,
            opened_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            resolved_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_incidents_status ON incidents (status);
        CREATE INDEX idx_incidents_fingerprint ON incidents (fingerprint);
        """
    )

    op.execute(
        """
        CREATE TABLE alerts (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
            alert_name TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'firing' CHECK (status IN ('firing', 'resolved')),
            labels JSONB NOT NULL DEFAULT '{}'::jsonb,
            annotations JSONB NOT NULL DEFAULT '{}'::jsonb,
            fired_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            resolved_at TIMESTAMPTZ
        );
        CREATE INDEX idx_alerts_incident_id ON alerts (incident_id);
        CREATE INDEX idx_alerts_fingerprint ON alerts (fingerprint);
        """
    )

    op.execute(
        """
        CREATE TABLE agent_runs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'queued' CHECK (
                status IN (
                    'queued',
                    'running',
                    'awaiting_approval',
                    'completed',
                    'failed',
                    'escalated',
                    'rejected'
                )
            ),
            model TEXT NOT NULL DEFAULT '',
            error_message TEXT,
            report JSONB,
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ
        );
        CREATE INDEX idx_agent_runs_incident_id ON agent_runs (incident_id);
        """
    )

    op.execute(
        """
        CREATE TABLE agent_steps (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
            node TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'succeeded' CHECK (
                status IN ('started', 'succeeded', 'failed', 'skipped')
            ),
            latency_ms INT NOT NULL DEFAULT 0,
            output_ref JSONB NOT NULL DEFAULT '{}'::jsonb,
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_agent_steps_run_id ON agent_steps (run_id);
        """
    )

    op.execute(
        """
        CREATE TABLE evidence_items (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
            evidence_code TEXT NOT NULL,
            source TEXT NOT NULL CHECK (
                source IN ('metrics', 'logs', 'traces', 'status', 'topology')
            ),
            template_id TEXT NOT NULL,
            params JSONB NOT NULL DEFAULT '{}'::jsonb,
            time_range JSONB NOT NULL DEFAULT '{}'::jsonb,
            query TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL,
            data JSONB NOT NULL DEFAULT '{}'::jsonb,
            retrieved_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_evidence_items_run_id ON evidence_items (run_id);
        """
    )

    op.execute(
        """
        CREATE TABLE hypotheses (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
            rank INT NOT NULL DEFAULT 1,
            category TEXT NOT NULL CHECK (
                category IN (
                    'slow_query',
                    'bad_deployment',
                    'database_unavailable',
                    'resource_exhaustion',
                    'dependency_failure',
                    'unknown'
                )
            ),
            culprit_service TEXT NOT NULL,
            statement TEXT NOT NULL,
            confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
            confidence_level TEXT NOT NULL CHECK (confidence_level IN ('low', 'medium', 'high')),
            supporting_evidence_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            contradicting_evidence_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            historical_support_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            missing_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
            validated BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_hypotheses_run_id ON hypotheses (run_id);
        """
    )

    op.execute(
        """
        CREATE TABLE hypothesis_evidence (
            hypothesis_id UUID NOT NULL REFERENCES hypotheses(id) ON DELETE CASCADE,
            evidence_id UUID NOT NULL REFERENCES evidence_items(id) ON DELETE CASCADE,
            stance TEXT NOT NULL DEFAULT 'supporting' CHECK (
                stance IN ('supporting', 'contradicting')
            ),
            PRIMARY KEY (hypothesis_id, evidence_id, stance)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE historical_incidents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            slug TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            symptoms TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
            root_cause_category TEXT NOT NULL CHECK (
                root_cause_category IN (
                    'slow_query',
                    'bad_deployment',
                    'database_unavailable',
                    'resource_exhaustion',
                    'dependency_failure'
                )
            ),
            culprit_service TEXT NOT NULL,
            root_cause TEXT NOT NULL,
            resolution TEXT NOT NULL,
            resolution_actions JSONB NOT NULL DEFAULT '[]'::jsonb,
            severity TEXT NOT NULL DEFAULT 'warning',
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            tags TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
            source TEXT NOT NULL DEFAULT 'synthetic',
            embedding vector(384),
            search_tsv tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
                setweight(
                    to_tsvector('english', coalesce(array_to_string(symptoms, ' '), '')),
                    'B'
                ) ||
                setweight(to_tsvector('english', coalesce(root_cause, '')), 'B') ||
                setweight(to_tsvector('english', coalesce(resolution, '')), 'C')
            ) STORED,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_historical_incidents_search_tsv
            ON historical_incidents USING GIN (search_tsv);
        """
    )

    op.execute(
        """
        CREATE TABLE historical_matches (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
            hypothesis_id UUID REFERENCES hypotheses(id) ON DELETE SET NULL,
            historical_id UUID NOT NULL REFERENCES historical_incidents(id) ON DELETE CASCADE,
            score DOUBLE PRECISION NOT NULL,
            mode TEXT NOT NULL DEFAULT 'hybrid',
            matched_fields JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_historical_matches_run_id ON historical_matches (run_id);
        """
    )

    op.execute(
        """
        CREATE TABLE remediation_proposals (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
            incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
            hypothesis_id UUID REFERENCES hypotheses(id) ON DELETE SET NULL,
            rank INT NOT NULL DEFAULT 1,
            action_type TEXT NOT NULL,
            target_service TEXT NOT NULL,
            params JSONB NOT NULL DEFAULT '{}'::jsonb,
            params_hash TEXT NOT NULL,
            protected BOOLEAN NOT NULL DEFAULT true,
            risk_level TEXT NOT NULL DEFAULT 'medium' CHECK (
                risk_level IN ('low', 'medium', 'high')
            ),
            rationale TEXT NOT NULL DEFAULT '',
            expected_outcome TEXT NOT NULL DEFAULT '',
            rollback_plan TEXT NOT NULL DEFAULT '',
            policy_status TEXT NOT NULL DEFAULT 'accepted' CHECK (
                policy_status IN ('accepted', 'rejected')
            ),
            policy_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (
                status IN (
                    'pending',
                    'awaiting_approval',
                    'approved',
                    'rejected',
                    'expired',
                    'executed',
                    'failed',
                    'policy_rejected'
                )
            ),
            expires_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_remediation_proposals_run_id ON remediation_proposals (run_id);
        CREATE INDEX idx_remediation_proposals_incident_id ON remediation_proposals (incident_id);
        """
    )

    op.execute(
        """
        CREATE TABLE approvals (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            proposal_id UUID NOT NULL REFERENCES remediation_proposals(id) ON DELETE CASCADE,
            decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected', 'expired')),
            operator TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            params_hash TEXT NOT NULL,
            decided_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_approvals_proposal_id ON approvals (proposal_id);
        """
    )

    op.execute(
        """
        CREATE TABLE executions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            proposal_id UUID NOT NULL REFERENCES remediation_proposals(id) ON DELETE CASCADE,
            idempotency_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'started' CHECK (
                status IN ('started', 'succeeded', 'failed', 'timed_out')
            ),
            result JSONB NOT NULL DEFAULT '{}'::jsonb,
            previous_state JSONB NOT NULL DEFAULT '{}'::jsonb,
            error TEXT,
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ
        );
        CREATE INDEX idx_executions_proposal_id ON executions (proposal_id);
        """
    )

    op.execute(
        """
        CREATE TABLE verifications (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            execution_id UUID NOT NULL REFERENCES executions(id) ON DELETE CASCADE,
            recovered BOOLEAN NOT NULL,
            consecutive_healthy INT NOT NULL DEFAULT 0,
            checks JSONB NOT NULL DEFAULT '[]'::jsonb,
            summary TEXT NOT NULL DEFAULT '',
            verified_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_verifications_execution_id ON verifications (execution_id);
        """
    )

    op.execute(
        """
        CREATE TABLE postmortems (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
            run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
            markdown TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            version INT NOT NULL DEFAULT 1,
            generated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_postmortems_incident_id ON postmortems (incident_id);
        """
    )

    op.execute(
        """
        CREATE TABLE audit_log (
            id BIGSERIAL PRIMARY KEY,
            incident_id UUID REFERENCES incidents(id) ON DELETE SET NULL,
            run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
            actor TEXT NOT NULL,
            actor_type TEXT NOT NULL CHECK (actor_type IN ('agent', 'human', 'system')),
            event TEXT NOT NULL,
            payload JSONB NOT NULL DEFAULT '{}'::jsonb,
            ts TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_audit_log_incident_id ON audit_log (incident_id);
        CREATE INDEX idx_audit_log_ts ON audit_log (ts);
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only: % is not permitted', TG_OP;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_audit_log_no_update_delete
        BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW
        EXECUTE FUNCTION prevent_audit_log_mutation();
        """
    )

    op.execute(
        """
        CREATE TABLE eval_runs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            commit_sha TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            embedding_model TEXT NOT NULL DEFAULT '',
            operator TEXT NOT NULL DEFAULT 'eval-harness',
            total_scenarios INT NOT NULL DEFAULT 0,
            metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
            status TEXT NOT NULL DEFAULT 'running' CHECK (
                status IN ('running', 'completed', 'failed')
            ),
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ
        );
        """
    )

    op.execute(
        """
        CREATE TABLE eval_results (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            eval_run_id UUID NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
            scenario_name TEXT NOT NULL,
            variant_name TEXT NOT NULL DEFAULT 'base',
            incident_id UUID REFERENCES incidents(id) ON DELETE SET NULL,
            run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
            ground_truth JSONB NOT NULL DEFAULT '{}'::jsonb,
            top_hypothesis JSONB NOT NULL DEFAULT '{}'::jsonb,
            correct_category BOOLEAN,
            correct_culprit BOOLEAN,
            citation_valid BOOLEAN,
            key_signal_recall DOUBLE PRECISION,
            tool_success_rate DOUBLE PRECISION,
            recovery_correct BOOLEAN,
            completed BOOLEAN NOT NULL DEFAULT false,
            investigation_latency_s DOUBLE PRECISION,
            e2e_latency_s DOUBLE PRECISION,
            failure_reason TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_eval_results_eval_run_id ON eval_results (eval_run_id);
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_log_no_update_delete ON audit_log;")
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation();")
    for table in [
        "eval_results",
        "eval_runs",
        "audit_log",
        "postmortems",
        "verifications",
        "executions",
        "approvals",
        "remediation_proposals",
        "historical_matches",
        "historical_incidents",
        "hypothesis_evidence",
        "hypotheses",
        "evidence_items",
        "agent_steps",
        "agent_runs",
        "alerts",
        "incidents",
    ]:
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE;")
