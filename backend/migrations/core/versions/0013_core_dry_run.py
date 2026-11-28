"""dry-run jobs: core_job.dry_run and core_dry_run_effect

Revision ID: 0013_core
Revises: 0012_core
Create Date: 2026-11-28 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_core"
down_revision: str | None = "0012_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("core_job", sa.Column("dry_run", sa.Boolean(), server_default="false", nullable=False))
    op.create_index("ix_core_job_dry_run", "core_job", ["dry_run"], postgresql_where=sa.text("dry_run"))
    op.create_table(
        "core_dry_run_effect",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("step_key", sa.String(length=64), nullable=True),
        sa.Column("system", sa.String(length=64), nullable=False),
        sa.Column("op", sa.String(length=128), nullable=False),
        sa.Column("target", sa.String(length=512), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("assumption", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["core_job.id"],
            name=op.f("fk_core_dry_run_effect_job_id_core_job"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_core_dry_run_effect")),
        sa.UniqueConstraint("job_id", "seq", name="uq_core_dry_run_effect_job_seq"),
    )
    op.create_index(op.f("ix_core_dry_run_effect_job_id"), "core_dry_run_effect", ["job_id"])


def downgrade() -> None:
    # A dry-run job must never survive as a real one (older code / worker would run it for real).
    op.execute("DELETE FROM core_job WHERE dry_run")
    op.drop_table("core_dry_run_effect")
    op.drop_index("ix_core_job_dry_run", table_name="core_job")
    op.drop_column("core_job", "dry_run")
