"""Security Context Management: validity window and retirement on governed registry versions

Security context definitions are a Studio registry kind (`security_context`); their category, conditions, scope and
guidance live in the version's spec. This adds what the lifecycle needs as real columns: the effective window
(agents ignore a published version outside it) and who retired a version and when.

Revision ID: e7f1a2b3c4d5
Revises: d5e8a1b2c3f4
Create Date: 2026-12-05 06:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e7f1a2b3c4d5"
down_revision: Union[str, Sequence[str], None] = "d5e8a1b2c3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("studio_artifacts", sa.Column("effective_from", sa.Date(), nullable=True))
    op.add_column("studio_artifacts", sa.Column("effective_to", sa.Date(), nullable=True))
    op.add_column("studio_artifacts", sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("studio_artifacts", sa.Column("retired_by", sa.String(200), nullable=True))
    op.create_index("ix_studio_artifacts_kind_status", "studio_artifacts", ["kind", "status"])


def downgrade() -> None:
    op.drop_index("ix_studio_artifacts_kind_status", table_name="studio_artifacts")
    for c in ("retired_by", "retired_at", "effective_to", "effective_from"):
        op.drop_column("studio_artifacts", c)
