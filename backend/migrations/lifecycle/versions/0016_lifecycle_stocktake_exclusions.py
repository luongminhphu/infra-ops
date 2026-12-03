"""stocktake exclusions (Phase 89)

What a stocktake left out when it was opened (departments / sites, counts, codes of the excluded assets).

Revision ID: 0016_lifecycle
Revises: 0015_lifecycle
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016_lifecycle"
down_revision: str | None = "0015_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "lifecycle_stocktake",
        sa.Column("exclusions", postgresql.JSONB(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("lifecycle_stocktake", "exclusions")
