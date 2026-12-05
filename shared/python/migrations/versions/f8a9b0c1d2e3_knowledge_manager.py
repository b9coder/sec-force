"""Security Knowledge Manager: workspace sessions, messages and governed multi-component change sets

The Knowledge Manager does not store knowledge itself: drafted records are Studio registry versions (or staged ontology
changes applied by the same approval workflow). These tables hold the conversation and the change set that groups,
orders and tracks those drafts through validation, approval and publishing.

Revision ID: f8a9b0c1d2e3
Revises: e7f1a2b3c4d5
Create Date: 2026-12-05 07:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f8a9b0c1d2e3"
down_revision: Union[str, Sequence[str], None] = "e7f1a2b3c4d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, server_default=None if nullable else sa.text("now()"))


def upgrade() -> None:
    op.create_table(
        "km_sessions",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("owner", sa.String(200), nullable=False),
        sa.Column("domain", sa.String(64), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("state", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at"), _ts("updated_at"),
    )
    op.create_index("ix_km_sessions_owner", "km_sessions", ["owner"])
    op.create_table(
        "km_messages",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("session_id", sa.String(40), sa.ForeignKey("km_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("meta", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at"),
    )
    op.create_index("ix_km_messages_session_id", "km_messages", ["session_id"])
    op.create_index("ix_km_messages_created_at", "km_messages", ["created_at"])
    op.create_table(
        "km_change_sets",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("session_id", sa.String(40), sa.ForeignKey("km_sessions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False, server_default=""),
        sa.Column("domain", sa.String(64), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="proposed"),
        sa.Column("created_by", sa.String(200), nullable=False, server_default="system"),
        sa.Column("submitted_by", sa.String(200), nullable=True),
        sa.Column("approved_by", sa.String(200), nullable=True),
        sa.Column("published_by", sa.String(200), nullable=True),
        sa.Column("validation", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("history", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        _ts("created_at"), _ts("updated_at"),
    )
    op.create_index("ix_km_change_sets_session_id", "km_change_sets", ["session_id"])
    op.create_index("ix_km_change_sets_status", "km_change_sets", ["status"])
    op.create_table(
        "km_change_items",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("change_set_id", sa.String(40), sa.ForeignKey("km_change_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("component", sa.String(40), nullable=False),
        sa.Column("target_kind", sa.String(40), nullable=False),
        sa.Column("target_key", sa.String(200), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="planned"),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("depends_on", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("proposed", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("provenance", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("artifact_version", sa.Integer(), nullable=True),
        sa.Column("validation", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.Text(), nullable=True),
        _ts("created_at"), _ts("updated_at"),
    )
    op.create_index("ix_km_change_items_change_set_id", "km_change_items", ["change_set_id"])


def downgrade() -> None:
    op.drop_table("km_change_items")
    op.drop_table("km_change_sets")
    op.drop_table("km_messages")
    op.drop_table("km_sessions")
