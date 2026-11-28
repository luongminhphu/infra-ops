"""Dry-run jobs in the engine: recorder around every step call, effects persisted, child jobs, waiting limit."""

from __future__ import annotations

import ast
import inspect
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.audit.service import Actor
from app.core.connectors import dryrun
from app.core.db import get_sessionmaker
from app.core.errors import Conflict
from app.core.workflow import engine
from app.core.workflow.definitions import StepContext, StepDefinition, StepOutcome, WorkflowDefinition
from app.core.workflow.models import DryRunEffect, Job

ACTOR = Actor(None, "tester@test.local")
seen: dict[str, object] = {}


@pytest.fixture(autouse=True)
async def _cleanup():  # type: ignore[no-untyped-def]
    yield
    async with get_sessionmaker()() as s:  # leftover active jobs would be picked up by other tests' pump()
        await s.execute(Job.__table__.delete().where(Job.workflow_key == "t.wf"))
        await s.commit()


async def s_write(ctx: StepContext) -> StepOutcome:
    rec = dryrun.active()
    seen["rec_job"] = rec.job_id if rec else None
    if rec:
        rec.write("sdp", "PUT /requests/1", "/requests/1", {"a": 1}, {"ok": True})
    return StepOutcome("done", "ghi 1")


async def s_read_back(ctx: StepContext) -> StepOutcome:
    rec = dryrun.active()
    seen["prior"] = [e.op for e in rec.effects] if rec else None
    return StepOutcome("done", "đọc lại")


async def s_boom(ctx: StepContext) -> StepOutcome:
    dryrun.require_recorder().write("sdp", "POST /x", "/x", {}, {})
    raise ValueError("boom")


async def s_child(ctx: StepContext) -> StepOutcome:
    job, new = await engine.create_job(
        ctx.session, ctx.actor, "t.wf", params={}, subject_key="c", subject_label="child", external_ref=None,
        idempotency_key="child-key",
    )  # fmt: skip
    seen.setdefault("children", []).append((job.id, job.dry_run, job.idempotency_key, new))  # type: ignore[union-attr]
    return StepOutcome("done", "")


async def s_wait(ctx: StepContext) -> StepOutcome:
    return StepOutcome("waiting", "chưa xong", retry_in_seconds=3600)


def wf_of(*steps: StepDefinition, verify: bool = False) -> WorkflowDefinition:
    return WorkflowDefinition(
        key="t.wf", title="Test", steps=steps, view_permission="x", execute_permission="x",
        override_permission="x", verify_steps=verify, dry_run_supported=True,
    )  # fmt: skip


def step(key: str, fn, **kw) -> StepDefinition:  # type: ignore[no-untyped-def]
    return StepDefinition(key=key, title=key, kind="auto", run=fn, writes=("sdp",), **kw)


async def make(monkeypatch, wf: WorkflowDefinition, dry: bool, start: bool = True):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(engine, "workflow_or_404", lambda k: ("test", wf))
    seen.clear()
    s = get_sessionmaker()()
    job, _ = await engine.create_job(
        s, ACTOR, "t.wf", params={}, subject_key="003551", subject_label="An", external_ref=None, dry_run=dry
    )
    if start:
        await engine.start_job(s, ACTOR, job, None)
    await s.commit()
    return s, job


async def effects(s, job):  # type: ignore[no-untyped-def]
    return list(
        await s.scalars(select(DryRunEffect).where(DryRunEffect.job_id == job.id).order_by(DryRunEffect.seq))
    )


async def test_effects_saved_and_read_back(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    s, job = await make(monkeypatch, wf_of(step("a", s_write), step("b", s_read_back)), True)
    async with s:
        await engine.advance(s, job, ACTOR)
        await s.commit()
        rows = await effects(s, job)
        assert [(r.seq, r.step_key, r.system) for r in rows] == [(1, "a", "sdp")]
        assert seen["rec_job"] == job.id and seen["prior"] == ["PUT /requests/1"]
        assert job.status == "completed"
        evs = await s.execute(select(engine.JobEvent.message).where(engine.JobEvent.job_id == job.id))
        assert all(m.startswith("[CHẠY THỬ] ") for (m,) in evs)
        assert dryrun.active() is None


async def test_effect_saved_when_step_raises(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    s, job = await make(monkeypatch, wf_of(step("a", s_boom)), True)
    async with s:
        await engine.advance(s, job, ACTOR)
        await s.commit()
        assert [r.op for r in await effects(s, job)] == ["POST /x"]
        assert job.status == "failed" and dryrun.active() is None


async def test_normal_job_has_no_recorder(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    s, job = await make(monkeypatch, wf_of(step("a", s_write)), False)
    async with s:
        await engine.advance(s, job, ACTOR)
        await s.commit()
        assert seen["rec_job"] is None and await effects(s, job) == []


async def test_child_job_inherits_dry_run_and_is_idempotent(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    s, job = await make(monkeypatch, wf_of(step("a", s_child), step("b", s_child)), True)
    async with s:
        await engine.advance(s, job, ACTOR)
        await s.commit()
        (id1, dry1, key1, new1), (id2, _, _, new2) = seen["children"]  # type: ignore[misc]
        assert dry1 is True and key1 == f"dryrun:{job.id}:child-key" and new1 and not new2 and id1 == id2


async def test_waiting_three_times_fails_and_ignores_next_run(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    s, job = await make(monkeypatch, wf_of(step("a", s_wait)), True)
    async with s:
        for _ in range(2):
            await engine.advance(s, job, ACTOR)
            assert job.status == "waiting"
            assert job.steps[0].next_run_at <= engine.now() + timedelta(seconds=1)
        await engine.advance(s, job, ACTOR)  # attempt 3, despite next_run_at
        assert job.status == "failed"
        assert job.steps[0].message.startswith("Khi chạy thật sẽ phải chờ: chưa xong (chạy thử dừng tại đây)")


async def test_dry_run_verify_steps_complete_without_verify(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    wf = wf_of(
        step("a", s_write, checklist=("x",), evidence_required=True), step("b", s_read_back), verify=True
    )
    s, job = await make(monkeypatch, wf, True)
    async with s:
        assert job.checklist_version is not None
        await engine.advance(s, job, ACTOR)
        assert job.status == "completed"
        assert job.steps[0].verified_by == "chạy thử" and job.steps[0].checklist[0]["checked"] is True


async def test_start_ignores_schedule_and_reopen_refused(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    s, job = await make(monkeypatch, wf_of(step("a", s_write)), True, start=False)
    async with s:
        await engine.start_job(s, ACTOR, job, engine.today_vn() + timedelta(days=30))
        assert job.status == "running" and job.scheduled_for is None
        await engine.cancel_job(s, ACTOR, job, "x")
        with pytest.raises(Conflict) as e:
            await engine.reopen_job(s, ACTOR, job, "again")
        assert e.value.code == "dry_run_reopen"


async def test_preview_does_not_persist(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def pv(ctx: StepContext) -> list[str]:
        dryrun.require_recorder().write("sdp", "PUT /p", "/p", {}, {})
        return ["x"]

    s, job = await make(monkeypatch, wf_of(step("a", s_write, preview=pv)), True)
    async with s:
        assert (await engine.preview(s, ACTOR, job))[0]["lines"] == ["x"]
        await s.commit()
        assert await effects(s, job) == []


def test_step_code_is_only_called_through_call_step() -> None:
    tree = ast.parse(inspect.getsource(engine))
    attrs = {"run", "prepare", "preview"}
    direct = [
        n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") in attrs
    ]
    assert direct == []  # no `definition.run(ctx)` style call anywhere
    wrapped = [
        a.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_call_step"
        for a in n.args[3:4]  # fn
        if isinstance(a, ast.Attribute)
    ]
    assert sorted(wrapped) == ["prepare", "preview", "run", "run"]


async def test_manual_step_prepare_and_run_record_effects_and_verify_steps_completes(  # type: ignore[no-untyped-def]
    admin, monkeypatch
) -> None:
    async def prep(ctx: StepContext) -> StepOutcome:
        dryrun.require_recorder().write("sdp", "GET-ish prepare", "/p", {}, {})
        return StepOutcome("waiting", "chờ người làm")

    async def run(ctx: StepContext) -> StepOutcome:
        dryrun.require_recorder().write("sdp", "PUT /m", "/m", {}, {})
        return StepOutcome("done", "xong tay")

    manual = StepDefinition(
        key="m", title="m", kind="manual", run=run, prepare=prep, writes=("sdp",), checklist=("x",)
    )
    s, job = await make(monkeypatch, wf_of(manual, step("b", s_read_back), verify=True), True)
    async with s:
        await engine.advance(s, job, ACTOR)  # prepare runs, the step waits for the person
        assert job.steps[0].status == "waiting"
        await engine.complete_manual(s, ACTOR, job, "m", {})
        await engine.advance(s, job, ACTOR)
        await s.commit()
        assert job.status == "completed" and job.steps[0].verified_by == "chạy thử"
        assert [(r.step_key, r.op) for r in await effects(s, job)] == [
            ("m", "GET-ish prepare"),
            ("m", "PUT /m"),
        ]
