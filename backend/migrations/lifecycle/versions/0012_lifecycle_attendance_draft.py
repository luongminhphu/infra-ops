"""attendance group mail drafts

Revision ID: 0012_lifecycle
Revises: 0011_lifecycle
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_lifecycle"
down_revision: str | None = "0011_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB()


def upgrade() -> None:
    op.create_table(
        "lifecycle_attendance_draft",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("group_id", sa.String(32), nullable=False),
        sa.Column("group_name", sa.String(100), nullable=False),
        sa.Column("to", JSONB, nullable=False, server_default="[]"),
        sa.Column("cc", JSONB, nullable=False, server_default="[]"),
        sa.Column("subject", sa.String(300), nullable=False, server_default=""),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("file_id", postgresql.UUID(as_uuid=True)),
        sa.Column("filename", sa.String(200), nullable=False, server_default=""),
        sa.Column("employee_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("missing_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("warnings", JSONB, nullable=False, server_default="[]"),
        sa.Column("synced_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("status_detail", sa.String(500), nullable=False, server_default=""),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.String(320), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("downloaded_at", sa.DateTime(timezone=True)),
        sa.Column("downloaded_by", sa.String(320)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("sent_by", sa.String(320)),
        sa.Column("sent_via", sa.String(8)),
        sa.Column("rejected", JSONB, nullable=False, server_default="[]"),
        sa.UniqueConstraint("period_end", "group_id", name="uq_lifecycle_att_draft_period_group"),
    )
    op.create_index("ix_lifecycle_att_draft_status", "lifecycle_attendance_draft", ["status"])


def downgrade() -> None:
    op.drop_index("ix_lifecycle_att_draft_status", table_name="lifecycle_attendance_draft")
    op.drop_table("lifecycle_attendance_draft")
