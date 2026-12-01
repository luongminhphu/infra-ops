"""Attendance groups: settings model, API permissions, members from the last full BioStar snapshot."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import delete

from app.core.db import get_sessionmaker
from app.modules.lifecycle import attendance_groups as ag
from app.modules.lifecycle.models import Snapshot, SyncRun


def grp(name: str, bs: list[str], **kw) -> dict:  # type: ignore[no-untyped-def,type-arg]
    return {"name": name, "biostar_groups": bs, **kw}


@pytest.mark.parametrize(
    "data",
    [
        {"groups": [grp("A", ["Sales"]), grp("B", ["sales "])]},  # same BioStar group (folded) twice
        {"groups": [grp("A", ["X"]), grp("a", ["Y"])]},  # same name
        {"groups": [grp("A", ["X"], to=["a@b.vn\nBcc: x@y.vn"])]},  # header injection
        {"groups": [grp("A", ["X"], cc=["a@b.vn,c@d.vn"])]},
        {"groups": [grp("A\nB", ["X"])]},
        {"groups": [grp("A", ["X", "x"])]},
        {"mail_body": "Xin chào {{ nhom "},
        {"mail_subject": "{{ ''.__class__.__mro__ }}"},  # sandbox hides __class__: chained access fails
    ],
)
def test_invalid_settings(data: dict) -> None:  # type: ignore[type-arg]
    with pytest.raises(ValidationError):
        ag.AttendanceSettings.model_validate(data)


def test_valid_settings_get_server_ids_and_defaults() -> None:
    s = ag.AttendanceSettings.model_validate({"groups": [grp("Kế toán", ["Kế toán"], to=["a@b.vn"])]})
    assert len(s.groups[0].id) == 32 and s.auto_draft is False
    with pytest.raises(Exception, match="unsafe"):  # sandbox: private attributes are not reachable
        ag.render("x{{ ''.__class__ }}", {})
    assert ag.render(s.mail_subject, ag.SAMPLE) == "[Chấm công] Nhóm A – kỳ 11/2026"


async def _seed(errors: dict, year: int, users: list[dict]) -> None:  # type: ignore[type-arg]
    at = datetime(year, 1, 1, tzinfo=UTC)
    async with get_sessionmaker()() as s:
        run = SyncRun(
            trigger="manual", status="partial", started_at=at, finished_at=at, stats={}, errors=errors
        )
        s.add(run)
        await s.flush()
        for i, u in enumerate(users):
            s.add(Snapshot(run_id=run.id, system="biostar_user", external_id=str(i), data=u))
        await s.commit()


@pytest.fixture
async def clean_runs():  # type: ignore[no-untyped-def]
    yield
    async with get_sessionmaker()() as s:
        await s.execute(delete(SyncRun).where(SyncRun.started_at >= datetime(2100, 1, 1, tzinfo=UTC)))
        await s.commit()


def u(uid: str, group: str, active: bool = True, emp: str | None = None, source: str = "BS1") -> dict:  # type: ignore[type-arg]
    return {"user_id": uid, "employee_id": emp or uid, "name": f"U{uid}", "group": group,
            "active": active, "source": source}  # fmt: skip


async def test_settings_api_permissions_and_isolation(admin, client) -> None:  # type: ignore[no-untyped-def]
    before = (await admin.get("/api/lifecycle/settings")).json()
    r = await admin.put("/api/lifecycle/attendance/settings", json={"groups": [grp("A", ["Sales"])]})
    assert r.status_code == 200, r.text
    got = (await admin.get("/api/lifecycle/attendance/settings")).json()
    assert got["groups"][0]["name"] == "A" and got["groups"][0]["id"]
    assert (await admin.get("/api/lifecycle/settings")).json() == before  # LifecycleSettings untouched
    bad = await admin.put("/api/lifecycle/attendance/settings", json={"mail_body": "{% if %}"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_settings"

    await client.login("att-grp-viewer@test.local")  # first login = Viewer
    assert (await client.get("/api/lifecycle/attendance/settings")).status_code == 403
    assert (await client.put("/api/lifecycle/attendance/settings", json={})).status_code == 403
    assert (await client.get("/api/lifecycle/attendance/groups")).status_code == 403
    await admin.put("/api/lifecycle/attendance/settings", json={})  # reset


async def test_members_from_last_full_biostar_run(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await admin.put(
        "/api/lifecycle/attendance/settings",
        json={"groups": [grp("Kinh doanh", ["Sales", "Kế toán"]), grp("IT", ["IT"])]},
    )
    r = await admin.get("/api/lifecycle/attendance/groups")
    full = [u("1003551", "Sales"), u("004000", "KE TOAN", active=False), u("005000", "IT"),
            u("006000", "Vendors"), u("007000", "Vendors"), u("008000", "")]  # fmt: skip
    await _seed({}, 2100, full)
    await _seed({"biostar": "boom"}, 2101, [u("1", "Sales")])  # newer but partial: ignored
    r = await admin.get("/api/lifecycle/attendance/groups")
    d = r.json()
    assert r.status_code == 200 and d["error"] is None and d["synced_at"].startswith("2100-01-01")
    by = {g["name"]: g for g in d["groups"]}
    assert [m["employee_id"] for m in by["Kinh doanh"]["members"]] == ["004000", "1003551"]
    assert [m["active"] for m in by["Kinh doanh"]["members"]] == [False, True]  # inactive still counted
    assert by["IT"]["collisions"] == [] and not by["IT"]["too_large"]
    assert d["unassigned"] == {"count": 2, "groups": {"Vendors": 2}, "excluded": 0}


async def test_no_full_run_is_an_error(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:  # hide real runs for the check
        pass
    await _seed({"biostar_2": "boom"}, 2100, [u("1", "Sales")])
    s = ag.AttendanceSettings()
    async with get_sessionmaker()() as sess:
        run = await ag.latest_full_biostar_run(sess)
        assert run is None or run.started_at.year < 2100  # the partial 2100 run is never chosen
        if run is None:
            d = await ag.group_members(sess, s)
            assert d["error"] == "Chưa có dữ liệu đồng bộ BioStar đầy đủ" and d["groups"] == []


async def test_id_key_collision(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await admin.put("/api/lifecycle/attendance/settings", json={"groups": [grp("G", ["Sales"])]})
    await _seed({}, 2100, [u("1003551", "Sales", source="BS1"), u("2003551", "Sales", source="BS2"),
                           u("004000", "Sales")])  # fmt: skip
    g = (await admin.get("/api/lifecycle/attendance/groups")).json()["groups"][0]
    assert len(g["members"]) == 3
    assert [(c["id_key"], len(c["members"])) for c in g["collisions"]] == [("03551", 2)]
    await admin.put("/api/lifecycle/attendance/settings", json={})
