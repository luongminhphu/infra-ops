"""Phase 79 T-06b: dry-run list, report and Excel export (effects seeded directly)."""

from __future__ import annotations

import io

from openpyxl import load_workbook
from sqlalchemy import select

from app.core.audit.models import AuditLog
from app.core.db import get_sessionmaker
from app.core.workflow.models import DryRunEffect, Job
from tests.test_dryrun_api import OPER, SUP, URL, _sup, env  # noqa: F401  (fixture)
from tests.test_dryrun_e2e_title_change import tidy  # noqa: F401  (fixture env depends on)
from tests.test_workflows import systems  # noqa: F401  (fixture env depends on)
from tests.test_workload import _user

SCOPED = "dry-scoped@test.local"


async def _seed(jid: str) -> None:
    async with get_sessionmaker()() as s:
        job = await s.get(Job, jid, execution_options={"include_dry_run": True})
        assert job is not None
        step = job.steps[0].key
        rows = [
            ("active_directory", "add", "CN=An,OU=Users", {"title": "=cmd()"}, False, ""),
            ("msgraph", "PATCH /users/x", "users/x", {"accountEnabled": False}, True, "Giả định đồng bộ"),
            ("exchange", "warning", "", {}, False, "Thiếu khoá"),
            ("active_directory", "modify", "CN=An,OU=Users", {"x": 1}, False, ""),
        ]
        for i, (system, op, target, payload, assume, note) in enumerate(rows, 1):
            s.add(
                DryRunEffect(
                    job_id=job.id, seq=i, step_key=step, system=system, op=op, target=target,
                    payload=payload, response={}, assumption=assume, note=note,
                )
            )  # fmt: skip
        await s.commit()


async def test_list_scope_and_report(env, client) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    admin = env
    sup = await _sup(client)
    j1 = (await sup.post(URL, json={"request_id": "9101"})).json()["id"]
    j2 = (await sup.post(URL, json={"request_id": "9102"})).json()["id"]
    await _seed(j1)

    rows = (await sup.get("/api/core/dry-runs")).json()
    ids = [r["id"] for r in rows]
    assert ids.index(j2) < ids.index(j1)  # newest first
    one = next(r for r in rows if r["id"] == j1)
    assert one["effects"] == 3 and one["warnings"] == 1 and one["status"] == "draft"
    assert one["created_by"] == SUP and len(one["created_at"]) == 16 and one["closed_at"] is None
    assert [r["id"] for r in (await sup.get("/api/core/dry-runs?status=completed")).json()] == []

    # execute but not view_all: only my own (created_by) dry runs
    perms = ["core.workflow.dry_run", "lifecycle.job.view", "lifecycle.job.execute"]
    r = await admin.post("/api/core/roles", json={"code": "dr_exec", "name": "x", "permissions": perms})
    assert r.status_code == 201, r.text
    await _user(admin, "dr_exec", SCOPED)
    async with get_sessionmaker()() as s:
        j = await s.get(Job, j2, execution_options={"include_dry_run": True})
        assert j is not None
        j.created_by, j.assignee_user_id, j.assignee_name = SCOPED, None, None
        await s.commit()
    scoped = await client.login(SCOPED)
    assert [r["id"] for r in (await scoped.get("/api/core/dry-runs")).json()] == [j2]
    await client.login(OPER)
    assert (await client.get("/api/core/dry-runs")).status_code == 403

    sup = await _sup(client)
    rep = (await sup.get(f"/api/core/jobs/{j1}/dry-run-report")).json()
    assert rep["job"]["id"] == j1 and rep["steps"] and rep["steps"][0]["key"]
    by = {g["system"]: g for g in rep["systems"]}
    assert [g["system"] for g in rep["systems"]] == ["active_directory", "msgraph", "exchange"]
    assert by["active_directory"]["label"] == "Active Directory"
    assert by["msgraph"]["label"] == "Microsoft 365 (Entra)"
    assert [e["kind"] for e in by["active_directory"]["effects"]] == ["write", "write"]
    assert by["msgraph"]["effects"][0]["kind"] == "assumption"
    assert by["exchange"]["effects"][0]["kind"] == "warning"
    assert by["active_directory"]["effects"][0]["step_title"]
    assert len(rep["notes"]) == 3 and "khoá Read dùng chung" in rep["notes"][0]

    await client.login(OPER)
    assert (await client.get(f"/api/core/jobs/{j1}/dry-run-report")).status_code == 404
    assert (await client.get(f"/api/core/jobs/{j1}/dry-run-report.xlsx")).status_code == 404


async def test_report_of_a_real_job_is_404(env, client) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    sup = await _sup(client)
    r = await sup.post("/api/lifecycle/jobs", json={"request_id": "9101"})
    assert r.status_code in (200, 201), r.text
    jid = r.json()["id"]
    for suffix in ("", ".xlsx"):
        resp = await sup.get(f"/api/core/jobs/{jid}/dry-run-report{suffix}")
        assert resp.status_code == 404 and resp.json()["error"]["code"] == "not_dry_run"


async def test_xlsx_export(env, client) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    sup = await _sup(client)
    jid = (await sup.post(URL, json={"request_id": "9101"})).json()["id"]
    await _seed(jid)
    r = await sup.get(f"/api/core/jobs/{jid}/dry-run-report.xlsx")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws is not None
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][:3] == ("Hệ thống", "Bước", "Loại") and rows[0][5] == "Chi tiết"
    assert len(rows) == 5
    assert rows[1][0] == "Active Directory" and rows[2][2] == "Giả định" and rows[3][2] == "Cảnh báo"
    assert rows[1][5] == '{"title": "=cmd()"}'  # JSON starts with "{": no formula risk, kept as is
    async with get_sessionmaker()() as s:
        logs = (await s.scalars(select(AuditLog).where(AuditLog.action == "workflow.dry_run_exported"))).all()
        assert any(a.target_id == jid and a.target_label.startswith("[CHẠY THỬ] ") for a in logs)


async def test_xlsx_strips_control_characters(env, client) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    sup = await _sup(client)
    jid = (await sup.post(URL, json={"request_id": "9101"})).json()["id"]
    async with get_sessionmaker()() as s:
        job = await s.get(Job, jid, execution_options={"include_dry_run": True})
        assert job is not None
        s.add(
            DryRunEffect(
                job_id=job.id, seq=1, step_key=job.steps[0].key, system="sdp", op="add", target="t\x07x",
                payload={}, response={}, assumption=False, note="a\x1fb\tc",
            )
        )  # fmt: skip
        await s.commit()
    r = await sup.get(f"/api/core/jobs/{jid}/dry-run-report.xlsx")
    assert r.status_code == 200, r.text
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws is not None
    row = list(ws.iter_rows(values_only=True))[1]
    assert row[4] == "tx" and row[6] == "ab\tc"
