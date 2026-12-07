"""Analytical perspectives on capabilities: descriptive, diagnostic, predictive and prescriptive, with the metadata each needs.

Revision ID: c4d5e6f7a8b9
Revises: b2c3d4e5f6a7
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4d5e6f7a8b9"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_LISTS = ("analytics_perspectives", "business_questions", "limitations", "confidence_requirements")


def upgrade() -> None:
    op.add_column("capabilities", sa.Column("analytics_type", sa.String(20), nullable=False, server_default="descriptive"))
    for c in JSON_LISTS:
        op.add_column("capabilities", sa.Column(c, postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.add_column("capabilities", sa.Column("history_requirements", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.execute("UPDATE capabilities SET analytics_type = 'diagnostic' WHERE category = 'diagnostic'")


def downgrade() -> None:
    for c in ("history_requirements", *JSON_LISTS, "analytics_type"):
        op.drop_column("capabilities", c)
