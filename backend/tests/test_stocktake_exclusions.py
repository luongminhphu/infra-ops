"""Phase 89: a stocktake can leave out assets managed elsewhere (owner's department, SDP site)."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from typing import Any

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.core.audit.models import AuditLog
from app.core.db import get_sessionmaker
from app.modules.lifecycle.fa_register import reconcile_registers, register_totals
from app.modules.lifecycle.models import Snapshot, SyncRun
from app.modules.lifecycle.stocktake import StocktakeExclusions, excluded, exclusion_codes, to_xlsx
from tests.test_fa_register import tok, xlsx
from tests.test_workload import _user

URL = "/api/lifecycle/stocktake-exclusions"
AREAS = "/api/lifecycle/stocktake-areas"


# ---------------------------------------------------------------- pure rule


def test_model_normalizes_names() -> None:
    ex = StocktakeExclusions(departments=["  Kế Toán ", "ke toan", "", "IT"], sites=[" Hà Nội", "HÀ NỘI "])
    assert (ex.departments, ex.sites) == (["Kế Toán", "IT"], ["Hà Nội"])
    with pytest.raises(ValueError):
        StocktakeExclusions(departments=[f"d{i}" for i in range(201)])
    with pytest.raises(ValueError):
        StocktakeExclusions(sites=["x" * 201])


def test_excluded_rule_branches() -> None:
    ex = StocktakeExclusions(departments=["Kế Toán"], sites=["Hà Nội"])
    ha_noi = {"site": "ha noi"}
    # department of the user, accent- and case-insensitive
    assert excluded({"department": "KE TOAN", "site": "HCM"}, {}, ex) == "department"
    # the user's site wins over the asset's; the asset's site counts only when the user has none
    assert excluded({"department": "IT", "site": "Hà Nội"}, {"site": "HCM"}, ex) == "site"
    assert excluded({"department": "IT", "site": "HCM"}, ha_noi, ex) is None
    assert excluded({"department": "IT"}, ha_noi, ex) == "site"
    assert excluded(None, ha_noi, ex) == "site"
    assert excluded(None, {"site": "HCM"}, ex) is None
    assert excluded(None, {}, ex) is None
    # an employee ID listed in an area is never excluded
    owner = {"employee_id": "002100", "department": "Kế Toán"}
    assert excluded(owner, {}, ex, {"002100"}) is None
    assert excluded(owner, {}, ex, {"009999"}) == "department"
    assert excluded(owner, {}, StocktakeExclusions()) is None


def test_exclusion_codes_skip_fa_code_junk_and_short_values() -> None:
    a = {"serial": " sn-001 ", "asset_tag": "N/A", "fa_code": "TS-LOT"}
    assert exclusion_codes(a) == {"SN-001"}
    assert exclusion_codes({"serial": "-", "asset_tag": "ab"}) == set()
    assert exclusion_codes({"serial": "0", "asset_tag": "none"}) == set()
    assert (
        excluded({"name": "x", "_unknown": True}, {"site": "Hà Nội"}, StocktakeExclusions(sites=["Hà Nội"]))
        is None
    )


# ---------------------------------------------------------------- register reconciliation


def test_register_row_of_an_excluded_asset_is_not_missing() -> None:
    def row(code: str, kind: str = "tscd") -> dict[str, Any]:
        return {"kind": kind, "row_no": 1, "code": code, "code_norm": code.upper(), "name": "n"}

    # excluded by serial only: a register code equal to an excluded code proves nothing (lots share codes)
    rows = [{**row("HN-1"), "serial": "sn-hn"}, row("HCM-1"), row("C1", "ccdc"), row("SN-HN")]
    out = reconcile_registers(rows, [], excluded_codes={"SN-HN"})
    status = {ln["code"]: ln["status"] for ln in out["lines"]}
    assert status == {"HN-1": "excluded", "HCM-1": "not_in_sdp", "C1": "not_in_sdp", "SN-HN": "not_in_sdp"}
    assert next(ln for ln in out["lines"] if ln["code"] == "HN-1")["note"] == "Loại trừ khỏi kỳ kiểm kê"
    totals = register_totals(out)
    assert (totals["tscd_missing"], totals["tscd_partial"]) == (2, 0)  # HCM-1 and SN-HN count


# ---------------------------------------------------------------- Excel note


def test_export_has_the_exclusion_note_only_when_the_period_has_exclusions() -> None:
    head = {"name": "K", "cutoff": "31/12/2026", "status_label": "Đang kiểm", "source_synced_at": ""}
    ex = {"departments": ["Kế Toán"], "sites": ["Hà Nội"], "by_department": 2, "by_site": 3, "codes_count": 5}

    def cells(h: dict[str, Any]) -> list[Any]:
        ws = load_workbook(io.BytesIO(to_xlsx(h, [])))["Tổng hợp"]
        return [c.value for r in ws.iter_rows() for c in r]

    assert "Đã loại trừ 5 tài sản (Phòng ban: Kế Toán; Site: Hà Nội)" in cells({**head, "exclusions": ex})
    assert not any(isinstance(v, str) and "Đã loại trừ" in v for v in cells(head))
    only_site = {**ex, "departments": []}
    assert "Đã loại trừ 5 tài sản (Site: Hà Nội)" in cells({**head, "exclusions": only_site})


# ---------------------------------------------------------------- API


def _asset(
    id_: str, serial: str, tag: str, user: str | None = None, site: str | None = None
) -> dict[str, Any]:
    return {"id": id_, "name": f"A-{id_}", "serial": serial, "asset_tag": tag, "state": "In Use",
            "user_id": user, "user_name": user, "site": site}  # fmt: skip


USERS = [
    {"id": "u1", "name": "An", "employee_id": "003551", "department": "Kinh Doanh", "site": "HCM"},
    {"id": "u2", "name": "Bình", "employee_id": "002100", "department": "Kế Toán", "site": "HCM"},
    {"id": "u3", "name": "Châu", "employee_id": "001500", "department": "Vận Hành", "site": "Hà Nội"},
]
ASSETS = [
    _asset("a1", "SN1", "LT1", "u1"),  # kept
    _asset("a2", "SN2", "LT2", "u2"),  # department Kế Toán
    _asset("a3", "SN3", "LT3", "u3"),  # user site Hà Nội
    _asset("a4", "SN4", "LT4", None, "ha noi"),  # unassigned, asset site
    _asset("a5", "SN5", "LT5", None, "HCM"),  # kept
]


async def _run(users: bool = True, extra: list[dict[str, Any]] | None = None) -> None:
    async with get_sessionmaker()() as s:
        for r in await s.scalars(select(SyncRun)):
            await s.delete(r)
        now = datetime.now(UTC)
        run = SyncRun(trigger="manual", started_at=now, finished_at=now, status="success")
        s.add(run)
        await s.flush()
        for system, rows in (("sdp_asset", [*ASSETS, *(extra or [])]), ("sdp_user", USERS if users else [])):
            for r in rows:
                s.add(Snapshot(run_id=run.id, system=system, external_id=r["id"], data=r))
        await s.commit()


async def _open(admin) -> tuple[str, dict[str, Any]]:  # type: ignore[no-untyped-def]
    r = await admin.post("/api/lifecycle/stocktakes", json={"name": "K", "cutoff": "2026-12-31"})
    assert r.status_code == 201, r.text
    return f"/api/lifecycle/stocktakes/{r.json()['id']}", r.json()


async def test_settings_endpoint_permissions_audit_and_normalizing(admin, client) -> None:  # type: ignore[no-untyped-def]
    assert (await admin.get(URL)).json() == {"departments": [], "sites": []}
    r = await admin.put(URL, json={"departments": [" Kế Toán ", "ke toan"], "sites": ["Hà Nội"]})
    assert r.status_code == 200 and r.json() == {"departments": ["Kế Toán"], "sites": ["Hà Nội"]}
    assert (await admin.get(URL)).json() == r.json()
    async with get_sessionmaker()() as s:
        rows = (
            await s.scalars(select(AuditLog).where(AuditLog.target_id == "lifecycle.stocktake_exclusions"))
        ).all()
    assert rows
    await _user(admin, "operator", "ex-op@test.local")
    await client.login("ex-op@test.local")
    assert (await client.put(URL, json={"departments": [], "sites": []})).status_code == 403
    assert (await admin.get(URL)).json()["sites"] == ["Hà Nội"]  # unchanged
    await admin.put(URL, json={"departments": [], "sites": []})


async def test_a_department_is_excluded_or_in_an_area_never_both(admin) -> None:  # type: ignore[no-untyped-def]
    area = await admin.post(AREAS, json={"name": "Tầng 5", "departments": ["Kế Toán"]})
    assert area.status_code == 201, area.text
    r = await admin.put(URL, json={"departments": ["ke toan"], "sites": []})
    assert r.status_code == 409 and r.json()["error"]["code"] == "department_in_area"
    await admin.delete(f"{AREAS}/{area.json()['id']}")
    assert (await admin.put(URL, json={"departments": ["Kế Toán"], "sites": []})).status_code == 200
    r = await admin.post(AREAS, json={"name": "Tầng 6", "departments": ["KẾ TOÁN"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "department_excluded"
    await admin.put(URL, json={"departments": [], "sites": []})


async def test_stocktake_leaves_out_excluded_assets_and_says_so(admin) -> None:  # type: ignore[no-untyped-def]
    await _run()
    await admin.put(URL, json={"departments": ["Kế Toán"], "sites": ["Hà Nội"]})
    # An area employee ID beats the exclusion: Bình (002100) stays in the book.
    area = (await admin.post(AREAS, json={"name": "Tầng 7", "employee_ids": ["002100"]})).json()
    listing = (await admin.get(AREAS)).json()
    assert listing["excluded"] == {"department": 0, "site": 2}  # a3 (user site), a4 (asset site)
    # sites: folded dedupe keeps the first spelling (the user's), counts the user's site else the asset's
    assert {x["name"]: x["assets"] for x in listing["sites"]} == {"HCM": 3, "Hà Nội": 2}
    await admin.delete(f"{AREAS}/{area['id']}")

    listing = (await admin.get(AREAS)).json()
    assert listing["excluded"] == {"department": 1, "site": 2}
    assert listing["unused_without_store"] == 1 and listing["uncovered_total"] == 1  # a5, a1 only
    assert [s["assets"] for s in listing["sites"] if s["name"] == "HCM"] == [3]

    base, created = await _open(admin)
    assert created["book"] == 2
    assert created["exclusions"] == {
        "departments": ["Kế Toán"], "sites": ["Hà Nội"], "by_department": 1, "by_site": 2, "codes_count": 6,
    }  # fmt: skip
    st = (await admin.get(base)).json()
    assert {i["asset_id"] for i in st["items"]} == {"a1", "a5"}
    assert "codes" not in st["exclusions"]
    # The exclusions are frozen with the period: changing the settings later does not touch it.
    await admin.put(URL, json={"departments": [], "sites": []})
    assert (await admin.get(base)).json()["exclusions"]["by_site"] == 2
    # Scan: an excluded code says so; an unknown one does not.
    r = (await admin.post(f"{base}/scan", json={"code": " sn3 "})).json()
    assert r == {
        "matched": False, "item": None, "already": False, "excluded": True,
        "message": "Tài sản này đã được loại trừ khỏi kỳ kiểm kê.",
    }  # fmt: skip
    assert (await admin.post(f"{base}/scan", json={"code": "lt4"})).json()["excluded"] is True
    assert (await admin.post(f"{base}/scan", json={"code": "NOPE"})).json()["excluded"] is False
    assert (await admin.post(f"{base}/scan", json={"code": "SN1"})).json()["matched"] is True
    # An extra with an excluded code is refused.
    extra = await admin.post(f"{base}/extras", json={"name": "X", "asset_tag": "LT2"})
    assert extra.status_code == 400 and extra.json()["error"]["code"] == "extra_excluded"
    # Audit carries the number left out.
    async with get_sessionmaker()() as s:
        row = await s.scalar(
            select(AuditLog).where(
                AuditLog.action == "lifecycle.stocktake_created", AuditLog.target_id == base.rsplit("/", 1)[1]
            )
        )
    assert row is not None and row.after["excluded"] == {"department": 1, "site": 2, "owner_unknown": 0}
    # Excel header note.
    x = await admin.get(f"{base}/export")
    ws = load_workbook(io.BytesIO(x.content))["Tổng hợp"]
    texts = [c.value for r in ws.iter_rows() for c in r]
    assert "Đã loại trừ 3 tài sản (Phòng ban: Kế Toán; Site: Hà Nội)" in texts


async def test_no_users_in_the_run_refuses_to_open_and_list_says_unknown(admin) -> None:  # type: ignore[no-untyped-def]
    await _run(users=False)
    await admin.put(URL, json={"departments": [], "sites": []})
    assert (await admin.get(AREAS)).json()["excluded"] == {"department": 0, "site": 0}  # no rules yet
    await admin.put(URL, json={"departments": [], "sites": ["Hà Nội"]})
    assert (await admin.get(AREAS)).json()["excluded"] is None
    r = await admin.post("/api/lifecycle/stocktakes", json={"name": "K", "cutoff": "2026-12-31"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "sdp_users_unavailable"
    await admin.put(URL, json={"departments": [], "sites": []})
    _, created = await _open(admin)  # no rules: opens as before
    assert created["book"] == 5 and created["exclusions"]["codes_count"] == 0


async def test_unknown_owner_is_kept_and_disposed_excluded_assets_stay_out_of_uncovered(admin) -> None:  # type: ignore[no-untyped-def]
    ghost = _asset("g1", "SNG1", "LTG1", "ghost", "ha noi")  # user missing from the snapshot
    gone = {**_asset("g2", "SNG2", "LTG2", "u2"), "state": "Disposed"}  # disposed, Kế Toán
    await _run(extra=[ghost, gone])
    await admin.put(URL, json={"departments": ["Kế Toán"], "sites": ["Hà Nội"]})
    listing = (await admin.get(AREAS)).json()
    assert listing["excluded"] == {"department": 1, "site": 2}  # the disposed one is not counted
    assert "Bình" not in {u["name"] for u in listing["uncovered"]}  # nor listed as uncovered
    assert "ghost" in {u["name"] for u in listing["uncovered"]}  # unknown owner: kept in the book
    base, created = await _open(admin)
    assert created["exclusions"]["by_site"] == 2 and created["book"] == 3  # a1, a5, ghost
    async with get_sessionmaker()() as s:
        row = await s.scalar(
            select(AuditLog).where(
                AuditLog.action == "lifecycle.stocktake_created", AuditLog.target_id == base.rsplit("/", 1)[1]
            )
        )
    assert row is not None and row.after["excluded"]["owner_unknown"] == 1
    # A real extra is accepted unless it repeats an excluded serial / tag; a booked code is a duplicate.
    ok = await admin.post(f"{base}/extras", json={"name": "X", "serial": "NEW-1", "fa_code": "TS-LOT"})
    assert ok.status_code in (200, 201), ok.text
    dup = await admin.post(f"{base}/extras", json={"name": "X", "asset_tag": "LT1"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "extra_duplicate"
    out = await admin.post(f"{base}/extras", json={"name": "X", "serial": "sn2"})
    assert out.status_code == 400 and out.json()["error"]["code"] == "extra_excluded"
    await admin.put(URL, json={"departments": [], "sites": []})


async def test_register_row_with_an_excluded_serial_is_excluded_not_missing(admin) -> None:  # type: ignore[no-untyped-def]
    await _run()
    await admin.put(URL, json={"departments": ["Kế Toán"], "sites": []})
    base, _ = await _open(admin)
    f = xlsx(
        [
            ["Mã TSCĐ", "Tên tài sản", "Nguyên giá", "Hao mòn", "Giá trị còn lại", "Ngày ghi tăng", "Serial"],
            [None, None, None, "Luỹ kế", None, None, None],
            ["TS-HN", "Laptop", 100, 0, 0, None, "sn2"],  # serial of the excluded a2
            ["TS-X", "Chuột", 50, 0, 0, None, ""],
        ]
    )
    files = {"file": ("so.xlsx", f, "application/octet-stream")}
    r = await admin.post(
        f"{base}/registers/tscd", files=files, data={"confirm": "true", "preview_token": tok(f)}
    )
    assert r.status_code == 200, r.text
    rec = (await admin.get(f"{base}/reconciliation")).json()
    assert {ln["code"]: ln["status"] for ln in rec["lines"]}["TS-HN"] == "excluded"
    assert rec["totals"]["tscd_missing"] == 1  # only TS-X
    await admin.put(URL, json={"departments": [], "sites": []})
