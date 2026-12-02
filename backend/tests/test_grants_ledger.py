"""Grant ledger API (Phase 85): list, classify, tick, reconcile, export, next action."""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime

import pytest
from openpyxl import load_workbook
from sqlalchemy import delete, select

from app.core.audit.models import AuditLog
from app.core.db import get_sessionmaker
from app.core.documents.models import Document
from app.modules.lifecycle.models import AssetMovement, SyncRun

G = "/api/lifecycle/grants"
M = "2031-03"
EMP = "ZZGL01"


@pytest.fixture(autouse=True)
async def _clean():  # type: ignore[no-untyped-def]
    async def wipe() -> None:
        async with get_sessionmaker()() as s:
            await s.execute(delete(AssetMovement).where(AssetMovement.asset_id.like("glx%")))
            await s.execute(delete(Document).where(Document.subject_key == EMP))
            await s.commit()

    await wipe()
    yield
    await wipe()


async def _login(admin, client, upn: str, role: str):  # type: ignore[no-untyped-def]
    roles = {x["code"]: x["id"] for x in (await admin.get("/api/core/roles")).json()}
    if upn not in {u["upn"] for u in (await admin.get("/api/core/users")).json()}:
        r = await admin.post(
            "/api/core/users", json={"upn": upn, "display_name": upn, "role_ids": [roles[role]]}
        )
        assert r.status_code == 201, r.text
    await client.login(upn)
    return client


async def _add(asset: str, at: datetime, direction: str = "handover", **kw) -> int:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:
        r = AssetMovement(
            at=at,
            at_source="detected",
            direction=direction,
            asset_id=asset,
            asset_name=f"PC {asset}",
            asset_tag=f"TAG-{asset}",
            employee_id=EMP,
            person_name="=Bình",
            source="sync",
            **kw,
        )
        s.add(r)
        await s.commit()
        return r.id


def _at(d: int = 10) -> datetime:
    return datetime(2031, 3, d, 5, 0, tzinfo=UTC)


async def _audit(action: str) -> list[AuditLog]:
    async with get_sessionmaker()() as s:
        return list(
            (await s.scalars(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id))).all()
        )


async def test_month_boundary_and_job_visibility(admin, client) -> None:  # type: ignore[no-untyped-def]
    # 28/02/2031 17:30Z = 01/03 00:30 in Vietnam -> March; 31/03 17:30Z = April
    a = await _add("glx1", datetime(2031, 2, 28, 17, 30, tzinfo=UTC))
    await _add("glx2", datetime(2031, 3, 31, 17, 30, tzinfo=UTC))
    j = (await admin.get(f"{G}/movements", params={"month": M})).json()
    assert [i["id"] for i in j["items"]] == [a] and j["summary"]["unclassified"] == 1
    assert "job_id" in j["items"][0] and j["items"][0]["status"]["complete"] is False
    await _login(admin, client, "gl-op@test.local", "operator")  # viewer holds job.view_all
    v = (await client.get(f"{G}/movements", params={"month": M})).json()
    assert "job_id" not in v["items"][0] and "document_number" not in v["items"][0]
    assert (await client.get(f"{G}/movements", params={"month": "x"})).status_code == 400
    assert (await client.get(f"{G}/movements", params={"month": M, "status": "missing"})).json()["items"]


async def test_permissions(admin, client) -> None:  # type: ignore[no-untyped-def]
    rid = await _add("glx3", _at())
    await _login(admin, client, "gl-viewer@test.local", "viewer")
    assert (await client.put(f"{G}/movements/{rid}/type", json={"type_key": "adhoc"})).status_code == 403
    assert (
        await client.put(f"{G}/movements/{rid}/checks/approval:it_manager", json={"done": True})
    ).status_code == 403
    await _login(admin, client, "gl-op@test.local", "operator")
    assert (await client.post(f"{G}/reconcile", json={"ids": [rid], "note": "x"})).status_code == 403
    assert (await client.post(f"{G}/movements/{rid}/unreconcile", json={"note": "x"})).status_code == 403
    assert (await client.put(f"{G}/movements/{rid}/type", json={"type_key": "adhoc"})).status_code == 200


async def test_classify_tick_reconcile_flow(admin, client) -> None:  # type: ignore[no-untyped-def]
    rid = await _add("glx4", _at(), request_ref="77")
    r = await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "onboarding"})
    assert r.status_code == 200 and r.json()["type_auto"] is False
    assert (await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "nope"})).status_code == 400
    # auto item (RTR via request_ref) is already done; asset_tag is manual-only
    st = (await admin.get(f"{G}/movements", params={"month": M})).json()["items"][0]["status"]
    by = {i["key"]: i for i in st["items"]}
    assert by["evidence:rtr"]["via"] == "auto" and by["approval:hrd"]["via"] == "none"
    assert (await admin.put(f"{G}/movements/{rid}/checks/bogus:x", json={"done": True})).status_code == 400
    # manual tick of an auto item needs a note
    assert (
        await admin.put(f"{G}/movements/{rid}/checks/evidence:handover_signed", json={"done": True})
    ).status_code == 400
    ok = await admin.put(
        f"{G}/movements/{rid}/checks/evidence:handover_signed", json={"done": True, "note": "ticket 5"}
    )
    assert ok.status_code == 200
    await admin.put(f"{G}/movements/{rid}/checks/approval:hrd", json={"done": True})
    await admin.put(f"{G}/movements/{rid}/checks/approval:hrd", json={"done": False})  # untick
    assert (
        "approval:hrd"
        not in (
            await admin.put(f"{G}/movements/{rid}/checks/approval:it_manager", json={"done": True})
        ).json()["checks"]
    )
    assert len(await _audit("lifecycle.grant_check_set")) >= 4
    # changing type drops the checks
    await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "adhoc"})
    cl = [a for a in await _audit("lifecycle.grant_classified") if a.target_id == str(rid)][-1]
    assert cl.after["checks_removed"] == 2
    assert set(cl.before["checks"]) == {"evidence:handover_signed", "approval:it_manager"}
    # reconcile: missing rows need a note
    bad = await admin.post(f"{G}/reconcile", json={"ids": [rid], "note": " "})
    assert bad.status_code == 400 and bad.json()["error"]["details"]["ids"] == [rid]
    r = await admin.post(f"{G}/reconcile", json={"ids": [rid], "note": "Finance đã xem"})
    assert r.json() == {"reconciled": 1, "missing_rows": 1}
    async with get_sessionmaker()() as s:
        row = await s.get(AssetMovement, rid)
        assert row.reconciled_by == "admin@test.local" and row.reconcile_snapshot["type_key"] == "adhoc"
    assert (await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "exception"})).status_code == 409
    c = await admin.put(f"{G}/movements/{rid}/checks/approval:it_manager", json={"done": True})
    assert c.status_code == 409 and c.json()["error"]["code"] == "grant_reconciled"
    assert (await admin.post(f"{G}/reconcile", json={"ids": [rid], "note": "again"})).json()[
        "reconciled"
    ] == 0
    assert (await admin.post(f"{G}/movements/{rid}/unreconcile", json={"note": ""})).status_code == 422
    assert (await admin.post(f"{G}/movements/{rid}/unreconcile", json={"note": "sai"})).status_code == 200
    assert (await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "exception"})).status_code == 200
    un = (await _audit("lifecycle.grant_unreconciled"))[-1]
    assert un.before["reconcile_snapshot"]["type_key"] == "adhoc"
    assert (await _audit("lifecycle.grant_reconciled"))[-1].after["missing_rows"] == 1


async def test_signed_document_makes_auto_item_done(admin) -> None:  # type: ignore[no-untyped-def]
    rid = await _add("glx5", _at(), type_key="adhoc")
    ret = await _add("glx5", _at(11), "return")
    async with get_sessionmaker()() as s:
        for kind, number, st in (
            ("lifecycle.handover", "ZZ-BB-1", "signed"),
            ("lifecycle.return", "ZZ-TH-1", "finalized"),
        ):
            s.add(
                Document(
                    kind=kind, module_id="lifecycle", status=st, number=number, subject_key=EMP,
                    data={"assets": [{"sdp_asset_id": "glx5"}]}, created_by="t",
                )
            )  # fmt: skip
        await s.commit()
    items = {i["id"]: i for i in (await admin.get(f"{G}/movements", params={"month": M})).json()["items"]}
    ev = {i["key"]: i for i in items[rid]["status"]["items"]}
    assert ev["evidence:handover_signed"]["via"] == "auto" and items[rid]["document_number"] == "ZZ-BB-1"
    assert items[ret]["status"]["complete"] is False  # return document not signed yet


async def test_export_and_next_action(admin, client) -> None:  # type: ignore[no-untyped-def]
    await _add("glx6", _at(), type_key="adhoc")
    r = await admin.get(f"{G}/movements/export", params={"month": M})
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][0] == "Ngày" and rows[1][0] == "10/03/2031" and rows[1][2] == "Bổ sung"
    assert rows[1][7] == "'=Bình" and str(rows[1][10]).startswith("Thiếu")
    assert (await _audit("lifecycle.grant_exported"))[-1].after == {"rows": 1}
    # next action: only for someone who may classify, only while something is unclassified
    now = datetime.now(UTC)
    await _add("glx7", now)
    await _login(admin, client, "gl-op@test.local", "operator")
    items = (await client.get("/api/core/me/next")).json()["items"]
    assert any(i["key"] == "lifecycle.grants.unclassified" for i in items)
    await _login(admin, client, "gl-viewer@test.local", "viewer")
    items = (await client.get("/api/core/me/next")).json().get("items", [])
    assert not any(i["key"] == "lifecycle.grants.unclassified" for i in items)
    await _login(admin, client, "gl-op@test.local", "operator")
    hrefs = [
        i["href"]
        for i in (await client.get("/api/core/me/next")).json()["items"]
        if i["key"] == "lifecycle.grants.unclassified"
    ]
    assert re.search(r"&month=\d{4}-\d{2}$", hrefs[0])


async def test_reconcile_many_rows_audit_and_frozen_status(admin) -> None:  # type: ignore[no-untyped-def]
    ids = [await _add(f"glxb{i}", _at(), type_key="adhoc") for i in range(120)]
    r = await admin.post(f"{G}/reconcile", json={"ids": ids, "note": "bulk"})
    assert r.status_code == 200, r.text
    a = next(x for x in await _audit("lifecycle.grant_reconciled") if ids[0] in x.after["ids"])
    assert a.target_id == M and len(a.after["ids"]) == 120 and str(ids[0]) in a.after["snapshots"]

    def get(items: list[dict]) -> dict:  # type: ignore[type-arg]
        return next(i for i in items if i["id"] == ids[0])

    before = get((await admin.get(f"{G}/movements", params={"month": M})).json()["items"])["status"]
    assert before["frozen"] is True
    async with get_sessionmaker()() as s:  # new evidence after the period was closed
        s.add(
            Document(
                kind="lifecycle.handover", module_id="lifecycle", status="signed", number="ZZ-BB-9",
                subject_key=EMP, data={"assets": [{"sdp_asset_id": "glxb0"}]}, created_by="t",
                signed_at=datetime(2031, 3, 20, tzinfo=UTC),
            )
        )  # fmt: skip
        await s.commit()
    after = get((await admin.get(f"{G}/movements", params={"month": M})).json()["items"])["status"]
    assert after == before


async def test_old_document_is_not_reused_for_a_reissue(admin) -> None:  # type: ignore[no-untyped-def]
    from app.modules.lifecycle.grants_api import _documents

    h1 = await _add("glx8", datetime(2031, 1, 10, 5, tzinfo=UTC), type_key="adhoc")
    await _add("glx8", datetime(2031, 2, 10, 5, tzinfo=UTC), "return")
    h2 = await _add("glx8", datetime(2031, 6, 10, 5, tzinfo=UTC), type_key="adhoc")
    async with get_sessionmaker()() as s:
        s.add(
            Document(
                kind="lifecycle.handover", module_id="lifecycle", status="signed", number="ZZ-BB-OLD",
                subject_key=EMP, data={"assets": [{"sdp_asset_id": "glx8"}]}, created_by="t",
                signed_at=datetime(2031, 1, 11, tzinfo=UTC),
            )
        )  # fmt: skip
        await s.commit()
        rows = list((await s.scalars(select(AssetMovement).where(AssetMovement.asset_id == "glx8"))).all())
        got = await _documents(s, rows)
    assert got[h1] == "ZZ-BB-OLD" and got[h2] is None


async def test_frozen_document_new_rows_and_ledger_warning(admin) -> None:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:
        s.add(
            Document(
                kind="lifecycle.handover", module_id="lifecycle", status="signed", number="ZZ-BB-1",
                subject_key=EMP, data={"assets": [{"sdp_asset_id": "glxw1"}]}, created_by="t",
                signed_at=datetime(2031, 3, 5, tzinfo=UTC),
            )
        )  # fmt: skip
        await s.commit()
    first = await _add("glxw1", _at(), type_key="adhoc")
    await admin.post(f"{G}/reconcile", json={"ids": [first], "note": "ok"})
    late = await _add("glxw2", _at())
    async with get_sessionmaker()() as s:
        await s.execute(delete(Document).where(Document.subject_key == EMP))
        run = SyncRun(
            trigger="scheduled", status="partial", stats={}, notes=[],
            errors={"movements": "Không ghi được sổ bàn giao – xem log."},
            started_at=datetime(2099, 1, 1, tzinfo=UTC), finished_at=datetime(2099, 1, 1, tzinfo=UTC),
        )  # fmt: skip
        s.add(run)
        await s.commit()
        run_id = run.id
    try:
        j = (await admin.get(f"{G}/movements", params={"month": M})).json()
    finally:
        async with get_sessionmaker()() as s:
            await s.execute(delete(SyncRun).where(SyncRun.id == run_id))
            await s.commit()
    by = {i["id"]: i for i in j["items"]}
    assert by[first]["document_number"] == "ZZ-BB-1" and by[first]["type_name"]
    assert by[late]["document_number"] is None
    assert j["summary"]["new_after_reconcile"] == 1
    assert j["ledger_warning"] == "Không ghi được sổ bàn giao – xem log."
