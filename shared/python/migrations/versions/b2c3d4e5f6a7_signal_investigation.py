"""Evidence-backed signal investigation: evidence packages, investigation branches, signal links and drill-down runs

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-06 10:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

J = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    for col in ("branch_id", "parent_id"):
        op.add_column("investigations", sa.Column(col, sa.String(40), nullable=True))
        op.create_index(f"ix_investigations_{col}", "investigations", [col])
    for col in ("parent_id", "branch_id", "root_investigation_id"):
        op.add_column("insights", sa.Column(col, sa.String(40), nullable=True))
        op.create_index(f"ix_insights_{col}", "insights", [col])
    op.create_table(
        "signal_evidence",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("signal_id", sa.String(40), sa.ForeignKey("insights.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("investigation_id", sa.String(40), nullable=False),
        sa.Column("domain", sa.String(64), nullable=False, server_default=""),
        sa.Column("entity_key", sa.String(120), nullable=False, server_default=""),
        *[sa.Column(c, J, nullable=False, server_default=d) for c, d in (
            ("entities", "[]"), ("record_ref", "{}"), ("metrics", "[]"), ("time_window", "{}"), ("filters", "{}"), ("detection", "{}"),
            ("queries", "[]"), ("provenance", "{}"), ("versions", "{}"), ("statements", "{}"), ("sample", "{}"))],
        sa.Column("completeness", sa.Float, nullable=False, server_default="1"),
        sa.Column("confidence", sa.Float, nullable=False, server_default="0.5"),
        sa.Column("fingerprint", sa.String(64), nullable=False, server_default=""),
        sa.Column("revalidation", J, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_signal_evidence_signal_id", "signal_evidence", ["signal_id"])
    op.create_index("ix_signal_evidence_investigation_id", "signal_evidence", ["investigation_id"])
    op.create_table(
        "investigation_branches",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("conversation_id", sa.String(40), nullable=True),
        sa.Column("signal_id", sa.String(40), sa.ForeignKey("insights.id", ondelete="CASCADE"), nullable=False),
        sa.Column("root_investigation_id", sa.String(40), nullable=False),
        sa.Column("title", sa.Text, nullable=False, server_default=""),
        sa.Column("entity_key", sa.String(120), nullable=False, server_default=""),
        sa.Column("entity_ids", J, nullable=False, server_default="[]"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("turns", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_question", sa.Text, nullable=False, server_default=""),
        sa.Column("created_by", sa.String(200), nullable=False, server_default="user"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("conversation_id", "signal_id", name="uq_branch_conversation_signal"),
    )
    for c in ("conversation_id", "signal_id", "root_investigation_id"):
        op.create_index(f"ix_investigation_branches_{c}", "investigation_branches", [c])
    op.create_table(
        "signal_links",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("from_signal_id", sa.String(40), sa.ForeignKey("insights.id", ondelete="CASCADE"), nullable=False),
        sa.Column("to_signal_id", sa.String(40), sa.ForeignKey("insights.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("basis", J, nullable=False, server_default="{}"),
        sa.Column("investigation_id", sa.String(40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_signal_links_from_signal_id", "signal_links", ["from_signal_id"])
    op.create_index("ix_signal_links_to_signal_id", "signal_links", ["to_signal_id"])


def downgrade() -> None:
    op.drop_table("signal_links")
    op.drop_table("investigation_branches")
    op.drop_table("signal_evidence")
    for col in ("parent_id", "branch_id", "root_investigation_id"):
        op.drop_index(f"ix_insights_{col}", "insights")
        op.drop_column("insights", col)
    for col in ("branch_id", "parent_id"):
        op.drop_index(f"ix_investigations_{col}", "investigations")
        op.drop_column("investigations", col)
