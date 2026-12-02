"""Phase 85: handover ledger (record_movement + the Job asset steps)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.core.workflow.models import Job
from app.modules.lifecycle import workflows
from app.modules.lifecycle.models import AssetMovement
from app.modules.lifecycle.movements import record_movement
from app.modules.lifecycle.settings import LifecycleSettings

NOW = datetime(2026, 12, 2, tzinfo=UTC)


def _asset(i: str) -> dict[str, Any]:
    return {"id": i, "name": f"PC-{i}", "tag": f"T{i}", "product_type": "Laptop"}


async def _rec(s, i: str, direction: str, user: str | None, source: str = "sync", **kw: Any):  # type: ignore[no-untyped-def]
    return await record_movement(
        s,
        direction=direction,
        asset=_asset(i),
        sdp_user_id=user,
        employee_id="003551",
        person_name="Bình",
        at=NOW,
        at_source="job" if source == "job" else "detected",
        source=source,
        **kw,
    )


async def _job(s, **kw: Any) -> Job:  # type: ignore[no-untyped-def]
    job = Job(
        workflow_key="lifecycle.onboard",
        module_id="lifecycle",
        status="running",
        subject_key="003551",
        subject_label="ZZMOVE",
        external_ref="9001",
        idempotency_key=f"test:mv:{uuid.uuid4()}",
        params={},
        created_by="test",
        steps=[],
        evidence=[],
        assignments=[],
        **kw,
    )
    s.add(job)
    await s.flush()
    return job


async def _rows(s, prefix: str) -> list[AssetMovement]:  # type: ignore[no-untyped-def]
    return list(
        (
            await s.scalars(
                select(AssetMovement)
                .where(AssetMovement.asset_id.like(prefix + "%"))
                .order_by(AssetMovement.id)
            )
        ).all()
    )


async def test_record_movement_rules() -> None:
    async with get_sessionmaker()() as s:
        job = await _job(s)
        assert await _rec(s, "mv1", "handover", "u1") is not None
        assert await _rec(s, "mv1", "handover", "u1") is None  # same direction + user: nothing
        up = await _rec(
            s, "mv1", "handover", "u1", "job", job_id=job.id, request_ref="9001", type_key="onboarding"
        )
        assert up is not None and (up.source, up.job_id, up.type_key, up.type_auto) == (
            "job",
            job.id,
            "onboarding",
            True,
        )
        assert len(await _rows(s, "mv1")) == 1
        # handover -> return -> handover again = 3 rows
        await _rec(s, "mv2", "handover", "u1")
        assert await _rec(s, "mv2", "return", "u1") is not None
        assert await _rec(s, "mv2", "handover", "u1") is not None
        assert len(await _rows(s, "mv2")) == 3
        # a different user is a new movement; a reconciled row keeps its type on upgrade
        first = await _rec(s, "mv3", "handover", "u1")
        assert first is not None
        first.type_key, first.reconciled_at = None, NOW
        assert await _rec(s, "mv3", "handover", "u1", "job", job_id=job.id, type_key="onboarding") is None
        assert first.type_key is None and first.source == "sync"  # reconciled rows are never edited
        assert await _rec(s, "mv3", "handover", "u2") is not None
        await s.rollback()


async def test_record_movement_upgrade_fills_gaps_and_reissue_by_other_job() -> None:
    async with get_sessionmaker()() as s:
        j1, j2 = await _job(s), await _job(s)
        row = await record_movement(
            s,
            direction="handover",
            asset={"id": "mv4"},
            sdp_user_id="u1",
            employee_id=None,
            person_name=None,
            at=NOW,
            at_source="detected",
            source="sync",
        )
        assert row is not None and row.employee_id is None and row.asset_tag is None
        up = await _rec(s, "mv4", "handover", "u1", "job", job_id=j1.id)
        assert up is row and (up.employee_id, up.person_name, up.asset_tag, up.product_type) == (
            "003551",
            "Bình",
            "Tmv4",
            "Laptop",
        )
        assert await _rec(s, "mv4", "handover", "u1", "job", job_id=j1.id) is None  # same Job: same event
        assert await _rec(s, "mv4", "handover", "u1", "sync") is None
        assert await _rec(s, "mv4", "handover", "u1", "job", job_id=j2.id) is not None  # another Job reissued
        assert len(await _rows(s, "mv4")) == 2
        await s.rollback()


async def test_record_movement_truncates_long_strings() -> None:
    async with get_sessionmaker()() as s:
        row = await record_movement(
            s,
            direction="return",
            asset={"id": "mv5", "name": "n" * 400, "tag": "t" * 300, "product_type": "p" * 300},
            sdp_user_id="u" * 100,
            employee_id="9" * 50,
            person_name="x" * 400,
            at=NOW,
            at_source="detected",
            source="sync",
            request_ref="r" * 100,
        )
        assert row is not None
        assert (len(row.asset_name or ""), len(row.asset_tag or ""), len(row.sdp_user_id or "")) == (
            256,
            128,
            64,
        )
        assert (len(row.employee_id or ""), len(row.person_name or ""), len(row.request_ref or "")) == (
            32,
            256,
            64,
        )
        await s.rollback()


async def test_ledger_failure_does_not_fail_the_step(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def boom(*a: object, **k: object) -> None:
        raise ValueError("secret-ish detail")

    monkeypatch.setattr(workflows, "record_movement", boom)
    _patch(monkeypatch, _Sdp({"bm1": _raw("bm1", "In Store")}))
    async with get_sessionmaker()() as s:
        job = await _job(s, dry_run=False)
        job.params = {"kind": "onboard", "sdp_user_id": "u1", "assets": [_asset("bm1")]}
        ctx = SimpleNamespace(
            session=s,
            job=job,
            params=job.params,
            outputs={},
            step=SimpleNamespace(output=None, before_state=None),
        )
        assert (await workflows.assign_assets(ctx)).status == "done"  # type: ignore[arg-type]
        await s.rollback()


class _Sdp:
    def __init__(self, assets: dict[str, dict[str, Any]]) -> None:
        self.assets = assets

    async def __aenter__(self) -> _Sdp:
        return self

    async def __aexit__(self, *a: object) -> None:
        return None

    async def get_asset(self, i: str) -> dict[str, Any]:
        return self.assets[i]

    async def update_asset(self, i: str, state: str, uid: str | None) -> dict[str, Any]:
        self.assets[i] = {**self.assets[i], "state": {"name": state}, "user": {"id": uid} if uid else None}
        return {}


def _raw(i: str, state: str, uid: str | None = None, **kw: Any) -> dict[str, Any]:
    return {
        "id": i,
        "name": f"PC-{i}",
        "asset_tag": f"T{i}",
        "state": {"name": state},
        "user": {"id": uid, "name": "Bình"} if uid else None,
        **kw,
    }


def _patch(monkeypatch, sdp: _Sdp) -> None:  # type: ignore[no-untyped-def]
    async def load(_: object) -> LifecycleSettings:
        return LifecycleSettings(asset_fa_code_field="udf_char1")

    async def get(*_: object) -> _Sdp:
        return sdp

    monkeypatch.setattr(workflows, "load_module_settings", load)
    monkeypatch.setattr(workflows, "_sdp", get)


async def test_assign_assets_ledger(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sdp = _Sdp(
        {
            "as1": _raw("as1", "In Store", udf_fields={"udf_char1": "FA-9"}),
            "as2": _raw("as2", "In Use", "u1"),  # already assigned to the user
            "as3": _raw("as3", "In Use", "other"),  # fails the step
        }
    )
    _patch(monkeypatch, sdp)
    async with get_sessionmaker()() as s:
        job = await _job(s, dry_run=False)
        job.params = {
            "kind": "onboard",
            "request_display_id": "REQ-9",
            "sdp_user_id": "u1",
            "employee": {"full_name": "Bình"},
            "assets": [_asset("as1"), _asset("as2"), _asset("as3")],
        }
        step = SimpleNamespace(output=None, before_state=None)
        ctx = SimpleNamespace(session=s, job=job, params=job.params, outputs={}, step=step)
        out = await workflows.assign_assets(ctx)  # type: ignore[arg-type]
        assert out.status == "failed"  # as3 is held by someone else; as1/as2 are still ledgered
        rows = await _rows(s, "as")
        assert [
            (r.asset_id, r.direction, r.type_key, r.employee_id, r.sdp_user_id, r.request_ref) for r in rows
        ] == [
            ("as1", "handover", "onboarding", "003551", "u1", "REQ-9"),
            ("as2", "handover", "onboarding", "003551", "u1", "REQ-9"),
        ]
        assert rows[0].fa_code == "FA-9" and rows[0].job_id == job.id and rows[0].source == "job"
        # retry (output kept, then output lost): still two rows
        step.output, step.before_state = out.output, out.before_state
        await workflows.assign_assets(ctx)  # type: ignore[arg-type]
        step.output = None
        await workflows.assign_assets(ctx)  # type: ignore[arg-type]
        assert len(await _rows(s, "as")) == 2
        await s.rollback()


async def test_dry_run_writes_no_ledger(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _patch(monkeypatch, _Sdp({"ad1": _raw("ad1", "In Store")}))
    async with get_sessionmaker()() as s:
        job = await _job(s, dry_run=True)
        job.params = {"kind": "onboard", "sdp_user_id": "u1", "assets": [_asset("ad1")]}
        ctx = SimpleNamespace(
            session=s,
            job=job,
            params=job.params,
            outputs={},
            step=SimpleNamespace(output=None, before_state=None),
        )
        assert (await workflows.assign_assets(ctx)).status == "done"  # type: ignore[arg-type]
        assert await _rows(s, "ad") == []
        await s.rollback()


async def test_return_assets_ledger(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sdp = _Sdp({"rt1": _raw("rt1", "In Use", "u1"), "rt2": _raw("rt2", "In Use", "u1")})
    _patch(monkeypatch, sdp)
    async with get_sessionmaker()() as s:
        job = await _job(s, dry_run=False)
        job.params = {"kind": "offboard", "employee": {"full_name": "Bình"}}
        rows = [{**_asset("rt1"), "condition": "good"}, {**_asset("rt2"), "condition": "not_returned"}]
        ctx = SimpleNamespace(
            session=s,
            job=job,
            params=job.params,
            outputs={"collect_assets": {"returned": rows}},
            step=SimpleNamespace(output=None, before_state=None),
        )
        assert (await workflows.return_assets(ctx)).status == "done"  # type: ignore[arg-type]
        assert (await workflows.return_assets(ctx)).status == "done"  # type: ignore[arg-type]  # retry
        got = await _rows(s, "rt")
        assert [(r.asset_id, r.direction, r.sdp_user_id, r.type_key) for r in got] == [
            ("rt1", "return", "u1", None)
        ]
        await s.rollback()


async def test_preassigned_asset_uses_sdp_updated_time(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sdp = _Sdp(
        {
            "q1": _raw("q1", "In Use", "u1", last_updated_time={"value": "1700000000000"}),
            "q2": _raw("q2", "In Store"),
        }
    )
    _patch(monkeypatch, sdp)
    async with get_sessionmaker()() as s:
        job = await _job(s, dry_run=False)
        job.params = {"kind": "onboard", "sdp_user_id": "u1", "assets": [_asset("q1"), _asset("q2")]}
        ctx = SimpleNamespace(
            session=s,
            job=job,
            params=job.params,
            outputs={},
            step=SimpleNamespace(output=None, before_state=None),
        )
        assert (await workflows.assign_assets(ctx)).status == "done"  # type: ignore[arg-type]
        q1, q2 = await _rows(s, "q")
        assert (q1.at_source, q1.at.year, q1.at.month) == ("sdp_updated", 2023, 11)
        assert q2.at_source == "job"
        await s.rollback()
