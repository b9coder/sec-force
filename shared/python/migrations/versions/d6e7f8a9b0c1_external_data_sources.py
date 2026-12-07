"""External data sources: configuration and sync state of external intelligence feeds (CISA KEV, FIRST EPSS) and their sync runs.

Revision ID: d6e7f8a9b0c1
Revises: c4d5e6f7a8b9
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d6e7f8a9b0c1"
down_revision: Union[str, Sequence[str], None] = "c4d5e6f7a8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    ts = lambda n: sa.Column(n, sa.DateTime(timezone=True), nullable=True)  # noqa: E731
    op.create_table(
        "external_data_sources",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("provider", sa.String(200), nullable=False, server_default=""),
        sa.Column("url", sa.String(500), nullable=False, server_default=""),
        sa.Column("homepage", sa.String(500), nullable=False, server_default=""),
        sa.Column("data_elements", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("interval_hours", sa.Integer(), nullable=False, server_default="24"),
        sa.Column("run_at", sa.String(5), nullable=True),
        sa.Column("stale_after_hours", sa.Integer(), nullable=False, server_default="48"),
        sa.Column("full_sync_every_days", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("settings", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        ts("last_success_at"), ts("last_attempt_at"), ts("last_full_sync_at"), ts("next_run_at"),
        sa.Column("last_counts", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("source_version", sa.String(100), nullable=True),
        ts("published_at"),
        sa.Column("updated_by", sa.String(200), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "external_source_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("source_key", sa.String(64), sa.ForeignKey("external_data_sources.key", ondelete="CASCADE"), nullable=False),
        sa.Column("trigger", sa.String(20), nullable=False, server_default="scheduled"),
        sa.Column("mode", sa.String(20), nullable=False, server_default="incremental"),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("triggered_by", sa.String(200), nullable=False, server_default="scheduler"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        ts("finished_at"),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        *[sa.Column(c, sa.Integer(), nullable=False, server_default="0") for c in ("retrieved", "inserted", "updated", "unchanged", "removed", "attempts")],
        sa.Column("source_version", sa.String(100), nullable=True),
        ts("published_at"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("logs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.create_index("ix_external_source_runs_source_key", "external_source_runs", ["source_key"])
    op.create_index("ix_external_source_runs_started_at", "external_source_runs", ["started_at"])


def downgrade() -> None:
    op.drop_table("external_source_runs")
    op.drop_table("external_data_sources")
