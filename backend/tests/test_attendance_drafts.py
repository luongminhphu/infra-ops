"""Attendance mail drafts: compose / re-compose, edit, cancel, files, permissions."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime

import pytest
import respx
from openpyxl import load_workbook
from sqlalchemy import delete, select

from app.core.db import get_sessionmaker
from app.modules.lifecycle.models import AttendanceDraft, Snapshot, SyncRun
from tests.test_attendance import ev
from tests.test_attendance_group_export import _mock_bs
from tests.test_lifecycle_api import configured  # noqa: F401  (fixture)

D = "/api/lifecycle/attendance/drafts"
IDS = ["1003551", "004000"]  # on the mocked BioStar user list
S = "/api/lifecycle/attendance/settings"


@pytest.fixture
async def clean():  # type: ignore[no-untyped-def]
    yield
    async with get_sessionmaker()() as s:
        await s.execute(delete(SyncRun).where(SyncRun.started_at >= datetime(2100, 1, 1, tzinfo=UTC)))
        await s.execute(delete(AttendanceDraft))
        await s.commit()


async def _seed(groups: list[str], ids: list[str] = IDS) -> None:
    at = datetime(2100, 1, 1, 3, 30, tzinfo=UTC)
    async with get_sessionmaker()() as s:
        run = SyncRun(trigger="manual", status="success", started_at=at, finished_at=at, stats={}, errors={})
        s.add(run)
        await s.flush()
        for i, g in enumerate(groups):
            u = {"user_id": ids[i], "employee_id": ids[i], "name": f"U{i}", "group": g,
                 "active": True, "source": "BS"}  # fmt: skip
            s.add(Snapshot(run_id=run.id, system="biostar_user", external_id=str(i), data=u))
        await s.commit()


def _cfg(*names: str) -> dict:  # type: ignore[type-arg]
    return {"groups": [{"name": n, "biostar_groups": [n], "to": [f"{n.lower()}@x.vn"], "cc": ["cc@x.vn"]}
                       for n in names]}  # fmt: skip


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_compose_edit_cancel_files(admin, client, configured, respx_mock, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    await _seed(["Alpha", "Beta"])
    await admin.put(
        S, json=_cfg("Alpha", "Beta", "Gamma")
    )  # Gamma has no members -> error, others still compose
    r = await admin.post(f"{D}/compose", json={"period": "11/2026"})
    assert r.status_code == 200, r.text
    items = {i["group_name"]: i for i in r.json()}
    a = items["Alpha"]
    assert a["status"] == "draft" and a["employee_count"] == 1 and a["has_file"]
    assert a["to"] == ["alpha@x.vn"] and a["cc"] == ["cc@x.vn"]
    assert a["subject"] == "[Chấm công] Alpha – kỳ 11/2026" and "26/10/2026 đến 25/11/2026" in a["body"]
    assert a["synced_at"].startswith("2100-01-01") and a["missing_count"] == 0
    assert items["Gamma"]["status"] == "error" and not items["Gamma"]["has_file"]
    assert items["Beta"]["status"] == "draft" and items["Beta"]["employee_count"] == 1

    got = await admin.get(f"{D}?period=11/2026")
    assert [i["group_name"] for i in got.json()] == ["Alpha", "Beta", "Gamma"]
    assert (await admin.get(f"{D}?period=12/2026")).json()[0]["status"] == "none"

    f = await admin.get(f"{D}/{a['id']}/file")
    assert f.status_code == 200 and f.headers["x-data-at"].startswith("2100-01-01")
    assert load_workbook(io.BytesIO(f.content))["Tổng hợp theo ngày"].max_row == 36

    z = await admin.get(f"{D}/files.zip?period=11/2026")
    assert z.status_code == 200
    assert sorted(zipfile.ZipFile(io.BytesIO(z.content)).namelist()) == [
        "ChamCong_alpha_2026-11.xlsx", "ChamCong_beta_2026-11.xlsx"]  # fmt: skip
    assert (await admin.get(f"{D}/files.zip?period=10/2026")).status_code == 404

    # PATCH: subject/body only, not To/CC
    p = await admin.patch(f"{D}/{a['id']}", json={"subject": "Mới", "body": "Nội dung mới"})
    assert p.status_code == 200 and p.json()["subject"] == "Mới"
    assert (await admin.patch(f"{D}/{a['id']}", json={"to": ["evil@x.vn"]})).status_code == 422
    assert (await admin.patch(f"{D}/{a['id']}", json={"subject": "a\nb"})).status_code == 422

    # re-compose refreshes an unsent draft (subject back to template) but never touches a sent one
    r = await admin.post(f"{D}/compose", json={"period": "11/2026", "group_ids": [a["group_id"]]})
    assert {i["group_name"]: i for i in r.json()}["Alpha"]["subject"] == a["subject"]
    async with get_sessionmaker()() as s:
        d = await s.get(AttendanceDraft, __import__("uuid").UUID(a["id"]))
        d.status = "sent"
        await s.commit()
    r = await admin.post(f"{D}/compose", json={"period": "11/2026", "group_ids": [a["group_id"]]})
    assert {i["group_name"]: i for i in r.json()}["Alpha"]["status"] == "sent"
    assert (await admin.patch(f"{D}/{a['id']}", json={"subject": "x"})).status_code == 409
    assert (await admin.post(f"{D}/{a['id']}/cancel")).status_code == 409

    b = items["Beta"]
    assert (await admin.post(f"{D}/{b['id']}/cancel")).json()["status"] == "cancelled"
    audit = (
        await admin.get("/api/core/audit", params={"action": "lifecycle.attendance_draft_composed"})
    ).json()
    assert len(audit["items"]) >= 3

    # removing a group from the configuration cancels its unsent draft
    await admin.put(S, json=_cfg("Alpha"))
    async with get_sessionmaker()() as s:
        st = {d.group_name: d.status for d in await s.scalars(select(AttendanceDraft))}
    assert st["Gamma"] == "cancelled" and st["Alpha"] == "sent"
    await admin.put(S, json={})


async def test_draft_permissions(admin, client, clean) -> None:  # type: ignore[no-untyped-def]
    await admin.put(S, json=_cfg("Alpha"))
    await client.login("att-draft-viewer@test.local")  # first login = Viewer
    assert (await client.get(f"{D}?period=11/2026")).status_code == 403
    assert (await client.post(f"{D}/compose", json={"period": "11/2026"})).status_code == 403
    uid = "00000000-0000-0000-0000-000000000001"
    assert (await client.patch(f"{D}/{uid}", json={"subject": "x"})).status_code == 403
    assert (await client.post(f"{D}/{uid}/cancel")).status_code == 403
    assert (await client.get(f"{D}/{uid}/file")).status_code == 403
    assert (await client.get(f"{D}/files.zip?period=11/2026")).status_code == 403
    await admin.put(S, json={})


async def test_preview_reports_collision(admin, clean) -> None:  # type: ignore[no-untyped-def]
    await _seed(["A", "B"], ["200008", "1003551"])
    r = await admin.post("/api/lifecycle/attendance/preview", json={"employee_ids": "100008\n00008\n003551"})
    assert r.status_code == 200, r.text
    st = {i["employee_id"]: i["status"] for i in r.json()["items"]}
    assert st["100008"] == st["000008"] == "collision" and st["003551"] != "collision"
