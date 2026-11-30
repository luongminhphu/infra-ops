"""Automatic attendance drafts (hourly catch-up task) and the "Việc tiếp theo" item."""

from __future__ import annotations

from datetime import datetime

import respx
from sqlalchemy import delete, select

from app.core.db import get_sessionmaker
from app.core.timeutil import TZ
from app.modules.lifecycle.attendance_drafts import auto_compose
from app.modules.lifecycle.models import AttendanceDraft, SyncRun
from tests.test_attendance import ev
from tests.test_attendance_drafts import S, _cfg, _seed, clean  # noqa: F401  (fixture)
from tests.test_attendance_group_export import _mock_bs
from tests.test_lifecycle_api import configured  # noqa: F401  (fixture)


def vn(month: int, day: int, h: int, m: int = 0, year: int = 2026) -> datetime:
    return datetime(year, month, day, h, m, tzinfo=TZ)


async def run(now: datetime) -> dict:  # type: ignore[type-arg]
    async with get_sessionmaker()() as s:
        return await auto_compose(s, now)


async def drafts() -> list[AttendanceDraft]:
    async with get_sessionmaker()() as s:
        return list((await s.scalars(select(AttendanceDraft).order_by(AttendanceDraft.group_name))).all())


async def setup(admin, respx_mock, *names: str, auto: bool = True) -> None:  # type: ignore[no-untyped-def]
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    await _seed(["Alpha", "Beta"])
    r = await admin.put(S, json={**_cfg(*names), "auto_draft": auto})
    assert r.status_code == 200, r.text


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_schedule_and_catch_up(admin, configured, respx_mock, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await setup(admin, respx_mock, "Alpha", "Beta")
    # 26th 07:59 is still last period (10/2026); 08:00 is this month's
    assert (await run(vn(11, 26, 7, 59)))["period"] == "10/2026"
    assert {str(d.period_end) for d in await drafts()} == {"2026-10-25"}
    r = await run(vn(11, 26, 8))
    assert r["period"] == "11/2026" and r["composed"] == 2
    # worker was off until 3 Dec: the 11/2026 period is still the one composed (nothing new)
    assert (await run(vn(12, 3, 9)))["composed"] == 0
    # off until 3 Jan: catches up the period ending 25 Dec -> label 12/2026
    assert (await run(vn(1, 3, 9, year=2027)))["period"] == "12/2026"
    assert len(await drafts()) == 6
    before = {d.id: d.updated_at for d in await drafts()}
    await run(vn(1, 3, 10, year=2027))  # second run: nothing created or overwritten
    assert {d.id: d.updated_at for d in await drafts()} == before


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_off_and_cancelled(admin, configured, respx_mock, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await setup(admin, respx_mock, "Alpha", "Beta", auto=False)
    assert await run(vn(11, 27, 9)) == {"skipped": "off"} and await drafts() == []
    await admin.put(S, json={**_cfg("Alpha", "Beta"), "auto_draft": True})  # enabling mid-period composes now
    assert (await run(vn(11, 27, 9)))["composed"] == 2
    async with get_sessionmaker()() as s:
        d = (await s.scalars(select(AttendanceDraft).where(AttendanceDraft.group_name == "Beta"))).one()
        d.status = "cancelled"
        await s.commit()
    await run(vn(11, 27, 10))
    assert {d.group_name: d.status for d in await drafts()} == {"Alpha": "draft", "Beta": "cancelled"}


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_error_retries_and_no_snapshot(admin, configured, respx_mock, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await setup(admin, respx_mock, "Alpha", "Gamma")  # Gamma has no members -> error
    now = vn(11, 27, 9)
    for n in (1, 2, 3, 3, 3):
        await run(now)
        assert {d.group_name: (d.status, d.attempts) for d in await drafts()} == {
            "Alpha": ("draft", 1),
            "Gamma": ("error", n),
        }
    # a general failure (no complete BioStar snapshot) burns nothing
    async with get_sessionmaker()() as s:
        await s.execute(delete(SyncRun).where(SyncRun.started_at >= datetime(2100, 1, 1, tzinfo=TZ)))
        d = (await s.scalars(select(AttendanceDraft).where(AttendanceDraft.group_name == "Gamma"))).one()
        d.attempts = 1
        await s.commit()
    assert "error" in await run(now) and (await drafts())[1].attempts == 1


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_next_action_one_per_period(admin, client, configured, respx_mock, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await setup(admin, respx_mock, "Alpha", "Beta")
    await run(vn(11, 27, 9))

    async def mine(c) -> list[dict]:  # type: ignore[no-untyped-def,type-arg]
        items = (await c.get("/api/core/me/next")).json().get("items", [])  # 403 body has none
        return [i for i in items if i["kind"] == "attendance_drafts"]

    (it,) = await mine(admin)
    assert it["title"] == "Email chấm công kỳ 11/2026: 2 nhóm chờ gửi"
    assert it["href"] == "/lifecycle/attendance?tab=groups&period=11/2026"
    async with get_sessionmaker()() as s:
        a, b = (await s.scalars(select(AttendanceDraft).order_by(AttendanceDraft.group_name))).all()
        a.status = "sent"
        await s.commit()
        assert "1 nhóm" in (await mine(admin))[0]["title"]
        b.status = "error"
        await s.commit()
        assert (await mine(admin))[0]["title"] == "Email chấm công kỳ 11/2026: 1 nhóm lỗi soạn"
        b.status = "cancelled"
        await s.commit()
    assert await mine(admin) == []
    await client.login("att-auto-viewer@test.local")  # first login = Viewer: no send permission
    async with get_sessionmaker()() as s:
        (await s.scalars(select(AttendanceDraft))).first().status = "draft"  # type: ignore[union-attr]
        await s.commit()
    assert await mine(client) == []


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_incomplete_read_is_error_not_draft(admin, configured, respx_mock, clean, monkeypatch) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from app.modules.lifecycle import attendance_drafts

    real = attendance_drafts.build_report

    async def partial(*a, **k):  # type: ignore[no-untyped-def]
        rep = await real(*a, **k)
        rep.errors.append("BioStar: không đọc được")
        return rep

    monkeypatch.setattr(attendance_drafts, "build_report", partial)
    await setup(admin, respx_mock, "Alpha")
    await run(vn(11, 27, 9))
    (d,) = await drafts()
    assert (d.status, d.attempts) == ("error", 1) and "Đọc thiếu nguồn" in d.status_detail
    await run(vn(11, 27, 10))
    assert (await drafts())[0].attempts == 2


async def test_auto_compose_expires_stale_sending(admin, configured, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from datetime import UTC, timedelta
    from datetime import datetime as dt

    from sqlalchemy import update

    await admin.put(S, json={**_cfg("Alpha"), "auto_draft": False})
    async with get_sessionmaker()() as s:
        s.add(AttendanceDraft(
            period_end=dt(2026, 11, 25).date(), group_id="a" * 32, group_name="Alpha", to=[], cc=[],
            subject="s", body="b", filename="f.xlsx", status="sending",
        ))  # fmt: skip
        await s.commit()
        await s.execute(update(AttendanceDraft).values(updated_at=dt.now(UTC) - timedelta(minutes=11)))
        await s.commit()
    await run(vn(11, 27, 9))
    assert [d.status for d in await drafts()] == ["unknown"]
