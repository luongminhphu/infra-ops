"""Shared build_report: last-5-digit collisions, truncated logs, pay periods, group export."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from openpyxl import load_workbook
from sqlalchemy import delete

from app.core.db import get_sessionmaker
from app.modules.lifecycle import attendance
from app.modules.lifecycle.attendance import (
    Report,
    latest_closed_period,
    match_users,
    period_for_label,
    period_label,
    to_xlsx,
)
from app.modules.lifecycle.models import Snapshot, SyncRun
from tests.test_attendance import ev
from tests.test_lifecycle_api import BS, configured  # noqa: F401  (fixture)


def test_pay_periods_cross_year() -> None:
    assert period_for_label(2027, 1) == (date(2026, 12, 26), date(2027, 1, 25))
    assert period_for_label(2026, 11) == (date(2026, 10, 26), date(2026, 11, 25))
    assert latest_closed_period(date(2026, 11, 26)) == (date(2026, 10, 26), date(2026, 11, 25))
    assert latest_closed_period(date(2026, 11, 25)) == (date(2026, 9, 26), date(2026, 10, 25))
    assert latest_closed_period(date(2027, 1, 10)) == (date(2026, 11, 26), date(2026, 12, 25))
    assert latest_closed_period(date(2026, 12, 31)) == (date(2026, 11, 26), date(2026, 12, 25))
    assert period_label(date(2027, 1, 25)) == "01/2027"


def test_last_five_digits_collisions_are_not_merged() -> None:
    r = Report(["100008", "00008", "003551"], date(2026, 11, 2), date(2026, 11, 2))
    users = [{"user_id": "200008"}, {"user_id": "1003551"}, {"user_id": "2003551"}]
    assert match_users(r.employee_ids, users, r, "BS") == {}  # both clashes: nothing matched
    assert r.unresolved == {"100008", "00008", "003551"} and len(r.collisions) == 2
    out = io.BytesIO(to_xlsx(r))
    notes = [row[0] for row in load_workbook(out)["Ghi chú"].iter_rows(values_only=True)]
    assert any("Trùng 5 số cuối" in (n or "") and "200008" in n for n in notes)
    # one requested ID, one BioStar user: fine
    assert match_users(["003551"], [{"user_id": "1003551"}]) == {"1003551": "003551"}


async def _mock_bs(respx_mock, events: list) -> None:  # type: ignore[no-untyped-def,type-arg]
    respx_mock.post(f"{BS}/api/login").mock(
        return_value=httpx.Response(200, headers={"bs-session-id": "s"}, json={"User": {}})
    )
    respx_mock.get(f"{BS}/api/user_groups").mock(
        return_value=httpx.Response(200, json={"UserGroupCollection": {"rows": []}})
    )
    respx_mock.post(f"{BS}/api/logout").mock(return_value=httpx.Response(200, json={}))
    respx_mock.get(f"{BS}/api/users").mock(
        return_value=httpx.Response(
            200,
            json={
                "UserCollection": {
                    "total": "3",
                    "rows": [
                        {"user_id": "200008", "name": "A"},
                        {"user_id": "1003551", "name": "B"},
                        {"user_id": "004000", "name": "C"},
                    ],
                }
            },
        )
    )
    respx_mock.post(f"{BS}/api/events/search").mock(
        return_value=httpx.Response(200, json={"EventCollection": {"rows": events}})
    )


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_export_collision_and_truncation(admin, configured, respx_mock, monkeypatch) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    body = {"employee_ids": "100008\n00008\n003551", "date_from": "2026-11-02", "date_to": "2026-11-02"}
    resp = await admin.post("/api/lifecycle/attendance/export", json=body)
    assert resp.status_code == 200, resp.text
    assert resp.headers["x-not-found"] == "0"  # clashed IDs are unresolved, not "missing"
    wb = load_workbook(io.BytesIO(resp.content))
    assert [r[0] for r in wb["Tổng hợp theo ngày"].iter_rows(min_row=6, values_only=True)] == ["003551"]
    assert sum("Trùng 5 số cuối" in (r[0] or "") for r in wb["Ghi chú"].iter_rows(values_only=True)) == 1

    monkeypatch.setattr(attendance, "SEARCH_MAX_ROWS", 1)  # one event == "cut"
    resp = await admin.post("/api/lifecycle/attendance/export", json={**body, "employee_ids": "003551"})
    assert resp.headers["x-read-errors"] == "1"
    from urllib.parse import unquote

    assert "dữ liệu bị cắt ở 1 lượt quẹt" in unquote(resp.headers["x-read-error-detail"])


@pytest.fixture
async def clean_runs():  # type: ignore[no-untyped-def]
    yield
    async with get_sessionmaker()() as s:
        await s.execute(delete(SyncRun).where(SyncRun.started_at >= datetime(2100, 1, 1, tzinfo=UTC)))
        await s.commit()


async def _seed_members() -> None:
    at = datetime(2100, 1, 1, 3, 30, tzinfo=UTC)
    async with get_sessionmaker()() as s:
        run = SyncRun(trigger="manual", status="success", started_at=at, finished_at=at, stats={}, errors={})
        s.add(run)
        await s.flush()
        for i, (uid, active) in enumerate([("1003551", True), ("004000", False)]):
            s.add(
                Snapshot(
                    run_id=run.id,
                    system="biostar_user",
                    external_id=str(i),
                    data={
                        "user_id": uid,
                        "employee_id": uid,
                        "name": uid,
                        "group": "Kế toán",
                        "active": active,
                        "source": "BS",
                    },
                )
            )
        await s.commit()


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_group_export(admin, client, configured, respx_mock, clean_runs) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    url = "/api/lifecycle/attendance/groups/{}/export"
    r = await admin.put(
        "/api/lifecycle/attendance/settings",
        json={"groups": [{"name": "Kế toán Đông", "biostar_groups": ["Kế toán"]}]},
    )
    gid = r.json()["groups"][0]["id"]
    assert (await admin.post(url.format("nope"), json={"period": "11/2026"})).status_code == 404
    assert (await admin.post(url.format(gid), json={"period": "13/2026"})).status_code == 422
    await _seed_members()
    resp = await admin.post(url.format(gid), json={"period": "11/2026"})
    assert resp.status_code == 200, resp.text
    assert 'filename="ChamCong_ke-toan-dong_2026-11.xlsx"' in resp.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(resp.content))
    daily = list(wb["Tổng hợp theo ngày"].iter_rows(min_row=6, values_only=True))
    assert {r[0] for r in daily} == {"1003551", "004000"} and len(daily) == 2 * 31  # 26/10..25/11
    notes = [r[0] or "" for r in wb["Ghi chú"].iter_rows(values_only=True)]
    assert any("26/10/2026 – 25/11/2026" in n for n in notes)
    assert any("Thành viên theo nhóm BioStar (Kế toán) tại 01/01/2100 10:30" in n for n in notes)
    assert any("Không còn hoạt động" in n and "004000" in n for n in notes)
    audit = (
        await admin.get("/api/core/audit", params={"action": "lifecycle.attendance_group_exported"})
    ).json()
    assert audit["items"] and "Kế toán Đông" in audit["items"][0]["message"]
    await client.login("att-grp-exp-viewer@test.local")  # first login = Viewer
    assert (await client.post(url.format(gid), json={"period": "11/2026"})).status_code == 403
    await admin.put("/api/lifecycle/attendance/settings", json={})
