"""Phase 88: the system role viewer keeps the Playbook, the grants matrix and statistics only."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from sqlalchemy import text

from app.core.db import get_sessionmaker
from app.core.modules.registry import load_manifest

MOVED = {
    "lifecycle.job.view",
    "lifecycle.job.view_all",
    "lifecycle.reconciliation.view",
    "lifecycle.documents.view",
    "lifecycle.stocktake.view",
    "lifecycle.stocktake.view_all",
    "workload.tickets.view",
}
KEPT = {
    "core.dashboard.view",
    "playbook.guides.view",
    "lifecycle.grant.view",
    "workload.stats.view",
    "workload.tickets.view_all",
}


def _load(rel: str):  # type: ignore[no-untyped-def]
    path = Path(__file__).parents[1] / "migrations" / rel
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _defaults() -> dict[str, tuple[str, ...]]:
    return {
        p.code: p.default_roles
        for m in ("lifecycle", "workload", "playbook")
        for p in load_manifest(m).permissions
    }


def test_viewer_default_roles() -> None:
    d = _defaults()
    assert not [c for c in MOVED if "viewer" in d[c]]
    assert [c for c in KEPT - {"core.dashboard.view"} if "viewer" not in d[c]] == []
    assert "viewer" not in d["playbook.guides.run"]
    assert set(d["playbook.guides.run"]) == {"manager", "supervisor", "operator"}


async def test_migrations_drop_only_viewer_grants_and_downgrade_is_idempotent(admin) -> None:  # type: ignore[no-untyped-def]
    life = _load("lifecycle/versions/0015_lifecycle_viewer_no_tool_pages.py")
    work = _load("workload/versions/0008_workload_viewer_no_tickets_view.py")
    codes = sorted(set(life.CODES) | set(work.CODES))
    assert set(codes) == MOVED
    await admin.post("/api/core/roles", json={"code": "custom88", "name": "Custom 88", "permissions": codes})
    count = (
        "SELECT r.code, count(*) FROM core_role_permission rp JOIN core_role r ON r.id = rp.role_id "
        "WHERE rp.permission_code = ANY(:codes) AND r.code IN ('viewer', 'operator', 'custom88') GROUP BY r.code"
    )
    async with get_sessionmaker()() as s:
        for role in ("viewer", "operator"):
            await s.execute(
                text(
                    "INSERT INTO core_role_permission (role_id, permission_code) "
                    "SELECT r.id, p.code FROM core_role r CROSS JOIN core_permission p "
                    "WHERE r.code = :role AND p.code = ANY(:codes) ON CONFLICT DO NOTHING"
                ),
                {"role": role, "codes": codes},
            )
        before = dict((await s.execute(text(count), {"codes": codes})).all())
        assert before == {"viewer": 7, "operator": 7, "custom88": 7}
        for sql in life.upgrade_sql() + work.upgrade_sql():
            await s.execute(text(sql))
        after = dict((await s.execute(text(count), {"codes": codes})).all())
        assert after == {"operator": 7, "custom88": 7}
        for _ in range(2):
            for sql in life.downgrade_sql() + work.downgrade_sql():
                await s.execute(text(sql))
        assert dict((await s.execute(text(count), {"codes": codes})).all()) == before
        await s.rollback()
