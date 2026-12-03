"""viewer loses the tool pages (Phase 88)

The system role viewer keeps only the Playbook, the grants matrix, the dashboard and statistics. start-up
`sync_permissions` never revokes, so existing installations drop the grants here. Custom roles are untouched.
Downgrade also re-grants codes an admin removed by hand.

Revision ID: 0015_lifecycle
Revises: 0014_lifecycle
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015_lifecycle"
down_revision: str | None = "0014_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODES = (
    "lifecycle.job.view",
    "lifecycle.job.view_all",
    "lifecycle.reconciliation.view",
    "lifecycle.documents.view",
    "lifecycle.stocktake.view",
    "lifecycle.stocktake.view_all",
)
_IN = ", ".join(f"'{c}'" for c in CODES)


def upgrade_sql() -> list[str]:
    return [
        f"DELETE FROM core_role_permission WHERE permission_code IN ({_IN}) "  # noqa: S608  (module constants)
        "AND role_id IN (SELECT id FROM core_role WHERE code = 'viewer')"
    ]


def downgrade_sql() -> list[str]:
    return [
        "INSERT INTO core_role_permission (role_id, permission_code) "  # noqa: S608  (module constants)
        "SELECT r.id, p.code FROM core_role r CROSS JOIN core_permission p "
        f"WHERE r.code = 'viewer' AND p.code IN ({_IN}) ON CONFLICT DO NOTHING"
    ]


def upgrade() -> None:
    for s in upgrade_sql():
        op.execute(s)


def downgrade() -> None:
    for s in downgrade_sql():
        op.execute(s)
