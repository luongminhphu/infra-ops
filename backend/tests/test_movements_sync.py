"""Phase 85 T-03: handover ledger rows written by the SDP sync (holder changes outside a Job)."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import respx
from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.modules.lifecycle.models import AssetMovement, Snapshot, SyncRun
from app.modules.lifecycle.movements import diff_holders, record_movement
from tests.lifecycle_fixtures import ms, sdp_ok
from tests.test_lifecycle_api import _sync, configured, mock_systems  # noqa: F401 (fixture)


def _a(i: str, user: str | None) -> dict[str, Any]:
    return {"id": i, "user_id": user, "user_name": f"name-{user}" if user else None}


def test_diff_holders_pure() -> None:
    prev = {
        "1": _a("1", "A"),
        "2": _a("2", None),
        "3": _a("3", "A"),
        "4": _a("4", "A"),
        "gone": _a("gone", "A"),
    }
    cur = [_a("1", "B"), _a("2", "B"), _a("3", None), _a("4", "A"), _a("new", "B")]
    got = [(d, a["id"], u, n) for d, a, u, n in diff_holders(prev, cur)]
    assert got == [
        ("return", "1", "A", "name-A"),
        ("handover", "1", "B", "name-B"),
        ("handover", "2", "B", "name-B"),
        ("return", "3", "A", "name-A"),
    ]


def _raw(i: str, user: str | None, day: int | str | None = None) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "id": i,
        "name": f"PC-{i}",
        "asset_tag": f"T-{i}",
        "product": {"name": "Dell", "product_type": {"name": "Laptop"}},
        "state": {"name": "In Use" if user else "In Store"},
    }
    if user:
        raw["user"] = {"id": user, "name": "x"}
    if day == "now":
        raw["last_updated_time"] = {"value": str(int(time.time() * 1000))}
    elif day:
        raw["last_updated_time"] = ms(int(day))
    return raw


def _serve(routes: dict[str, respx.Route], rows: list[dict[str, Any]] | None) -> None:
    routes["workstations"].mock(return_value=httpx.Response(200, json=sdp_ok("workstations", [])))
    routes["assets"].mock(
        return_value=httpx.Response(200, json=sdp_ok("assets", rows))
        if rows is not None
        else httpx.Response(500, json={})
    )


async def _sync_scheduled() -> dict[str, Any]:
    from datetime import date

    from app.modules.lifecycle.sync import run_sync

    async with get_sessionmaker()() as s:
        return await run_sync(s, trigger="scheduled", today=date(2026, 11, 16))


async def _rows(*ids: str) -> list[AssetMovement]:
    async with get_sessionmaker()() as s:
        return list(
            (
                await s.scalars(
                    select(AssetMovement).where(AssetMovement.asset_id.in_(ids)).order_by(AssetMovement.id)
                )
            ).all()
        )


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_sync_records_holder_changes(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    n = uuid.uuid4().hex[:6]
    a, b = f"mvA{n}", f"mvB{n}"
    _serve(routes, [_raw(a, "u2"), _raw(b, None)])
    # Other test files may leave extra BioStar profiles (partial run); only the SDP asset read matters here.
    assert (await _sync())["status"] in ("success", "partial")
    assert await _rows(a, b) == []  # first run with assets: no baseline, nothing written

    # u2 -> u1 (updated after the baseline run), and b handed to u1 outside any Job.
    _serve(routes, [_raw(a, "u1", "now"), _raw(b, "u1", "now")])
    assert (await _sync())["movements"] == 3
    rows = await _rows(a, b)
    assert [(r.asset_id, r.direction, r.sdp_user_id, r.employee_id, r.source) for r in rows] == [
        (a, "return", "u2", "002100", "sync"),
        (a, "handover", "u1", "003551", "sync"),
        (b, "handover", "u1", "003551", "sync"),
    ]
    assert rows[1].at_source == "sdp_updated"

    assert (await _sync())["movements"] == 0  # nothing changed
    assert len(await _rows(a, b)) == 3


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_failed_asset_read_keeps_old_baseline(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    a = f"mvC{uuid.uuid4().hex[:6]}"
    _serve(routes, [_raw(a, "u2")])
    base = await _sync()
    for _ in range(3):  # several runs that cannot read the assets
        _serve(routes, None)
        bad = await _sync()
        assert bad["status"] == "partial" and "movements" not in bad
    async with get_sessionmaker()() as s:  # retention kept the baseline's asset snapshot
        kept = await s.scalar(select(Snapshot.run_id).where(Snapshot.external_id == a))
        assert str(kept) == base["run_id"]
    _serve(routes, [_raw(a, "u1", 6)])
    assert (await _sync())["movements"] == 2
    assert [r.direction for r in await _rows(a)] == ["return", "handover"]


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_job_row_is_not_duplicated_by_sync(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    a = f"mvD{uuid.uuid4().hex[:6]}"
    _serve(routes, [_raw(a, None)])
    await _sync()
    async with get_sessionmaker()() as s:  # the Job step assigned it to u1 before the sync noticed
        await record_movement(
            s,
            direction="handover",
            asset={"id": a, "name": "x"},
            sdp_user_id="u1",
            employee_id="003551",
            person_name="An",
            at=datetime.now(UTC),
            at_source="job",
            source="job",
        )
        await s.commit()
    _serve(routes, [_raw(a, "u1", 7)])
    assert (await _sync())["movements"] == 0
    rows = await _rows(a)
    assert [(r.direction, r.source) for r in rows] == [("handover", "job")]


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_update_before_baseline_is_only_detected(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    a = f"mvE{uuid.uuid4().hex[:6]}"
    _serve(routes, [_raw(a, "u2")])
    await _sync()
    _serve(routes, [_raw(a, "u1", 5)])  # SDP says 5 Nov 2026: before the baseline run saw the asset
    assert (await _sync())["movements"] == 2
    assert {r.at_source for r in await _rows(a)} == {"detected"}


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_baseline_is_a_run_whose_ledger_finished(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    a = f"mvF{uuid.uuid4().hex[:6]}"
    _serve(routes, [_raw(a, "u2")])
    await _sync()
    users_side = routes["users"].side_effect
    routes["users"].mock(return_value=httpx.Response(500, json={}))  # run 2: assets read, users not
    _serve(routes, [_raw(a, "u1", "now")])
    bad = await _sync()
    assert "movements" not in bad  # users unread: no ledger step (status depends on leftover profiles)
    assert await _rows(a) == []
    routes["users"].side_effect = users_side
    routes["users"].return_value = None
    assert (await _sync())["movements"] == 2  # compared against run 1, not the ledger-less run 2
    assert [r.direction for r in await _rows(a)] == ["return", "handover"]


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_mass_change_skips_ledger_and_retries(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    ids = [f"mvG{uuid.uuid4().hex[:5]}{i}" for i in range(22)]
    _serve(routes, [_raw(i, "u2") for i in ids])
    await _sync_scheduled()
    _serve(routes, [_raw(i, "u1", "now") for i in ids])
    res = await _sync_scheduled()
    assert "movements" not in res and res["status"] == "partial"
    assert await _rows(*ids) == []
    async with get_sessionmaker()() as s:
        run = await s.get(SyncRun, uuid.UUID(res["run_id"]))
        assert run.errors["movements"].startswith("Quá nhiều thay đổi")
    # A manual run records past the threshold: the person pressing "Đồng bộ ngay" has seen the warning.
    assert (await _sync())["movements"] == 44
    # Next run: only 2 assets differ from the (kept) baseline -> written.
    _serve(routes, [_raw(i, "u1" if n >= 2 else "u2", "now") for n, i in enumerate(ids)])
    assert (await _sync_scheduled())["movements"] == 4


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_changes_already_in_ledger_do_not_count_to_threshold(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    ids = [f"mvJ{uuid.uuid4().hex[:5]}{i}" for i in range(22)]
    _serve(routes, [_raw(i, "u2") for i in ids])
    await _sync_scheduled()
    async with get_sessionmaker()() as s:  # a Job already wrote these 22 swaps
        for i in ids:
            for direction, uid in (("return", "u2"), ("handover", "u1")):
                await record_movement(
                    s, direction=direction, asset={"id": i}, sdp_user_id=uid, employee_id=None,
                    person_name=None, at=datetime.now(UTC), at_source="job", source="job",
                )  # fmt: skip
        await s.commit()
    _serve(routes, [_raw(i, "u1", "now") for i in ids])
    res = await _sync_scheduled()
    assert res["movements"] == 0  # not skipped by the threshold, and no duplicate of the Job rows
    async with get_sessionmaker()() as s:
        assert "movements" not in (await s.get(SyncRun, uuid.UUID(res["run_id"]))).errors


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_ledger_failure_hides_exception_text(admin, configured, respx_mock, monkeypatch) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from app.modules.lifecycle import sync as sync_mod

    async def boom(*a: Any, **k: Any) -> int:
        raise RuntimeError("secret-detail")

    monkeypatch.setattr(sync_mod, "record_sync_movements", boom)
    routes = mock_systems(respx_mock)
    _serve(routes, [_raw(f"mvH{uuid.uuid4().hex[:6]}", "u2")])
    res = await _sync()
    async with get_sessionmaker()() as s:
        run = await s.get(SyncRun, uuid.UUID(res["run_id"]))
        assert run.errors["movements"] == "Không ghi được sổ bàn giao – xem log."
