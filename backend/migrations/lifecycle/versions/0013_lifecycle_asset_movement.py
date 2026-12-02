"""handover ledger (asset movements)

Revision ID: 0013_lifecycle
Revises: 0012_lifecycle
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_lifecycle"
down_revision: str | None = "0012_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "lifecycle_asset_movement"


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("at_source", sa.String(16), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("asset_id", sa.String(64), nullable=False),
        sa.Column("asset_name", sa.String(256)),
        sa.Column("asset_tag", sa.String(128)),
        sa.Column("product_type", sa.String(128)),
        sa.Column("fa_code", sa.String(128)),
        sa.Column("sdp_user_id", sa.String(64)),
        sa.Column("employee_id", sa.String(32)),
        sa.Column("person_name", sa.String(256)),
        sa.Column("source", sa.String(8), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("core_job.id", ondelete="SET NULL")),
        sa.Column("sync_run_id", postgresql.UUID(as_uuid=True)),
        sa.Column("request_ref", sa.String(64)),
        sa.Column("type_key", sa.String(32)),
        sa.Column("type_auto", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("checks", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("reconciled_by", sa.String(320)),
        sa.Column("reconciled_at", sa.DateTime(timezone=True)),
        sa.Column("reconcile_note", sa.String(1000), nullable=False, server_default=""),
        sa.Column("reconcile_snapshot", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "direction in ('handover','return')", name="ck_lifecycle_asset_movement_direction"
        ),
        sa.CheckConstraint("source in ('job','sync')", name="ck_lifecycle_asset_movement_source"),
        sa.CheckConstraint(
            "at_source in ('job','sdp_updated','detected')", name="ck_lifecycle_asset_movement_at_source"
        ),
    )
    op.create_index("ix_lifecycle_asset_movement_asset", T, ["asset_id", "created_at"])
    op.create_index("ix_lifecycle_asset_movement_at", T, ["at"])
    op.create_index("ix_lifecycle_asset_movement_job", T, ["job_id"])


def downgrade() -> None:
    op.drop_table(T)
