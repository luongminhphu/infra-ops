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
    assert (await client.get(f"{G}/movements/export", params={"month": M})).status_code == 200
    await _login(
        admin, client, "gl-view@test.local", "viewer"
    )  # Phase 88: viewer sees the matrix, not employee rows
    assert (await client.get(f"{G}/policy")).status_code == 200
    assert (await client.get(f"{G}/movements", params={"month": M})).status_code == 403
    assert (await client.get(f"{G}/movements/export", params={"month": M})).status_code == 403


async def test_finance_reconcile_without_classify_sees_ledger(admin, client) -> None:  # type: ignore[no-untyped-def]
    await _add("glx5", _at())
    r = await admin.post(
        "/api/core/roles",
        json={
            "code": "gl_fin",
            "name": "GL Finance",
            "permissions": ["lifecycle.grant.view", "lifecycle.grant.reconcile"],
        },
    )
    assert r.status_code in (200, 201), r.text
    await _login(admin, client, "gl-fin@test.local", "gl_fin")
    assert (await client.get(f"{G}/movements", params={"month": M})).status_code == 200
    assert (await client.get(f"{G}/movements/export", params={"month": M})).status_code == 200


async def test_permissions(admin, client) -> None:  # type: ignore[no-untyped-def]
    rid = await _add("glx3", _at())
    await _login(admin, client, "gl-viewer@test.local", "viewer")
    assert (
        await client.put(f"{G}/movements/{rid}/type", json={"type_key": "b1_adhoc_value"})
    ).status_code == 403
    assert (
        await client.put(f"{G}/movements/{rid}/checks/approval:it_manager", json={"done": True})
    ).status_code == 403
    await _login(admin, client, "gl-op@test.local", "operator")
    assert (await client.post(f"{G}/reconcile", json={"ids": [rid], "note": "x"})).status_code == 403
    assert (await client.post(f"{G}/movements/{rid}/unreconcile", json={"note": "x"})).status_code == 403
    assert (
        await client.put(f"{G}/movements/{rid}/type", json={"type_key": "b1_adhoc_value"})
    ).status_code == 200


async def test_classify_tick_reconcile_flow(admin, client) -> None:  # type: ignore[no-untyped-def]
    rid = await _add("glx4", _at(), request_ref="77")
    r = await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "a1_stock"})
    assert r.status_code == 200 and r.json()["type_auto"] is False
    assert (await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "nope"})).status_code == 400
    # a Phase 85 key is no longer in the matrix
    assert (await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "adhoc"})).status_code == 400
    # auto item (RTR via request_ref) is already done; asset_tag is manual-only
    st = (await admin.get(f"{G}/movements", params={"month": M})).json()["items"][0]["status"]
    by = {i["key"]: i for i in st["items"]}
    assert by["evidence:rtr"]["via"] == "auto" and by["evidence:asset_tag"]["via"] == "none"
    assert (await admin.put(f"{G}/movements/{rid}/checks/bogus:x", json={"done": True})).status_code == 400
    # manual tick of an auto item needs a note
    assert (
        await admin.put(f"{G}/movements/{rid}/checks/evidence:handover_signed", json={"done": True})
    ).status_code == 400
    ok = await admin.put(
        f"{G}/movements/{rid}/checks/evidence:handover_signed", json={"done": True, "note": "ticket 5"}
    )
    assert ok.status_code == 200
    await admin.put(f"{G}/movements/{rid}/checks/evidence:asset_tag", json={"done": True})
    await admin.put(f"{G}/movements/{rid}/checks/evidence:asset_tag", json={"done": False})  # untick
    assert (
        "evidence:asset_tag"
        in (await admin.put(f"{G}/movements/{rid}/checks/evidence:asset_tag", json={"done": True})).json()[
            "checks"
        ]
    )
    assert len(await _audit("lifecycle.grant_check_set")) >= 4
    # changing type drops the checks
    await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "b1_adhoc_value"})
    cl = [a for a in await _audit("lifecycle.grant_classified") if a.target_id == str(rid)][-1]
    assert cl.after["checks_removed"] == 2
    assert set(cl.before["checks"]) == {"evidence:handover_signed", "evidence:asset_tag"}
    # reconcile: missing rows need a note
    bad = await admin.post(f"{G}/reconcile", json={"ids": [rid], "note": " "})
    assert bad.status_code == 400 and bad.json()["error"]["details"]["ids"] == [rid]
    r = await admin.post(f"{G}/reconcile", json={"ids": [rid], "note": "Finance đã xem"})
    assert r.json() == {"reconciled": 1, "missing_rows": 1}
    async with get_sessionmaker()() as s:
        row = await s.get(AssetMovement, rid)
        assert (
            row.reconciled_by == "admin@test.local" and row.reconcile_snapshot["type_key"] == "b1_adhoc_value"
        )
    assert (
        await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "c1_exception_value"})
    ).status_code == 409
    c = await admin.put(f"{G}/movements/{rid}/checks/approval:function_head", json={"done": True})
    assert c.status_code == 409 and c.json()["error"]["code"] == "grant_reconciled"
    assert (await admin.post(f"{G}/reconcile", json={"ids": [rid], "note": "again"})).json()[
        "reconciled"
    ] == 0
    assert (await admin.post(f"{G}/movements/{rid}/unreconcile", json={"note": ""})).status_code == 422
    assert (await admin.post(f"{G}/movements/{rid}/unreconcile", json={"note": "sai"})).status_code == 200
    assert (
        await admin.put(f"{G}/movements/{rid}/type", json={"type_key": "c1_exception_value"})
    ).status_code == 200
    un = (await _audit("lifecycle.grant_unreconciled"))[-1]
    assert un.before["reconcile_snapshot"]["type_key"] == "b1_adhoc_value"
    assert (await _audit("lifecycle.grant_reconciled"))[-1].after["missing_rows"] == 1


async def test_signed_document_makes_auto_item_done(admin) -> None:  # type: ignore[no-untyped-def]
    rid = await _add("glx5", _at(), type_key="b1_adhoc_value")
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
    await _add("glx6", _at(), type_key="b1_adhoc_value", product_type="Laptop")
    r = await admin.get(f"{G}/movements/export", params={"month": M})
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][0] == "Ngày" and rows[1][0] == "10/03/2031"
    assert rows[1][2] == "B1 · Bổ sung thiết bị giá trị lớn (gồm thay thế theo Green Policy)"
    assert rows[0][3:5] == ("Nhóm thiết bị", "Lệch nhóm") and rows[1][3:5] == ("Laptop", None)
    assert rows[1][9] == "'=Bình" and str(rows[1][12]).startswith("Thiếu")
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
    ids = [await _add(f"glxb{i}", _at(), type_key="b1_adhoc_value") for i in range(120)]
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

    h1 = await _add("glx8", datetime(2031, 1, 10, 5, tzinfo=UTC), type_key="b1_adhoc_value")
    await _add("glx8", datetime(2031, 2, 10, 5, tzinfo=UTC), "return")
    h2 = await _add("glx8", datetime(2031, 6, 10, 5, tzinfo=UTC), type_key="b1_adhoc_value")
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
    first = await _add("glxw1", _at(), type_key="b1_adhoc_value")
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


async def test_device_group_mismatch_and_snapshot(admin) -> None:  # type: ignore[no-untyped-def]
    ok = await _add("glxd1", _at(), type_key="b1_adhoc_value", product_type="Laptop")
    bad = await _add("glxd2", _at(), type_key="b2_adhoc_standard", product_type="laptop")  # case folded
    unk = await _add("glxd3", _at(), type_key="b2_adhoc_standard")  # product type unknown
    items = {i["id"]: i for i in (await admin.get(f"{G}/movements", params={"month": M})).json()["items"]}
    assert items[ok]["device"] == {"key": "Laptop", "name": "Laptop", "valuable": True}
    assert items[ok]["status"]["device_mismatch"] is False and items[ok]["type_code"] == "B1"
    assert items[bad]["status"]["device_mismatch"] is True
    assert items[unk]["device"] is None and items[unk]["status"]["device_mismatch"] is False
    await admin.post(f"{G}/reconcile", json={"ids": [bad], "note": "ok"})
    async with get_sessionmaker()() as s:
        snap = (await s.get(AssetMovement, bad)).reconcile_snapshot
    assert (
        snap["device"]["name"] == "Laptop" and snap["device_mismatch"] is True and snap["type_code"] == "B2"
    )
    j = (await admin.get(f"{G}/movements", params={"month": M})).json()["items"]
    frozen = next(i for i in j if i["id"] == bad)
    assert frozen["status"]["frozen"] and frozen["status"]["device_mismatch"] is True
    assert frozen["device"]["name"] == "Laptop" and frozen["type_code"] == "B2"


async def test_policy_devices_listed(admin) -> None:  # type: ignore[no-untyped-def]
    j = (await admin.get(f"{G}/policy")).json()
    assert {"label", "product_types"} <= set(j["devices"][0])


async def test_removed_type_is_unclassified_and_unreconcile_clears_it(admin) -> None:  # type: ignore[no-untyped-def]
    rid = await _add("glxo1", _at(), type_key="adhoc", checks={"approval:x": {"by": "a"}})
    j = (await admin.get(f"{G}/movements", params={"month": M})).json()
    row = next(i for i in j["items"] if i["id"] == rid)
    assert (
        row["status"]["complete"] is False and row["type_name"] is None and j["summary"]["unclassified"] == 1
    )
    assert (await admin.get(f"{G}/movements", params={"month": M, "status": "unclassified"})).json()["items"]
    done = await _add(
        "glxo2", _at(), type_key="exception", reconciled_by="x", reconciled_at=datetime(2031, 4, 1, tzinfo=UTC),
        checks={"approval:y": {"by": "a"}},
    )  # fmt: skip
    assert (await admin.post(f"{G}/movements/{done}/unreconcile", json={"note": "sai"})).status_code == 200
    async with get_sessionmaker()() as s:
        r = await s.get(AssetMovement, done)
        assert (r.type_key, r.checks, r.type_auto) == (None, {}, False)
    assert (await _audit("lifecycle.grant_unreconciled"))[-1].before["type_key"] == "exception"


async def test_put_policy_reports_orphaned_unreconciled_rows(admin) -> None:  # type: ignore[no-untyped-def]
    await _add("glxq1", _at(), type_key="c1_exception_value")
    await _add("glxq2", _at(), type_key="c1_exception_value")
    await _add("glxq3", _at(), type_key="c1_exception_value", reconciled_by="x", reconciled_at=_at(20))
    await _add("glxq4", _at(), type_key="a1_stock")
    pol = (await admin.get(f"{G}/policy")).json()["policy"]
    pol["types"] = [t for t in pol["types"] if t["key"] != "c1_exception_value"]
    try:
        r = await admin.put(f"{G}/policy", json=pol)
        assert r.status_code == 200 and r.json()["orphaned"] == {"c1_exception_value": 2}
        assert (await admin.put(f"{G}/policy", json=pol)).json()["orphaned"] == {}  # nothing newly removed
    finally:
        async with get_sessionmaker()() as s:
            from app.core.settings.models import ModuleSetting
            from app.modules.lifecycle import grants

            await s.execute(delete(ModuleSetting).where(ModuleSetting.key == grants.SETTINGS_KEY))
            await s.commit()


async def test_phase85_snapshot_row_lists_and_exports(admin) -> None:  # type: ignore[no-untyped-def]
    snap = {"type_key": "adhoc", "type_name": "Adhoc", "complete": True, "missing": [], "items": [],
            "fa_impact": "", "documents": {"handover": None}}  # fmt: skip
    rid = await _add(
        "glxp1", _at(), type_key="adhoc", reconciled_by="x", reconciled_at=_at(20), reconcile_snapshot=snap
    )
    j = (await admin.get(f"{G}/movements", params={"month": M})).json()
    row = next(i for i in j["items"] if i["id"] == rid)
    assert row["type_name"] == "Adhoc" and row["type_code"] is None and row["device"] is None
    ws = load_workbook(
        io.BytesIO((await admin.get(f"{G}/movements/export", params={"month": M})).content)
    ).active
    cells = [c.value for r in ws.iter_rows(min_row=2) for c in r]
    assert "Adhoc" in cells and not any("None" in str(c) for c in cells if c is not None)


async def test_reconcile_clears_removed_type_and_audits(admin) -> None:  # type: ignore[no-untyped-def]
    rid = await _add("glxr1", _at(), type_key="adhoc", checks={"approval:x": {"by": "a"}})
    r = await admin.post(f"{G}/reconcile", json={"ids": [rid], "note": "ok"})
    assert r.status_code == 200, r.text
    async with get_sessionmaker()() as s:
        row = await s.get(AssetMovement, rid)
        assert row.type_key is None and row.reconcile_snapshot["type_key"] is None
        assert row.checks == {}
    assert (await _audit("lifecycle.grant_reconciled"))[-1].after["type_cleared"] == [rid]


async def test_unreconcile_phase85_onboarding_becomes_a1_keeping_checks(admin) -> None:  # type: ignore[no-untyped-def]
    rid = await _add(
        "glxu1", _at(), type_key="onboarding", checks={"rtr": {"by": "a"}}, type_auto=True,
        reconciled_by="x", reconciled_at=_at(20),
    )  # fmt: skip
    assert (await admin.post(f"{G}/movements/{rid}/unreconcile", json={"note": "sai"})).status_code == 200
    async with get_sessionmaker()() as s:
        r = await s.get(AssetMovement, rid)
        assert (r.type_key, r.checks, r.type_auto) == ("a1_stock", {"rtr": {"by": "a"}}, True)
    assert (await _audit("lifecycle.grant_unreconciled"))[-1].after["type_remapped"] is True


async def test_device_columns_with_product_contains_split_by_asset_name(admin) -> None:  # type: ignore[no-untyped-def]
    from app.modules.lifecycle import grants
    from app.modules.lifecycle.settings import MatrixDevice

    cols = [
        MatrixDevice(label="Chuột có dây", product_types=["Mouse"], product_contains="PCwired"),
        MatrixDevice(label="Chuột không dây", product_types=["Mouse"], product_contains="PCwireless"),
    ]
    assert grants.device_for("Mouse", "PCwireless 1", cols, [])["name"] == "Chuột không dây"  # type: ignore[index]
    assert grants.device_for("Mouse", "PCwired 1", cols, [])["name"] == "Chuột có dây"  # type: ignore[index]
