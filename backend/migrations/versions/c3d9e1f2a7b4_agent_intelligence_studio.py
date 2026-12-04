"""Agent Intelligence Studio: governed registries, persisted plans, sandbox audit, evaluation

Revision ID: c3d9e1f2a7b4
Revises: a40a869f52c4
Create Date: 2026-12-03 23:30:00

Adds
  * semantic-governance columns on ontology entities / relationships, planning + governance columns on
    capabilities, ownership/status on playbooks and a playbook version history;
  * studio_artifacts (versioned SME registry items) and studio_audit (append-only audit trail);
  * analysis_plans / plan_steps (persisted plans with lifecycle and step-level status);
  * sandbox_executions (secure Python audit), capability_gaps, agent_observations, eval_runs / eval_results.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c3d9e1f2a7b4"
down_revision: Union[str, Sequence[str], None] = "a40a869f52c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, server_default=None if nullable else sa.text("now()"))


def upgrade() -> None:
    # ---- existing tables
    op.add_column("ontology_entities", sa.Column("sensitivity", sa.String(30), nullable=False, server_default="internal"))
    op.add_column("ontology_entities", sa.Column("source_systems", JSONB, nullable=False, server_default="[]"))
    op.add_column("ontology_entities", sa.Column("data_quality", JSONB, nullable=False, server_default="{}"))
    op.add_column("ontology_entities", sa.Column("owner", sa.String(200), nullable=False, server_default=""))

    op.add_column("ontology_relationships", sa.Column("business_meaning", sa.Text(), nullable=False, server_default=""))
    op.add_column("ontology_relationships", sa.Column("directionality", sa.String(20), nullable=False, server_default="directed"))
    op.add_column("ontology_relationships", sa.Column("retrieval_strategy", sa.String(30), nullable=False, server_default="sql_join"))
    op.add_column("ontology_relationships", sa.Column("validation_rules", JSONB, nullable=False, server_default="[]"))

    op.add_column("capabilities", sa.Column("category", sa.String(30), nullable=False, server_default="descriptive"))
    op.add_column("capabilities", sa.Column("required_metrics", JSONB, nullable=False, server_default="[]"))
    op.add_column("capabilities", sa.Column("python_requirements", JSONB, nullable=False, server_default="{}"))
    op.add_column("capabilities", sa.Column("evidence_requirements", JSONB, nullable=False, server_default="[]"))
    op.add_column("capabilities", sa.Column("validation_criteria", JSONB, nullable=False, server_default="[]"))
    op.add_column("capabilities", sa.Column("follow_ups", JSONB, nullable=False, server_default="[]"))
    op.add_column("capabilities", sa.Column("output_schema", sa.String(100), nullable=True))
    op.add_column("capabilities", sa.Column("owner", sa.String(200), nullable=False, server_default=""))
    op.add_column("capabilities", sa.Column("approval_status", sa.String(20), nullable=False, server_default="published"))

    op.add_column("playbooks", sa.Column("owner", sa.String(200), nullable=False, server_default=""))
    op.add_column("playbooks", sa.Column("status", sa.String(20), nullable=False, server_default="published"))

    op.create_table(
        "playbook_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("playbook_key", sa.String(100), sa.ForeignKey("playbooks.key", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("change_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(200), nullable=False, server_default="system"),
        _ts("created_at"),
    )

    # ---- studio registries
    op.create_table(
        "studio_artifacts",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("kind", sa.String(40), nullable=False, index=True),
        sa.Column("key", sa.String(150), nullable=False, index=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("domain", sa.String(64), nullable=True, index=True),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("spec", JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft", index=True),
        sa.Column("owner", sa.String(200), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(200), nullable=False, server_default="system"),
        sa.Column("change_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("validation", JSONB, nullable=False, server_default="{}"),
        sa.Column("last_test", JSONB, nullable=False, server_default="{}"),
        sa.Column("approved_by", sa.String(200), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("kind", "key", "version"),
    )
    op.create_table(
        "studio_audit",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        _ts("at"),
        sa.Column("actor", sa.String(200), nullable=False, server_default="system"),
        sa.Column("role", sa.String(50), nullable=False, server_default="system"),
        sa.Column("action", sa.String(60), nullable=False, index=True),
        sa.Column("kind", sa.String(40), nullable=False, index=True),
        sa.Column("key", sa.String(150), nullable=False, index=True),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("investigation_id", sa.String(40), nullable=True, index=True),
        sa.Column("details", JSONB, nullable=False, server_default="{}"),
    )
    op.create_index("ix_studio_audit_at", "studio_audit", ["at"])

    # ---- plans
    op.create_table(
        "analysis_plans",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("investigation_id", sa.String(40), nullable=True, index=True),
        sa.Column("parent_id", sa.String(40), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("question", sa.Text(), nullable=False, server_default=""),
        sa.Column("category", sa.String(30), nullable=False),
        sa.Column("complexity", sa.String(20), nullable=False, server_default="low"),
        sa.Column("status", sa.String(30), nullable=False, server_default="draft", index=True),
        sa.Column("objective", sa.Text(), nullable=False, server_default=""),
        sa.Column("spec", JSONB, nullable=False, server_default="{}"),
        sa.Column("versions", JSONB, nullable=False, server_default="{}"),
        sa.Column("policy", JSONB, nullable=False, server_default="{}"),
        sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("approved_by", sa.String(200), nullable=True),
        sa.Column("history", JSONB, nullable=False, server_default="[]"),
        sa.Column("lineage", JSONB, nullable=False, server_default="{}"),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_table(
        "plan_steps",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("plan_id", sa.String(40), sa.ForeignKey("analysis_plans.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("step_id", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("ref", JSONB, nullable=False, server_default="{}"),
        sa.Column("depends_on", JSONB, nullable=False, server_default="[]"),
        sa.Column("condition", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output", JSONB, nullable=False, server_default="{}"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )

    # ---- sandbox, gaps, observations, evaluation
    op.create_table(
        "sandbox_executions",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("investigation_id", sa.String(40), nullable=True, index=True),
        sa.Column("plan_id", sa.String(40), nullable=True, index=True),
        sa.Column("purpose", sa.Text(), nullable=False, server_default=""),
        sa.Column("code_origin", sa.String(30), nullable=False, server_default="registered"),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("code_sha256", sa.String(64), nullable=False),
        sa.Column("backend", sa.String(20), nullable=False, server_default="subprocess"),
        sa.Column("limits", JSONB, nullable=False, server_default="{}"),
        sa.Column("input_summary", JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("result", JSONB, nullable=False, server_default="{}"),
        sa.Column("stdout", sa.Text(), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        _ts("created_at"),
    )
    op.create_table(
        "capability_gaps",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("investigation_id", sa.String(40), nullable=True, index=True),
        sa.Column("category", sa.String(30), nullable=False, server_default="unsupported"),
        sa.Column("missing", JSONB, nullable=False, server_default="{}"),
        sa.Column("resolution", sa.String(30), nullable=False, server_default="explained_limitation"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("review_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("occurrences", sa.Integer(), nullable=False, server_default="1"),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_table(
        "agent_observations",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("kind", sa.String(40), nullable=False, index=True),
        sa.Column("source", sa.String(30), nullable=False, server_default="evaluation"),
        sa.Column("investigation_id", sa.String(40), nullable=True, index=True),
        sa.Column("eval_run_id", sa.String(40), nullable=True, index=True),
        sa.Column("target_kind", sa.String(40), nullable=True),
        sa.Column("target_key", sa.String(150), nullable=True),
        sa.Column("details", JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("review_note", sa.Text(), nullable=False, server_default=""),
        _ts("created_at"),
    )
    op.create_table(
        "eval_runs",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("label", sa.String(300), nullable=False, server_default=""),
        sa.Column("case_keys", JSONB, nullable=False, server_default="[]"),
        sa.Column("status", sa.String(20), nullable=False, server_default="running"),
        sa.Column("summary", JSONB, nullable=False, server_default="{}"),
        _ts("started_at"),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "eval_results",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("run_id", sa.String(40), sa.ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("case_key", sa.String(150), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("investigation_id", sa.String(40), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("checks", JSONB, nullable=False, server_default="[]"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("query_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("llm_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("versions", JSONB, nullable=False, server_default="{}"),
        sa.Column("error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    for t in ("eval_results", "eval_runs", "agent_observations", "capability_gaps", "sandbox_executions", "plan_steps",
              "analysis_plans", "studio_audit", "studio_artifacts", "playbook_versions"):
        op.drop_table(t)
    for c in ("owner", "status"):
        op.drop_column("playbooks", c)
    for c in ("category", "required_metrics", "python_requirements", "evidence_requirements", "validation_criteria", "follow_ups",
              "output_schema", "owner", "approval_status"):
        op.drop_column("capabilities", c)
    for c in ("business_meaning", "directionality", "retrieval_strategy", "validation_rules"):
        op.drop_column("ontology_relationships", c)
    for c in ("sensitivity", "source_systems", "data_quality", "owner"):
        op.drop_column("ontology_entities", c)
