"""viewer loses workload.tickets.view (Phase 88)

`sync_permissions` never revokes, so existing installations drop the grant here. Custom roles are untouched.
Downgrade also re-grants the code an admin removed by hand.

Revision ID: 0008_workload
Revises: 0007_workload
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_workload"
down_revision: str | None = "0007_workload"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODES = ("workload.tickets.view",)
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
