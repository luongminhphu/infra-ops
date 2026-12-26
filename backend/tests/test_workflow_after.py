"""Independent steps (``after``), planned waits (``run_at``) and failed jobs that still have work."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import text

from app.core.audit.service import Actor
from app.core.db import get_sessionmaker
from app.core.errors import AppError
from app.core.modules.registry import get_registry
from app.core.workflow import engine
from app.core.workflow.api import job_out
from app.core.workflow.definitions import StepContext, StepDefinition, StepOutcome, WorkflowDefinition
from app.core.workflow.models import Job

ACTOR = Actor(None, "tester@test.local")
KEY = "t.after"
# What each fake step answers next, and how often it ran.
answers: dict[str, StepOutcome] = {}
calls: dict[str, int] = {}


@pytest.fixture(autouse=True)
async def _cleanup():  # type: ignore[no-untyped-def]
    answers.clear()
    calls.clear()
    yield
    async with get_sessionmaker()() as s:
        await s.execute(Job.__table__.delete().where(Job.workflow_key == KEY))
        await s.commit()


async def fake(ctx: StepContext) -> StepOutcome:
    calls[ctx.step.key] = calls.get(ctx.step.key, 0) + 1
    return answers.get(ctx.step.key, StepOutcome("done", "ok"))


def auto(key: str, **kw) -> StepDefinition:  # type: ignore[no-untyped-def]
    return StepDefinition(key=key, title=key, kind="auto", run=fake, **kw)


def manual(key: str, **kw) -> StepDefinition:  # type: ignore[no-untyped-def]
    return StepDefinition(key=key, title=key, kind="manual", **kw)


def wf_of(*steps: StepDefinition, verify: bool = False) -> WorkflowDefinition:
    return WorkflowDefinition(
        key=KEY, title="Test", steps=steps, view_permission="x", execute_permission="x",
        override_permission="x", verify_steps=verify,
    )  # fmt: skip


async def make(monkeypatch, *steps: StepDefinition, verify: bool = False):  # type: ignore[no-untyped-def]
    wf = wf_of(*steps, verify=verify)
    registry = get_registry()
    real = registry.workflow
    monkeypatch.setattr(registry, "workflow", lambda k: ("test", wf) if k == KEY else real(k))
    s = get_sessionmaker()()
    job, _ = await engine.create_job(
        s, ACTOR, KEY, params={}, subject_key="003551", subject_label="An", external_ref=None
    )
    await engine.start_job(s, ACTOR, job, None)
    await s.commit()
    return s, job


async def run(s, job: Job) -> None:  # type: ignore[no-untyped-def]
    while await engine.advance(s, job, ACTOR):
        await s.commit()
    await s.commit()


def statuses(job: Job) -> list[str]:
    return [x.status for x in sorted(job.steps, key=lambda x: x.seq)]


def past():  # type: ignore[no-untyped-def]
    return engine.now() - timedelta(seconds=1)


@pytest.mark.parametrize(
    ("first", "answer", "verify", "job_status", "first_status"),
    [
        (auto("a"), StepOutcome("failed", "hỏng"), False, "failed", "failed"),
        (auto("a"), StepOutcome("waiting", "chờ"), False, "waiting", "waiting"),
        (auto("a"), StepOutcome("done"), True, "waiting", "verify"),
        (auto("a", confirm=True), StepOutcome("done"), False, "waiting", "waiting"),
    ],
)
async def test_independent_step_runs_past_a_stopped_one(  # type: ignore[no-untyped-def]
    admin, monkeypatch, first, answer, verify, job_status, first_status
) -> None:
    answers["a"] = answer
    s, job = await make(monkeypatch, first, auto("b", after=()), auto("c"), verify=verify)
    async with s:
        await run(s, job)
        assert calls["b"] == 1 and "c" not in calls
        assert statuses(job) == [first_status, "verify" if verify else "done", "pending"]
        assert (job.status, job.current_step) == (job_status, "a")
        assert [x["ready"] for x in job_out(job, lean=True)["steps"]] == [True, verify, False]


async def test_default_workflow_evaluates_nothing_after_a_stop(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    answers["a"] = StepOutcome("waiting", "chờ")
    s, job = await make(monkeypatch, auto("a"), auto("b"), manual("c"))
    async with s:
        await run(s, job)
        assert "b" not in calls and statuses(job) == ["waiting", "pending", "pending"]


async def test_failed_job_takes_confirm_and_manual_work_then_completes(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    answers["a"] = StepOutcome("failed", "hỏng")
    s, job = await make(
        monkeypatch, auto("a"), auto("b", after=(), confirm=True), manual("m", after=()), manual("z")
    )
    async with s:
        await run(s, job)
        assert (job.status, job.current_step) == ("failed", "a")
        with pytest.raises(AppError) as err:  # depends on the failed step
            await engine.complete_manual(s, ACTOR, job, "z", {})
        assert err.value.code == "job_not_active"
        await engine.complete_manual(s, ACTOR, job, "m", {})
        await s.commit()
        await run(s, job)
        assert job.status == "failed"
        await engine.confirm_step(s, ACTOR, job, "b", "003551")
        await s.commit()
        await run(s, job)
        assert statuses(job) == ["failed", "done", "done", "pending"] and job.status == "failed"
        answers.pop("a")
        await engine.retry_step(s, ACTOR, job, "a")
        await run(s, job)
        assert job.status == "waiting" and job.current_step == "z"  # not completed yet
        await engine.complete_manual(s, ACTOR, job, "z", {})
        await run(s, job)
        assert job.status == "completed" and job.current_step is None


async def test_planned_wait_never_times_out(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    later = engine.now() + timedelta(hours=5)
    answers["a"] = StepOutcome("waiting", "đến giờ", run_at=later)
    s, job = await make(monkeypatch, auto("a", wait_timeout_seconds=60))
    async with s:
        await run(s, job)
        step = job.steps[0]
        assert (step.status, step.next_run_at) == ("waiting", later)
        assert job.status == "waiting"
        # The first unplanned wait after the planned moment starts a fresh timeout.
        step.next_run_at = past()
        answers["a"] = StepOutcome("waiting", "mất kết nối", retry_in_seconds=120)
        await run(s, job)
        assert step.status == "waiting"


async def test_late_confirmation_does_not_time_out(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    answers["a"] = StepOutcome("waiting", "chờ")
    s, job = await make(monkeypatch, auto("a", confirm=True, wait_timeout_seconds=60))
    async with s:
        await run(s, job)
        job.steps[0].waiting_since = engine.now() - timedelta(hours=4)
        await engine.confirm_step(s, ACTOR, job, "a", "003551")
        await run(s, job)
        assert job.steps[0].status == "waiting"


async def test_scheduled_manual_step_is_prepared_again_when_due(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    later = engine.now() + timedelta(hours=1)
    answers["m"] = StepOutcome("waiting", "chưa tới giờ", run_at=later)
    answers["a"] = StepOutcome("failed", "hỏng")
    s, job = await make(monkeypatch, manual("m", prepare=fake), auto("a", after=()))
    async with s:
        await run(s, job)
        step = job.steps[0]
        assert step.next_run_at == later and job.current_step == "a"  # nobody is needed for m yet
        assert not engine._has_due_work(job.steps, engine._defs_of(job))
        step.next_run_at = past()
        answers["m"] = StepOutcome("waiting", "tới giờ")
        assert engine._has_due_work(job.steps, engine._defs_of(job))
        await run(s, job)
        assert calls["m"] == 2 and step.next_run_at is None and job.current_step == "m"


async def test_prepare_may_fail_the_step(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    answers["m"] = StepOutcome("failed", "không được")
    s, job = await make(monkeypatch, manual("m", prepare=fake))
    async with s:
        await run(s, job)
        assert job.steps[0].status == "failed" and job.status == "failed"


async def test_pump_leaves_idle_failed_job_alone_and_runs_due_steps(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    answers["a"] = StepOutcome("failed", "hỏng")
    answers["b"] = StepOutcome("waiting", "chờ", retry_in_seconds=3600)
    s, job = await make(monkeypatch, auto("a"), auto("b", after=()))
    async with s:
        await run(s, job)
        version = job.version
        for _ in range(2):
            await engine.pump(s)
        await s.refresh(job)
        assert job.version == version and calls == {"a": 1, "b": 1}
        job.steps[1].next_run_at = past()
        await s.commit()
        answers.pop("b")
        await engine.pump(s)
        await s.refresh(job, ["status", "version", "steps"])
        assert calls == {"a": 1, "b": 2} and job.status == "failed" and job.version == version + 1


def test_after_must_name_earlier_steps() -> None:
    for bad in (("b",), ("nope",), ("a",)):
        with pytest.raises(ValueError):
            wf_of(auto("a", after=bad), auto("b"))


async def test_a_write_is_on_record_before_the_next_step_runs(admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The pump commits after each external write: a database error later on cannot lose its before_state."""

    async def broken(ctx: StepContext) -> StepOutcome:
        await ctx.session.execute(text("select 1/0"))
        return StepOutcome("done")

    answers["a"] = StepOutcome("done", "ok", before_state={"uac": 512})
    s, job = await make(
        monkeypatch, auto("a", writes=("ad",)), StepDefinition(key="b", title="b", kind="auto", run=broken)
    )
    async with s:
        await engine.pump(s)
        await engine.pump(s)
        await s.refresh(job, ["steps"])
        first = min(job.steps, key=lambda x: x.seq)
        assert (first.status, first.before_state, calls["a"]) == ("done", {"uac": 512}, 1)
