"""End-to-end Phase 2: settings → sync (mocked SDP/BioStar) → reconciliation API → export."""

from __future__ import annotations

import io
import json
import re
import uuid
from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from openpyxl import load_workbook

from app.core.db import get_sessionmaker
from tests.lifecycle_fixtures import (
    ASSETS,
    BIOSTAR_USERS,
    DETAILS,
    HIDDEN_SDP_USERS,
    REQUESTS,
    SDP_USERS,
    WORKSTATIONS,
    sdp_ok,
)

SDP = "https://sdp-e2e.test.local:8080"
BS = "https://bs-e2e.test.local"


@pytest.fixture(autouse=True)
def _allocation_today(monkeypatch):  # type: ignore[no-untyped-def]
    """The fixture RTRs start in November 2026: pin "today" of the allocation
    window and of the sync (jobs past their date start) so the tests do not drift with the clock."""
    from datetime import date

    from app.modules.lifecycle import inventory_api, sync

    for mod in (inventory_api, sync):
        monkeypatch.setattr(mod, "today_vn", lambda: date(2026, 12, 2))


def mock_systems(router: respx.MockRouter) -> dict[str, respx.Route]:
    routes = {}
    routes["list"] = router.get(f"{SDP}/api/v3/requests").mock(
        return_value=httpx.Response(200, json=sdp_ok("requests", REQUESTS))
    )

    def detail(request: httpx.Request, rid: str) -> httpx.Response:
        return httpx.Response(200, json={"request": {"id": rid, "description": DETAILS[rid]}})

    routes["detail"] = router.get(url__regex=rf"{re.escape(SDP)}/api/v3/requests/(?P<rid>\d+)$").mock(
        side_effect=detail
    )

    # Users come back in two pages to exercise pagination; a search by employee ID also finds users
    # the list skipped (HIDDEN_SDP_USERS).
    def users(request: httpx.Request) -> httpx.Response:
        info = json.loads(request.url.params.get("input_data", "{}")).get("list_info", {})
        if crit := info.get("search_criteria"):
            hits = [u for u in SDP_USERS + HIDDEN_SDP_USERS if crit["value"] in (u.get("employee_id") or "")]
            return httpx.Response(200, json=sdp_ok("users", hits))
        first = info.get("start_index", 1) == 1
        page = SDP_USERS[:2] if first else SDP_USERS[2:]
        return httpx.Response(200, json=sdp_ok("users", page, has_more=first))

    routes["users"] = router.get(f"{SDP}/api/v3/users").mock(side_effect=users)
    routes["assets"] = router.get(f"{SDP}/api/v3/assets").mock(
        return_value=httpx.Response(200, json=sdp_ok("assets", ASSETS))
    )
    # Computers SDP keeps as workstations (not in the asset list); a1 is listed in both and counted once.
    routes["workstations"] = router.get(f"{SDP}/api/v3/workstations").mock(
        return_value=httpx.Response(200, json=sdp_ok("workstations", WORKSTATIONS))
    )
    router.post(f"{BS}/api/login").mock(
        return_value=httpx.Response(200, headers={"bs-session-id": "s"}, json={"User": {}})
    )
    routes["bs_users"] = router.get(f"{BS}/api/users").mock(
        return_value=httpx.Response(
            200, json={"UserCollection": {"total": str(len(BIOSTAR_USERS)), "rows": BIOSTAR_USERS}}
        )
    )
    router.get(f"{BS}/api/user_groups").mock(
        return_value=httpx.Response(200, json={"UserGroupCollection": {"rows": []}})
    )
    router.post(f"{BS}/api/logout").mock(return_value=httpx.Response(200, json={}))
    return routes


@pytest.fixture
async def configured(admin):  # type: ignore[no-untyped-def]
    existing = {p["name"]: p for p in (await admin.get("/api/core/connections")).json()}
    sdp = (
        existing.get("SDP E2E")
        or (
            await admin.post(
                "/api/core/connections",
                json={
                    "system_type": "sdp",
                    "name": "SDP E2E",
                    "base_url": SDP,
                    "config": {"verify_tls": False},
                },
            )
        ).json()
    )
    await admin.put(
        f"/api/core/connections/{sdp['id']}/credentials/read",
        json={"auth_type": "api_key", "secrets": {"api_key": "k-e2e-0000000001"}},
    )
    bs = (
        existing.get("BS E2E")
        or (
            await admin.post(
                "/api/core/connections",
                json={
                    "system_type": "biostar",
                    "name": "BS E2E",
                    "base_url": BS,
                    "config": {"verify_tls": False},
                },
            )
        ).json()
    )
    await admin.put(
        f"/api/core/connections/{bs['id']}/credentials/read",
        json={"auth_type": "username_password", "public": {"username": "r"}, "secrets": {"password": "p"}},
    )
    settings = (await admin.get("/api/lifecycle/settings")).json()
    values = {
        **settings["values"],
        "sdp_profile_id": sdp["id"],
        "biostar_profile_id": bs["id"],
        "change_type_map": {"Chính thức": "probation_to_official"},
    }
    resp = await admin.put("/api/lifecycle/settings", json=values)
    assert resp.status_code == 200, resp.text
    return sdp, bs


async def _sync() -> dict:  # type: ignore[type-arg]
    from app.modules.lifecycle.sync import run_sync

    async with get_sessionmaker()() as s:
        return await run_sync(s, trigger="manual", requested_by="admin@test.local", today=date(2026, 11, 16))


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_end_to_end_sync_and_reconciliation(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    routes = mock_systems(respx_mock)
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    r = await admin.put("/api/lifecycle/settings", json={**values, "biostar_excluded_groups": ["3. vendor"]})
    assert r.status_code == 200, r.text
    summary = await _sync()
    assert summary["status"] == "success", summary
    # SDP 003261 is missing from the paged list but found by searching the employee ID of BioStar 103261;
    # the vendor group is not reconciled at all.
    assert summary["requests_fetched"] == 3 and summary["sdp_users"] == 4 and summary["biostar_users"] == 4
    assert summary["assets"] == 4  # printer filtered out by product types; + one workstation laptop
    assert summary["jobs_created"] == 2  # onboard 003551 + offboard 002100 (1003 has parse errors)
    jobs = (await admin.get("/api/core/jobs", params={"status": "draft"})).json()["items"]
    assert {(j["workflow_key"], j["subject_key"]) for j in jobs} >= {
        ("lifecycle.onboard", "003551"),
        ("lifecycle.offboard", "002100"),
    }
    assert routes["list"].calls[0].request.headers["authtoken"] == "k-e2e-0000000001"
    criteria = json.loads(routes["list"].calls[0].request.url.params["input_data"])["list_info"][
        "search_criteria"
    ]
    assert criteria[0] == {"field": "requester.name", "condition": "is", "value": "RTR"}

    # Groups to pick as excluded: those BioStar holds, with user counts (excluded users are read, then left out).
    # Read live from BioStar (the vendor group too, with no synced users) plus the latest sync's counts.
    respx_mock.get(f"{BS}/api/user_groups").mock(
        return_value=httpx.Response(
            200,
            json={
                "UserGroupCollection": {
                    "rows": [{"id": "1", "name": "Kế Toán"}, {"id": "9", "name": "3. VENDOR"}]
                }
            },
        )
    )
    got = (await admin.get("/api/lifecycle/biostar/user-groups")).json()
    groups = {g["name"]: g["users"] for g in got["items"]}
    assert groups == {"Kế Toán": 1, "3. VENDOR": 1} and got["errors"] == []

    data = (await admin.get("/api/lifecycle/reconciliation")).json()
    by_emp = {r["employee_id"]: r for r in data["items"]}
    assert set(by_emp) == {"003551", "002100", "001500", "003261"}
    # SDP is the source of truth: a BioStar-only ID is listed apart for access review, not as an employee.
    unknown = [n for n in data["notes"] if n["rule"] == "biostar_unknown_employee"]
    assert [n["employee_id"] for n in unknown] == ["009999"] and unknown[0]["active"]
    # A laptop SDP lists only as a workstation still counts as that person's asset.
    assert WORKSTATIONS[1]["user"]["id"] == "u9" and by_emp["003261"]["asset_ids"] == ["w1"]
    # Office 103261 = SDP 003261: matched, so no "BioStar user without SDP user" issue.
    assert not by_emp["003261"]["issues"], by_emp["003261"]
    assert HIDDEN_SDP_USERS[0]["employee_id"] == "003261"
    assert data["items"][0]["max_severity"] == "high"  # sorted by severity
    assert {i["rule"] for i in by_emp["002100"]["issues"]} >= {
        "offboard_biostar_active",
        "offboard_assets_in_use",
    }
    assert data["run"]["status"] == "success"
    assert any(n["rule"] == "request_parse_error" for n in data["notes"])

    # Filters, diacritic-insensitive search
    only = (await admin.get("/api/lifecycle/reconciliation", params={"q": "nguyen van an"})).json()
    assert [r["employee_id"] for r in only["items"]] == ["003551"]
    high = (await admin.get("/api/lifecycle/reconciliation", params={"severity": "high"})).json()
    assert [r["employee_id"] for r in high["items"]] == ["002100"]

    # Detail with raw records
    detail = (await admin.get("/api/lifecycle/reconciliation/002100")).json()
    assert detail["assets"][0]["asset_tag"] == "LT0123"
    assert detail["biostar"]["access_groups"] == ["Văn phòng HCM"]
    assert detail["requests"][0]["kind"] == "offboard"

    # Acknowledge → removed from counts, reopen restores
    ack = await admin.post(
        "/api/lifecycle/reconciliation/002100/ack",
        json={"rule": "offboard_biostar_active", "note": "Đã báo bảo vệ, chờ xoá"},
    )
    assert ack.status_code == 204
    row = (await admin.get("/api/lifecycle/reconciliation/002100")).json()["row"]
    assert row["issue_count"] == 1 and any(i["acked"] for i in row["issues"])
    assert (
        await admin.delete("/api/lifecycle/reconciliation/002100/ack/offboard_biostar_active")
    ).status_code == 204

    # Exports
    csv_resp = await admin.get(
        "/api/lifecycle/reconciliation/export", params={"format": "csv", "only_issues": "true"}
    )
    text = csv_resp.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Mã NV,Họ tên")
    assert "002100" in text and "001500" not in text
    xlsx = await admin.get("/api/lifecycle/reconciliation/export", params={"format": "xlsx"})
    ws = load_workbook(io.BytesIO(xlsx.content)).active
    assert ws["A1"].value == "Mã NV" and ws.max_row == 5

    # Requests list and mapping-driven parsing
    reqs = (await admin.get("/api/lifecycle/requests")).json()
    assert reqs["total"] == 3 and reqs["with_errors"] == 1
    ct = {c["raw"]: c for c in (await admin.get("/api/lifecycle/change-types")).json()}
    assert ct["Chính thức"]["explicit"] == "probation_to_official"
    full = (await admin.get("/api/lifecycle/requests/1001")).json()
    assert full["fields"]["manager_employee_id"] == "001200"
    assert "Mã nhân viên: 003551" in full["description_text"]

    # Document prefill from the RTR request + latest asset snapshot
    pre = (
        await admin.get("/api/lifecycle/documents/prefill", params={"kind": "return", "employee_id": "2100"})
    ).json()
    # "2100" means "002100"; job title and work location come from the SDP user (department site).
    assert pre["employee"]["id"] == "002100"
    assert pre["employee"]["full_name"] == "Phạm Thị Bình" and pre["request_id"] == "1002"
    assert pre["employee"]["department"].startswith("Kế Toán")
    assert pre["employee"]["job_title"] == "Kế toán viên"
    assert pre["employee"]["work_location"] == "AB Tower, 76A Le Lai"
    assert [a["tag"] for a in pre["assets"]] == ["LT0123"] and pre["assets"][0]["condition"] == "good"
    missing = await admin.get(
        "/api/lifecycle/documents/prefill", params={"kind": "handover", "employee_id": "777777"}
    )
    assert missing.status_code == 404

    # Second sync: unchanged requests are not fetched again
    calls = routes["detail"].call_count
    summary = await _sync()
    assert summary["requests_fetched"] == 0 and routes["detail"].call_count == calls


@respx.mock(assert_all_called=False)
async def test_partial_sync_when_biostar_down(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    mock_systems(respx_mock)
    respx_mock.post(f"{BS}/api/login").mock(
        return_value=httpx.Response(401, json={"Response": {"message": "Login failed"}})
    )
    summary = await _sync()
    assert summary["status"] == "partial"
    status = (await admin.get("/api/lifecycle/sync")).json()
    assert "Login failed" in status["runs"][0]["errors"]["biostar"]
    data = (await admin.get("/api/lifecycle/reconciliation")).json()
    row = next(r for r in data["items"] if r["employee_id"] == "002100")
    assert row["cells"]["biostar"]["status"] == "skipped"
    assert "offboard_biostar_active" not in {i["rule"] for i in row["issues"]}


@respx.mock(assert_all_called=False)
async def test_sync_now_runs_through_scheduler(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    from app.core.modules.registry import get_registry
    from app.core.scheduler.service import run_once

    mock_systems(respx_mock)
    resp = await admin.post("/api/lifecycle/sync")
    assert resp.status_code == 200
    # Every other task that is already due runs first: how many depends on the time since the app started.
    for _ in get_registry().scheduled_tasks():
        if await run_once(get_sessionmaker(), get_registry()) == "lifecycle.sync":
            break
    else:
        pytest.fail("lifecycle.sync did not run")
    task = (await admin.get("/api/lifecycle/sync")).json()["task"]
    assert task["last_status"] == "success" and task["running"] is False
    assert task["last_result"]["status"] in ("success", "partial")
    run = (await admin.get("/api/lifecycle/sync")).json()["runs"][0]
    assert run["trigger"] == "manual" and run["requested_by"] == "admin@test.local"
    # The sync task is not due again right away
    assert "lifecycle.sync" not in [await run_once(get_sessionmaker(), get_registry()) for _ in range(2)]


@respx.mock(assert_all_called=False)
async def test_allocation_plan_and_band_override(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    mock_systems(respx_mock)
    await _sync()
    data = (await admin.get("/api/lifecycle/allocation")).json()
    req = next(r for r in data["requests"] if r["employee_id"] == "003551")
    assert req["band"] == "B3" and req["band_source"] == "rtr" and req["job"]["status"] == "draft"
    lines = {ln["label"]: ln for ln in req["lines"]}
    assert [a["id"] for a in lines["Màn hình"]["reuse"]] == ["a2"]  # In Store monitor reused
    assert lines["Laptop"]["buy"] == 1 and req["status"] == "buy"
    stock = {s["label"]: s for s in data["stock"]}
    assert stock["Màn hình"]["in_store"] == 1 and stock["Laptop"]["to_buy"] >= 1
    # Devices outside the standard still get a stock card (Workstation shown as "PC").
    assert (
        stock["PC"]["in_store"] == 1 and not stock["PC"]["standard"] and stock["PC"]["items"][0]["id"] == "a4"
    )
    # Stock detail: the In Store monitor, set aside for the onboard that reuses it.
    [monitor] = stock["Màn hình"]["items"]
    assert monitor["id"] == "a2" and monitor["reserved_for"] == {
        "name": req["full_name"],
        "display_id": req["display_id"],
        "chosen": False,  # suggested, not on the job yet
    }
    # Planned counts only assets still in stock, so in_store = free + planned exactly.
    assert stock["Màn hình"]["planned"] == 1 and stock["Màn hình"]["chosen"] == 0
    assert data["no_band"] == sum(r["status"] == "no_band" for r in data["requests"])
    assert "serial" in monitor and stock["Laptop"]["items"] == []

    # The preparation wizard gets everything pre-filled: RTR details, SDP user by employee ID, devices.
    prep = (await admin.get(f"/api/lifecycle/jobs/{req['job']['id']}/prepare")).json()
    assert prep["request"]["employee_id"] == "003551" and prep["request"]["band"] == "B3"
    assert prep["sdp_user"]["id"] == "u1"
    assert {d["label"]: d["value"] for d in prep["request"]["details"]}["Phòng"] == "Kinh Doanh"
    assert [
        a["id"] for a in {ln["label"]: ln for ln in prep["allocation"]["lines"]}["Màn hình"]["reuse"]
    ] == ["a2"]

    r = await admin.put(f"/api/lifecycle/requests/{req['id']}/band", json={"band": "B5"})
    assert r.json() == {"band": "B5", "band_source": "override"}
    r = await admin.put(f"/api/lifecycle/requests/{req['id']}/band", json={"band": ""})
    assert r.json()["band_source"] == "rtr"

    # With the allocation matrix the row comes from the job title (HR gives no band); IT can pick a row by hand.
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    assert values["allocation_matrix"]["levels"]  # unsaved: a first matrix built from the band lines
    on, off = {"on": True, "quantity": 1, "tier": ""}, {"on": False, "quantity": 1, "tier": ""}
    values["allocation_matrix"] = {
        "devices": [{"label": "Laptop", "product_types": ["Laptop"], "product_contains": "", "catalog_name": "", "note": ""},
                    {"label": "Màn hình", "product_types": ["Monitor"], "product_contains": "", "catalog_name": "", "note": ""}],
        "levels": [{"name": "Quản lý", "titles": ["Trưởng phòng"], "bands": [], "departments": [], "group": ""},
                   {"name": "Nhân viên", "titles": [], "bands": [], "departments": [], "group": ""}],
        "cells": [[on, {**on, "quantity": 2}], [off, on]],
    }  # fmt: skip
    assert (await admin.put("/api/lifecycle/settings", json=values)).status_code == 200
    data = (await admin.get("/api/lifecycle/allocation")).json()
    req = next(r for r in data["requests"] if r["employee_id"] == "003551")
    assert data["matrix"] and data["bands"] == ["Quản lý", "Nhân viên"]
    assert (req["level"], req["level_reason"]) == ("Nhân viên", "hàng mặc định")
    assert [(ln["label"], ln["quantity"]) for ln in req["lines"]] == [("Màn hình", 1)]
    await admin.put(f"/api/lifecycle/requests/{req['id']}/band", json={"band": "Quản lý"})
    data = (await admin.get("/api/lifecycle/allocation")).json()
    req = next(r for r in data["requests"] if r["employee_id"] == "003551")
    assert (req["level"], req["level_reason"]) == ("Quản lý", "IT chọn tay")
    assert sorted((ln["label"], ln["quantity"]) for ln in req["lines"]) == [("Laptop", 1), ("Màn hình", 2)]
    await admin.put(f"/api/lifecycle/requests/{req['id']}/band", json={"band": ""})


async def test_settings_validation_and_permissions(admin, client) -> None:  # type: ignore[no-untyped-def]
    bad = await admin.put("/api/lifecycle/settings", json={"rtr_lookback_days": 1})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_settings"
    await client.login("viewer-lc@test.local")
    assert (await client.get("/api/lifecycle/reconciliation")).status_code == 403


@respx.mock(assert_all_called=False)
async def test_completed_onboard_leaves_allocation(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    from app.core.workflow.models import Job

    mock_systems(respx_mock)
    await _sync()
    req = next(
        r
        for r in (await admin.get("/api/lifecycle/allocation")).json()["requests"]
        if r["employee_id"] == "003551"
    )
    async with get_sessionmaker()() as s:
        job = await s.get(Job, req["job"]["id"])
        prev = job.status
        job.status = "completed"
        await s.commit()
        try:
            data = (await admin.get("/api/lifecycle/allocation")).json()
            assert "003551" not in {r["employee_id"] for r in data["requests"]}
        finally:
            job.status = prev
            await s.commit()


@respx.mock(assert_all_called=False)
async def test_snapshots_kept_for_latest_runs_only(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import func, select

    from app.modules.lifecycle.models import ReconRow, Snapshot, SyncRun

    mock_systems(respx_mock)
    runs = [(await _sync())["run_id"] for _ in range(3)]
    async with get_sessionmaker()() as s:
        snap_runs = set((await s.scalars(select(Snapshot.run_id).distinct())).all())
        assert {str(r) for r in snap_runs} == set(runs[1:])
        # Reconciliation history keeps the configured retention.
        assert await s.scalar(select(func.count()).select_from(ReconRow).where(ReconRow.run_id == runs[0]))
        assert (await s.get(SyncRun, runs[0])).status == "success"
    detail = (await admin.get("/api/lifecycle/reconciliation/002100")).json()
    assert detail["assets"][0]["asset_tag"] == "LT0123" and detail["biostar"]


@respx.mock(assert_all_called=False)
async def test_sync_crash_marks_run_failed(admin, configured, respx_mock, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import select

    from app.modules.lifecycle import sync
    from app.modules.lifecycle.models import SyncRun

    def boom(*_: object, **__: object) -> None:
        raise RuntimeError("reconcile exploded")

    mock_systems(respx_mock)
    monkeypatch.setattr(sync, "reconcile", boom)
    with pytest.raises(RuntimeError):
        await _sync()
    async with get_sessionmaker()() as s:
        run = await s.scalar(select(SyncRun).order_by(SyncRun.started_at.desc()).limit(1))
    assert run.status == "failure" and run.finished_at is not None
    assert "reconcile exploded" in run.errors["crash"]


BS_OFFICE = "https://bs-office.test.local"


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_second_biostar_matched_on_last_six_digits(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    # Office BioStar: employee 003551 is user "1003551" (7 digits; SDP matches on the last 6).
    mock_systems(respx_mock)
    respx_mock.post(f"{BS_OFFICE}/api/login").mock(
        return_value=httpx.Response(200, headers={"bs-session-id": "o"}, json={"User": {}})
    )
    office = [{"user_id": "1003551", "name": "Office Person", "disabled": "false"}]
    respx_mock.get(f"{BS_OFFICE}/api/users").mock(
        return_value=httpx.Response(200, json={"UserCollection": {"total": "1", "rows": office}})
    )
    respx_mock.get(f"{BS_OFFICE}/api/user_groups").mock(
        return_value=httpx.Response(200, json={"UserGroupCollection": {"rows": []}})
    )
    respx_mock.post(f"{BS_OFFICE}/api/logout").mock(return_value=httpx.Response(200, json={}))
    prof = (
        await admin.post(
            "/api/core/connections",
            json={
                "system_type": "biostar",
                "name": "BS Office",
                "base_url": BS_OFFICE,
                "config": {"verify_tls": False},
            },
        )
    ).json()
    await admin.put(
        f"/api/core/connections/{prof['id']}/credentials/read",
        json={"auth_type": "username_password", "public": {"username": "r"}, "secrets": {"password": "p"}},
    )
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    values["biostar_sources"] = [{"profile_id": prof["id"]}]
    values["biostar_excluded_groups"] = ["kế toán"]  # 002100 is in group "Kế Toán" (case-insensitive)
    assert (await admin.put("/api/lifecycle/settings", json=values)).status_code == 200

    summary = await _sync()
    assert summary["status"] == "success", summary
    rows = {r["employee_id"]: r for r in (await admin.get("/api/lifecycle/reconciliation")).json()["items"]}
    assert "1003551" not in rows  # consolidated under the SDP employee ID
    assert rows["003551"]["cells"]["biostar"]["label"] == "Hoạt động"
    assert "BS Office (user 1003551)" in rows["003551"]["cells"]["biostar"]["detail"]
    assert rows["002100"]["cells"]["biostar"]["label"] == "Nhóm loại trừ"

    # "Tự động" main must skip a connection listed as an extra source: here BS E2E (created first) is the extra
    # source, so the automatic main is BS Office and both systems are still read.
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    values["biostar_profile_id"] = None
    values["biostar_sources"] = [{"profile_id": configured[1]["id"]}]
    assert (await admin.put("/api/lifecycle/settings", json=values)).status_code == 200
    await _sync()
    rows = {r["employee_id"]: r for r in (await admin.get("/api/lifecycle/reconciliation")).json()["items"]}
    # BS Office read as the (automatic) main system: its IDs are matched on the last 6 digits too.
    assert "BS Office (user 1003551)" in rows["003551"]["cells"]["biostar"]["detail"]
    assert "BS E2E (user 002100)" in rows["002100"]["cells"]["biostar"]["detail"]
    values["biostar_profile_id"] = configured[1]["id"]
    values["biostar_sources"] = [{"profile_id": prof["id"]}]
    assert (await admin.put("/api/lifecycle/settings", json=values)).status_code == 200

    # One BioStar unreadable → no BioStar judgement at all (never judge a system whose read failed).
    respx_mock.get(f"{BS_OFFICE}/api/users").mock(return_value=httpx.Response(500, json={}))
    summary = await _sync()
    rows = {r["employee_id"]: r for r in (await admin.get("/api/lifecycle/reconciliation")).json()["items"]}
    assert rows["003551"]["cells"]["biostar"]["status"] == "skipped"


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_stalled_job_goes_to_the_coordinator_not_the_operator(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.core.workflow.models import Job

    mock_systems(respx_mock)
    await _sync()
    me = (await admin.get("/api/core/me")).json()
    # The sync's own onboard job (RTR 1001), picked by key: an unordered .first() hit a random job (flaky), and the
    # session-wide database keeps it, so it is restored below for later tests that need it as a draft.
    async with get_sessionmaker()() as s:
        job = (
            await s.scalars(
                select(Job).where(Job.workflow_key == "lifecycle.onboard", Job.external_ref == "1001")
            )
        ).one()
        saved = (job.status, job.assignee_user_id, job.params, job.updated_at)
        job.status, job.assignee_user_id = "running", me["id"]
        job.params = {**job.params, "effective_date": "2020-01-01"}  # long past
        job.updated_at = datetime.now(UTC) - timedelta(hours=3)
        await s.commit()
    try:
        await _check_stalled(admin, job.id)
    finally:
        async with get_sessionmaker()() as s:
            j = await s.get(Job, job.id)
            assert j is not None
            j.status, j.assignee_user_id, j.params, j.updated_at = saved
            await s.commit()


async def _check_stalled(admin, job_id) -> None:  # type: ignore[no-untyped-def]
    items = {i["key"]: i for i in (await admin.get("/api/core/me/next")).json()["items"]}
    # As assignee: shown apart, not as work. As coordinator (job.assign): one actionable "kiểm tra worker".
    assert items[f"job:{job_id}"]["passive"] is True
    assert (
        items["jobs:stalled"]["priority"] == 1
        and items["jobs:stalled"]["href"] == "/lifecycle/jobs?status=needs"
    )
    late = {i["key"]: i for i in (await admin.get("/api/core/me/summary")).json()["items"]}["jobs:late"]
    assert (
        late["count"] == 0 and "assignee=me" in late["href"]
    )  # waiting on the system is not the person's lateness


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_sdp_user_of_an_rtr_employee_is_searched_when_the_list_skipped_it(
    configured, respx_mock
) -> None:  # type: ignore[no-untyped-def]
    """An RTR employee without a BioStar user: the SDP user the paged list skipped is still found by its ID."""
    from app.modules.lifecycle.settings import load as load_settings
    from app.modules.lifecycle.sync import _find_missing_sdp_users

    hidden = {"id": "h1", "name": "Hau. Nguyen Thi My", "employee_id": "003475"}

    def users(request: httpx.Request) -> httpx.Response:
        crit = json.loads(request.url.params["input_data"])["list_info"]["search_criteria"]
        return httpx.Response(200, json=sdp_ok("users", [hidden] if crit["value"] in "003475" else []))

    respx_mock.get(f"{SDP}/api/v3/users").mock(side_effect=users)
    async with get_sessionmaker()() as s:
        found = await _find_missing_sdp_users(
            s,
            await load_settings(s),
            [{"id": "u1", "employee_id": "003551"}],
            [],
            [{"employee_id": "003475", "created_at": "2026-10-01"}, {"employee_id": "003551"}],
        )
    assert [u["id"] for u in found] == ["h1"]


@respx.mock(assert_all_called=False)
async def test_sync_auto_cancels_and_reopens_job_with_request(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import select

    from app.core.workflow.models import Job

    routes = mock_systems(respx_mock)

    def set_status(name: str, stamp: int) -> None:
        rows = [
            {**r, "status": {"name": name}, "last_updated_time": {"value": str(stamp)}}
            if r["id"] == "1002"
            else r
            for r in REQUESTS
        ]
        routes["list"].mock(return_value=httpx.Response(200, json=sdp_ok("requests", rows)))

    async def job_status() -> str:
        async with get_sessionmaker()() as s:
            return (
                await s.scalars(
                    select(Job.status).where(Job.external_ref == "1002", Job.module_id == "lifecycle")
                )
            ).one()

    await _sync()
    assert await job_status() == "draft"
    set_status("Closed", 9_000_000_000_001)
    summary = await _sync()
    assert summary["jobs_cancelled"] >= 1 and await job_status() == "cancelled"
    set_status("Open", 9_000_000_000_002)
    summary = await _sync()
    assert summary["jobs_reopened"] == 1 and await job_status() == "draft"


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_unclaimed_jobs_notice(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    from types import SimpleNamespace

    from sqlalchemy import select

    from app.core.workflow.models import Job
    from app.modules.lifecycle.next_actions import load

    mock_systems(respx_mock)
    await _sync()
    me = (await admin.get("/api/core/me")).json()

    def unclaimed(items):  # type: ignore[no-untyped-def]
        return next((i for i in items if i["key"] == "jobs:unclaimed"), None)

    def count(item):  # type: ignore[no-untyped-def]
        return int(item["detail"].split()[0]) if item else 0

    async with get_sessionmaker()() as s:
        jobs = list(
            (
                await s.scalars(
                    select(Job).where(
                        Job.workflow_key.in_(
                            ["lifecycle.onboard", "lifecycle.offboard", "lifecycle.transfer"]
                        ),
                        Job.status.not_in(["completed", "cancelled"]),  # only these count as "waiting"
                    )
                )
            ).all()
        )
        assert len(jobs) >= 2
        for j in jobs:
            j.assignee_user_id = j.assignee_name = None
        await s.commit()
        user = SimpleNamespace(id=me["id"], has=lambda p: True)
        item = unclaimed(await load(s, user))
        assert item and item["kind"] == "notice" and item["priority"] == 4
        n = count(item)
        assert n >= 2
        # Claimed: gone from the count. A pending hand-over (lifecycle.assign) hides it too.
        jobs[0].assignee_user_id, jobs[0].assignee_name = me["id"], "Me"
        s.add(
            Job(
                workflow_key="lifecycle.assign",
                external_ref=str(jobs[1].id),
                status="running",
                subject_key="x",
                subject_label="x",
                params={},
                created_by="t",
                module_id="lifecycle",
                idempotency_key="u04-pending",
            )
        )
        await s.commit()
        assert count(unclaimed(await load(s, user))) == n - 2
        # Without lifecycle.job.execute (viewer): no notice.
        assert unclaimed(await load(s, SimpleNamespace(id=me["id"], has=lambda p: False))) is None


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_sync_reclassifies_stored_requests_without_kind(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import select

    from app.core.workflow.models import Job
    from app.modules.lifecycle.models import LifecycleRequest
    from tests.test_title_change_parse import PROMOTION

    mock_systems(respx_mock)
    async with get_sessionmaker()() as s:
        s.add(
            LifecycleRequest(
                id="9901",
                subject="(RTR-900) Thăng chức",
                status="Open",
                kind=None,
                created_at=datetime.now(UTC),
                parse_errors=["Chưa phân loại được loại biến động “Thăng chức”."],
                description_text=PROMOTION,
                sdp_updated_ms="1",
            )
        )
        await s.commit()
    summary = await _sync()
    assert "requests" not in (summary.get("errors") or {}), summary
    assert summary["requests_reclassified"] == 1, summary
    async with get_sessionmaker()() as s:
        r = await s.get(LifecycleRequest, "9901")
        assert r is not None and r.kind == "title_change" and r.parse_errors == []
        assert r.employee_id == "003237"
        # Wiring: sync re-classifies it, then auto-creates the title_change draft Job.
        job = await s.scalar(select(Job).where(Job.external_ref == "9901"))
        assert job is not None and job.workflow_key == "lifecycle.title_change"
        await s.delete(job)
        await s.delete(r)
        await s.commit()


async def test_reparse_ignores_old_requests_and_counts_reclassified(admin, configured) -> None:  # type: ignore[no-untyped-def]
    from datetime import timedelta

    from app.modules.lifecycle.models import LifecycleRequest
    from app.modules.lifecycle.settings import LifecycleSettings
    from app.modules.lifecycle.sync import reparse_unclassified
    from tests.test_title_change_parse import PROMOTION

    now = datetime.now(UTC)
    old = now - timedelta(days=LifecycleSettings().rtr_lookback_days + 5)
    async with get_sessionmaker()() as s:
        for rid, created in (("9911", now), ("9912", old)):
            s.add(LifecycleRequest(id=rid, subject="x", status="Open", kind=None, created_at=created, description_text=PROMOTION, sdp_updated_ms="1"))  # fmt: skip
        s.add(LifecycleRequest(id="9913", subject="x", status="Open", kind=None, created_at=now, description_text="không rõ", sdp_updated_ms="1"))  # fmt: skip
        await s.commit()
        assert await reparse_unclassified(s, LifecycleSettings()) == 1
        await s.commit()
        kinds = {i: (await s.get(LifecycleRequest, i)).kind for i in ("9911", "9912", "9913")}  # type: ignore[union-attr]
        assert kinds == {"9911": "title_change", "9912": None, "9913": None}
        for i in kinds:
            await s.delete(await s.get(LifecycleRequest, i))
        await s.commit()


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_reparse_failure_does_not_mark_sdp_failed(admin, configured, respx_mock, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.modules.lifecycle import sync as sync_mod

    async def boom(*_a, **_k):  # type: ignore[no-untyped-def]
        raise RuntimeError("parse bug")

    monkeypatch.setattr(sync_mod, "reparse_unclassified", boom)
    mock_systems(respx_mock)
    summary = await _sync()
    from app.modules.lifecycle.models import SyncRun

    async with get_sessionmaker()() as s:
        run = await s.get(SyncRun, uuid.UUID(summary["run_id"]))
        assert run is not None and "reparse" in run.errors and "requests" not in run.errors, (
            run and run.errors
        )
    assert "jobs_created" in summary  # only computed when the sdp source is OK
