"""Attendance ignores BioStar accounts in the excluded groups (vendor 1090001150 vs employee 101150)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import respx
from sqlalchemy import delete

from app.core.db import get_sessionmaker
from app.modules.lifecycle.attendance import build_report, is_excluded
from app.modules.lifecycle.models import SyncRun
from tests.test_attendance import ev
from tests.test_attendance_groups import _seed, clean_runs, grp, u  # noqa: F401  (fixture)
from tests.test_lifecycle_api import BS, configured  # noqa: F401  (fixture)

RAW = [
    {"user_id": "101150", "name": "Nguyễn Văn A", "user_group_id": {"id": "1", "name": "Office"}},
    {"user_id": "1090001150", "name": "Vendor A", "user_group_id": {"id": "2", "name": "Vendor"}},
]


async def _set_excluded(admin, groups: list[str]) -> None:  # type: ignore[no-untyped-def]
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    r = await admin.put("/api/lifecycle/settings", json={**values, "biostar_excluded_groups": groups})
    assert r.status_code == 200, r.text


def _mock_bs(respx_mock, rows=RAW) -> None:  # type: ignore[no-untyped-def]
    respx_mock.post(f"{BS}/api/login").mock(
        return_value=httpx.Response(200, headers={"bs-session-id": "s"}, json={"User": {}})
    )
    respx_mock.get(f"{BS}/api/user_groups").mock(
        return_value=httpx.Response(200, json={"UserGroupCollection": {"rows": []}})
    )
    respx_mock.post(f"{BS}/api/logout").mock(return_value=httpx.Response(200, json={}))
    respx_mock.get(f"{BS}/api/users").mock(
        return_value=httpx.Response(200, json={"UserCollection": {"total": str(len(rows)), "rows": rows}})
    )
    respx_mock.post(f"{BS}/api/events/search").mock(
        return_value=httpx.Response(
            200, json={"EventCollection": {"rows": [ev("101150", "2026-11-02T01:00:00.00Z")]}}
        )
    )


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_build_report_skips_excluded_group(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    _mock_bs(respx_mock)
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    try:
        await _set_excluded(admin, [])
        async with get_sessionmaker()() as s:
            r = await build_report(s, ["001150"], date(2026, 11, 2), date(2026, 11, 3))
        assert r.unresolved == {"001150"} and r.collisions and not r.scans  # collision as before

        await _set_excluded(admin, ["vendor"])  # case differs on purpose
        async with get_sessionmaker()() as s:
            r = await build_report(s, ["001150"], date(2026, 11, 2), date(2026, 11, 3))
        assert not r.unresolved and not r.collisions and len(r.scans) == 1
        assert r.scans[0].employee_id == "001150"
        assert len(r.notes) == 1 and "Mã NV 001150 – bỏ qua tài khoản BioStar 1090001150" in r.notes[0], (
            r.notes
        )
        # not blocked (001150 itself is not excluded): the note names the account counted instead
        assert "đang tính theo tài khoản 101150" in r.notes[0], r.notes
    finally:
        await admin.put("/api/lifecycle/settings", json=values)


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_blocked_id_is_not_matched_to_other_account(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    rows = [
        {"user_id": "001150", "name": "Ex", "user_group_id": {"id": "3", "name": "0.NGHIVIEC"}},
        {"user_id": "201150", "name": "Other", "user_group_id": {"id": "1", "name": "Office"}},
    ]
    _mock_bs(respx_mock, rows)
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    try:
        await _set_excluded(admin, ["0.NGHIVIEC"])
        async with get_sessionmaker()() as s:
            r = await build_report(s, ["001150"], date(2026, 11, 2), date(2026, 11, 3))
        assert not r.scans and not r.collisions and "001150" in r.not_found
        assert len(r.notes) == 1 and "001150 – bỏ qua tài khoản BioStar 001150" in r.notes[0]
        assert r.notes[0].endswith("(không khớp sang tài khoản khác)."), r.notes
    finally:
        await admin.put("/api/lifecycle/settings", json=values)


def test_is_excluded_never_raises() -> None:
    ex = {"vendor"}
    assert not is_excluded({"user_id": "1"}, ex)
    assert not is_excluded({"user_id": "1", "user_group_id": {"id": 7}}, ex)
    assert not is_excluded({"group": None}, ex) and not is_excluded({"group": ""}, ex)
    assert is_excluded({"user_group_id": {"name": "Vendor"}}, ex) and is_excluded({"group": "VENDOR"}, ex)


async def test_preview_and_group_members_skip_excluded(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    users = [
        u("101150", "Office"),
        u("1090001150", "Vendor"),
        u("200001", "Vendor"),
    ]
    await _seed({}, 2100, users)
    await admin.put("/api/lifecycle/attendance/settings", json={"groups": [grp("G", ["Office", "Vendor"])]})
    body = {"employee_ids": "001150"}
    try:
        await _set_excluded(admin, [])
        r = await admin.post("/api/lifecycle/attendance/preview", json=body)
        assert r.json()["items"][0]["status"] == "collision"
        d = (await admin.get("/api/lifecycle/attendance/groups")).json()
        assert len(d["groups"][0]["members"]) == 3

        await _set_excluded(admin, ["vendor"])
        r = await admin.post("/api/lifecycle/attendance/preview", json=body)
        assert r.json()["items"][0]["status"] != "collision"
        d = (await admin.get("/api/lifecycle/attendance/groups")).json()
        assert [m["user_id"] for m in d["groups"][0]["members"]] == ["101150"]
    finally:
        await admin.put("/api/lifecycle/attendance/settings", json={})
        await admin.put("/api/lifecycle/settings", json=values)
        async with get_sessionmaker()() as s:
            await s.execute(delete(SyncRun).where(SyncRun.started_at >= datetime(2100, 1, 1, tzinfo=UTC)))
            await s.commit()
