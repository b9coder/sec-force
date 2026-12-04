"""Prompt Library: governed prompts, version history, per-user favorites and usage tracking

Revision ID: d5e8a1b2c3f4
Revises: c3d9e1f2a7b4
Create Date: 2026-12-04 02:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d5e8a1b2c3f4"
down_revision: Union[str, Sequence[str], None] = "c3d9e1f2a7b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, server_default=None if nullable else sa.text("now()"))


def upgrade() -> None:
    op.create_table(
        "prompts",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("key", sa.String(120), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("domain", sa.String(64), nullable=False, server_default="cross_domain"),
        sa.Column("category", sa.String(80), nullable=False, server_default="General"),
        sa.Column("tags", JSONB, nullable=False, server_default="[]"),
        sa.Column("icon", sa.String(40), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("visibility", sa.String(20), nullable=False, server_default="organization"),
        sa.Column("audience_roles", JSONB, nullable=False, server_default="[]"),
        sa.Column("is_featured", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("featured_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _ts("published_at", nullable=True),
        sa.Column("execution_type", sa.String(30), nullable=False, server_default="descriptive"),
        sa.Column("default_time_window", sa.String(20), nullable=True),
        sa.Column("default_filters", JSONB, nullable=False, server_default="{}"),
        sa.Column("expected_outcome", sa.Text(), nullable=False, server_default=""),
        sa.Column("variables", JSONB, nullable=False, server_default="[]"),
        sa.Column("capability_ids", JSONB, nullable=False, server_default="[]"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("owner", sa.String(200), nullable=False, server_default=""),
        sa.Column("approval_status", sa.String(20), nullable=False, server_default="none"),
        sa.Column("created_by", sa.String(200), nullable=False, server_default="system"),
        sa.Column("updated_by", sa.String(200), nullable=False, server_default="system"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_prompts_status"),
    )
    op.create_index("ix_prompts_key", "prompts", ["key"], unique=True)
    op.create_index("ix_prompts_status", "prompts", ["status"])
    op.create_index("ix_prompts_domain", "prompts", ["domain"])
    op.create_index("ix_prompts_category", "prompts", ["category"])
    op.create_index("ix_prompts_library", "prompts", ["status", "is_active", "domain"])
    op.create_index("ix_prompts_featured", "prompts", ["featured_order"], postgresql_where=sa.text("is_featured"))

    op.create_table(
        "prompt_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("prompt_id", sa.String(40), sa.ForeignKey("prompts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("change_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(200), nullable=False, server_default="system"),
        _ts("created_at"),
        sa.UniqueConstraint("prompt_id", "version"),
    )
    op.create_index("ix_prompt_versions_prompt_id", "prompt_versions", ["prompt_id"])

    op.create_table(
        "prompt_favorites",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(200), nullable=False),
        sa.Column("prompt_id", sa.String(40), sa.ForeignKey("prompts.id", ondelete="CASCADE"), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("user_id", "prompt_id", name="uq_prompt_favorites_user_prompt"),
    )
    op.create_index("ix_prompt_favorites_user_id", "prompt_favorites", ["user_id"])
    op.create_index("ix_prompt_favorites_prompt_id", "prompt_favorites", ["prompt_id"])

    op.create_table(
        "prompt_usage",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("prompt_id", sa.String(40), sa.ForeignKey("prompts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("prompt_version", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.String(200), nullable=False),
        sa.Column("conversation_id", sa.String(40), nullable=True),
        sa.Column("investigation_id", sa.String(40), nullable=True),
        sa.Column("domain", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(30), nullable=False, server_default="running"),
        _ts("executed_at"),
    )
    op.create_index("ix_prompt_usage_prompt_id", "prompt_usage", ["prompt_id"])
    op.create_index("ix_prompt_usage_user_id", "prompt_usage", ["user_id"])
    op.create_index("ix_prompt_usage_domain", "prompt_usage", ["domain"])
    op.create_index("ix_prompt_usage_executed_at", "prompt_usage", ["executed_at"])


def downgrade() -> None:
    op.drop_table("prompt_usage")
    op.drop_table("prompt_favorites")
    op.drop_table("prompt_versions")
    op.drop_table("prompts")
