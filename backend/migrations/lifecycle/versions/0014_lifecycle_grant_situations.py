"""grant situations (Phase 86): ledger type keys move from the six Phase 85 types to configurable situations

Revision ID: 0014_lifecycle
Revises: 0013_lifecycle
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014_lifecycle"
down_revision: str | None = "0013_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Only unreconciled rows change: a reconciled row keeps its old key and is read from its frozen snapshot.
UPGRADE_SQL = (
    """
    UPDATE lifecycle_asset_movement SET type_key = 'a1_stock'
    WHERE reconciled_at IS NULL AND type_key = 'onboarding'
    """,
    """
    UPDATE lifecycle_asset_movement SET type_key = NULL, checks = '{}'::jsonb, type_auto = false
    WHERE reconciled_at IS NULL
      AND type_key IN ('transfer', 'adhoc', 'replacement', 'utilization', 'exception')
    """,
)
# Every row maps back; keys the user created (not one of the six old ones) become unclassified.
DOWNGRADE_SQL = (
    """
    UPDATE lifecycle_asset_movement SET type_key = CASE type_key
        WHEN 'a1_stock' THEN 'onboarding' WHEN 'a2_purchase' THEN 'onboarding'
        WHEN 'b1_adhoc_value' THEN 'adhoc' WHEN 'b2_adhoc_standard' THEN 'adhoc'
        WHEN 'c1_exception_value' THEN 'exception' WHEN 'c2_exception_standard' THEN 'exception'
        WHEN 'c3_reuse_laptop' THEN 'utilization'
        ELSE type_key END
    WHERE type_key IN ('a1_stock', 'a2_purchase', 'b1_adhoc_value', 'b2_adhoc_standard',
                       'c1_exception_value', 'c2_exception_standard', 'c3_reuse_laptop')
    """,
    """
    UPDATE lifecycle_asset_movement SET type_key = NULL, checks = '{}'::jsonb, type_auto = false
    WHERE type_key IS NOT NULL
      AND type_key NOT IN ('onboarding', 'transfer', 'adhoc', 'replacement', 'utilization', 'exception')
    """,
)


def upgrade() -> None:
    for sql in UPGRADE_SQL:
        op.execute(sql)


def downgrade() -> None:
    for sql in DOWNGRADE_SQL:
        op.execute(sql)
