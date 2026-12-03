"""playbook.guides.run for custom roles (Phase 88)

Running a playbook by employee ID now needs `playbook.guides.run` (not for the viewer role). Roles that could
already open playbooks (`playbook.guides.view`) keep that ability. The migration registers the permission itself,
so start-up adds no further default grants. Downgrade is approximate: it removes the
grant from every non-viewer role that holds `playbook.guides.view`, including ones an admin granted by hand.

Revision ID: 0005_playbook
Revises: 0004_playbook
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_playbook"
down_revision: str | None = "0004_playbook"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODE = "playbook.guides.run"
_HOLDERS = (
    "SELECT r.id FROM core_role r WHERE r.code <> 'viewer' AND EXISTS "
    "(SELECT 1 FROM core_role_permission v WHERE v.role_id = r.id AND v.permission_code = 'playbook.guides.view')"
)


def upgrade_sql() -> list[str]:
    # Register the code first (like sync_permissions would) so start-up does not treat it as new.
    return [
        # Only where the playbook module was already synced: otherwise start-up must still see the code as new and
        # apply the manifest's default roles (fresh database, or playbook enabled later).
        f"INSERT INTO core_permission (code, module_id) SELECT '{CODE}', 'playbook' "  # noqa: S608
        "WHERE EXISTS (SELECT 1 FROM core_permission WHERE code = 'playbook.guides.view') ON CONFLICT DO NOTHING",
        f"INSERT INTO core_role_permission (role_id, permission_code) SELECT h.id, '{CODE}' FROM ({_HOLDERS}) h "  # noqa: S608
        "ON CONFLICT DO NOTHING",
    ]


def downgrade_sql() -> list[str]:
    return [
        f"DELETE FROM core_role_permission WHERE permission_code = '{CODE}' "  # noqa: S608
        f"AND role_id IN ({_HOLDERS})"
    ]


def upgrade() -> None:
    for s in upgrade_sql():
        op.execute(s)


def downgrade() -> None:
    for s in downgrade_sql():
        op.execute(s)
