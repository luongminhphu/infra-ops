"""Dry-run jobs are invisible everywhere except where the engine / job detail API opts in (D6, G2)."""

from __future__ import annotations

import ast
import re
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.audit.service import Actor
from app.core.auth.models import User
from app.core.db import get_sessionmaker
from app.core.errors import Conflict, NotFound
from app.core.workflow import engine
from app.core.workflow.definitions import StepContext, StepDefinition, StepOutcome, WorkflowDefinition
from app.core.workflow.models import Job, JobStep
from app.modules.lifecycle.models import LifecycleRequest
from tests.test_workload import _user

ACTOR = Actor(None, "tester@test.local")
TAG = uuid.uuid4().hex[:6]


def _job(label: str, *, dry: bool, wf: str = "lifecycle.onboard", status: str = "draft", **kw) -> Job:  # type: ignore[no-untyped-def]
    return Job(
        workflow_key=wf,
        module_id=wf.split(".")[0],
        status=status,
        subject_key=kw.pop("subject_key", "009901"),
        subject_label=label,
        idempotency_key=f"test:vis:{uuid.uuid4()}",
        params=kw.pop("params", {}),
        created_by="test",
        dry_run=dry,
        steps=[JobStep(seq=1, key="check_request", title="Kiểm tra", kind="auto", status="pending")],
        evidence=[],
        assignments=[],
        **kw,
    )


@pytest.fixture
async def pair(admin):  # type: ignore[no-untyped-def]
    """A real and a dry-run job (same workflow / subject / assignee) with distinctive labels."""
    async with get_sessionmaker()() as s:
        me = await s.scalar(select(User).where(User.upn == "admin@test.local"))
        assert me is not None
        real = _job(f"ZZREAL{TAG}", dry=False, assignee_user_id=me.id, assignee_name="Admin")
        dry = _job(f"ZZDRY{TAG}", dry=True, assignee_user_id=me.id, assignee_name="Admin")
        s.add_all([real, dry])
        await s.commit()
        ids = (real.id, dry.id)
    yield ids
    async with get_sessionmaker()() as s:
        await s.execute(Job.__table__.delete().where(Job.id.in_(ids)))
        await s.commit()


async def test_orm_hides_dry_run_with_real_async_postgres(pair) -> None:  # type: ignore[no-untyped-def]
    real_id, dry_id = pair
    async with get_sessionmaker()() as s:
        assert await s.get(Job, dry_id) is None  # fail closed for ordinary callers
        assert (await s.get(Job, real_id)) is not None
        ids = set(await s.scalars(select(Job.id).where(Job.id.in_(pair))))
        assert ids == {real_id}
        opted = set(
            await s.scalars(select(Job.id).where(Job.id.in_(pair)).execution_options(include_dry_run=True))
        )
        assert opted == set(pair)
        with pytest.raises(NotFound):
            await engine.get_job(s, dry_id)
        assert (await engine.get_job(s, dry_id, include_dry_run=True)).dry_run is True
        assert (await engine.get_job(s, dry_id, include_dry_run=True, for_update=True)).id == dry_id


async def test_sweep_endpoints_never_show_the_dry_job(admin, pair) -> None:  # type: ignore[no-untyped-def]
    real_id, dry_id = pair
    sweeps = {  # path -> params; the real job must show where the page lists it
        "/api/core/jobs": ({"q": "ZZ"}, True),
        "/api/core/jobs?workflows=lifecycle.onboard": ({"subject_key": "009901"}, True),
        "/api/core/me/next": ({}, True),
        "/api/core/me/summary": ({}, False),
        "/api/core/search": ({"q": TAG}, True),
        "/api/core/dashboard": ({}, False),
        "/api/core/me/notifications": ({}, False),
    }
    for path, (params, expect_real) in sweeps.items():
        resp = await admin.get(path, params=params)
        assert resp.status_code == 200, (path, resp.text)
        assert str(dry_id) not in resp.text and f"ZZDRY{TAG}" not in resp.text, path
        if expect_real:
            assert str(real_id) in resp.text or f"ZZREAL{TAG}" in resp.text, path
    assert (await admin.get(f"/api/lifecycle/jobs/{dry_id}/prepare")).status_code == 404


async def test_widget_counts_and_digest_builder_skip_dry_jobs(admin, pair) -> None:  # type: ignore[no-untyped-def]
    from app.core.dashboard.service import collect_next_actions
    from app.modules.lifecycle.manifest import _jobs

    async with get_sessionmaker()() as s:
        before = {(c["workflow"], c["status"]): c["count"] for c in (await _jobs(s))["counts"]}
        s.add(_job(f"ZZEXTRA{TAG}", dry=True, status="failed"))  # only a dry job in this bucket
        await s.commit()
        after = {(c["workflow"], c["status"]): c["count"] for c in (await _jobs(s))["counts"]}
        assert before == after
        me = await s.scalar(select(User).where(User.upn == "admin@test.local"))
        from app.core.auth.deps import CurrentUser  # noqa: F401
        from app.core.notifications.service import _recipient

        who = await _recipient(s, me)  # type: ignore[arg-type]
        items, _ = await collect_next_actions(s, who)  # what the e-mail / Teams digest is built from
        assert not any(str(pair[1]) in i["key"] for i in items) and any(
            str(pair[0]) in i["key"] for i in items
        )
        await s.execute(Job.__table__.delete().where(Job.subject_label == f"ZZEXTRA{TAG}"))
        await s.commit()


async def test_offboard_review_and_allocation_ignore_dry_jobs(admin) -> None:  # type: ignore[no-untyped-def]
    from app.modules.lifecycle.inventory_api import build_plan
    from app.modules.lifecycle.offboard_review import last_month, review_rows

    m = last_month().replace(day=9)
    emp = f"88{TAG[:4].translate(str.maketrans('abcdef', '123456'))}"
    rid_off, rid_on = f"vis-off-{TAG}", f"vis-on-{TAG}"
    async with get_sessionmaker()() as s:
        s.add_all([
            LifecycleRequest(id=rid_off, display_id=rid_off, subject="x", status="Open", employee_id=emp,
                             full_name="Vis Off", kind="offboard", effective_date=m, fields={}),
            LifecycleRequest(id=rid_on, display_id=rid_on, subject="x", status="Open", employee_id=emp + "1",
                             full_name="Vis On", kind="onboard", effective_date=m + timedelta(days=400), fields={}),
        ])  # fmt: skip
        real_off = _job("real off", dry=False, wf="lifecycle.offboard", subject_key=emp, external_ref=rid_off)
        dry_off = _job("dry off", dry=True, wf="lifecycle.offboard", subject_key=emp, external_ref=rid_off,
                       status="completed")  # fmt: skip
        real_on = _job("real on", dry=False, subject_key=emp + "1", external_ref=rid_on)
        dry_on = _job("dry on", dry=True, subject_key=emp + "1", external_ref=rid_on, status="completed")
        s.add_all([real_off, real_on])
        await s.flush()
        s.add_all([dry_off, dry_on])  # created later: they would win "latest job" / "completed" if visible
        await s.commit()
        rows = [r for r in await review_rows(s, m) if r.employee_id == emp]
        assert [(r.job_status, r.job_id) for r in rows] == [("draft", str(real_off.id))]
        plan = await build_plan(s)
        assert rid_on in {r["id"] for r in plan["requests"]}  # a completed dry job must not drop it
        await s.execute(Job.__table__.delete().where(Job.external_ref.in_([rid_off, rid_on])))
        await s.execute(LifecycleRequest.__table__.delete().where(LifecycleRequest.id.in_([rid_off, rid_on])))
        await s.commit()


async def test_workload_serial_check_skips_dry_receive_jobs(admin) -> None:  # type: ignore[no-untyped-def]
    from app.modules.workload.purchases_api import _serial_used

    async with get_sessionmaker()() as s:
        mk = lambda ser, dry: _job(  # noqa: E731
            f"recv {ser}",
            dry=dry,
            wf="workload.receive",
            status="running",
            external_ref="other",
            params={"units": [{"serial": ser}]},
        )
        s.add_all([mk(f"DRYSN{TAG}", True), mk(f"REALSN{TAG}", False)])
        await s.commit()
        assert await _serial_used(s, uuid.uuid4(), [f"DRYSN{TAG}"]) is None
        assert await _serial_used(s, uuid.uuid4(), [f"REALSN{TAG}"]) == f"REALSN{TAG}"
        await s.execute(Job.__table__.delete().where(Job.workflow_key == "workload.receive"))
        await s.commit()


# ------------------------------------------------------------ engine keeps working on dry-run jobs
@pytest.fixture(autouse=False)
async def _clean_wf():  # type: ignore[no-untyped-def]
    yield
    async with get_sessionmaker()() as s:
        await s.execute(Job.__table__.delete().where(Job.workflow_key == "t.vis"))
        await s.commit()


async def _ok(ctx: StepContext) -> StepOutcome:
    return StepOutcome("done", "ok")


def _wf() -> WorkflowDefinition:
    return WorkflowDefinition(
        key="t.vis", title="Test", view_permission="x", execute_permission="x", override_permission="x",
        dry_run_supported=True, steps=(StepDefinition(key="a", title="a", kind="auto", run=_ok),),
    )  # fmt: skip


async def test_pump_advances_dry_run_job(admin, monkeypatch, _clean_wf) -> None:  # type: ignore[no-untyped-def]
    wf = _wf()
    monkeypatch.setattr(engine, "workflow_or_404", lambda k: ("test", wf))
    async with get_sessionmaker()() as s:
        job, _ = await engine.create_job(
            s, ACTOR, "t.vis", params={}, subject_key="v1", subject_label="v", external_ref=None, dry_run=True
        )
        await engine.start_job(s, ACTOR, job, None)
        await s.commit()
        jid = job.id
    async with get_sessionmaker()() as s:
        res = await engine.pump(s)
        assert res["advanced"] >= 1
    async with get_sessionmaker()() as s:
        done = await engine.get_job(s, jid, include_dry_run=True)
        assert done.status == "completed"


async def test_create_job_idempotent_in_recorder_and_dry_never_shares_a_real_key(  # type: ignore[no-untyped-def]
    admin, monkeypatch, _clean_wf
) -> None:
    from app.core.connectors import dryrun

    wf = _wf()
    monkeypatch.setattr(engine, "workflow_or_404", lambda k: ("test", wf))
    kw = dict(params={}, subject_key="v2", subject_label="v", external_ref=None, idempotency_key="same")
    async with get_sessionmaker()() as s:
        with dryrun.use(dryrun.DryRunRecorder(uuid.uuid4(), [])):
            a, new_a = await engine.create_job(s, ACTOR, "t.vis", **kw)  # type: ignore[arg-type]
            await s.commit()
        assert a.dry_run and new_a
    async with get_sessionmaker()() as s:
        rec = dryrun.DryRunRecorder(uuid.UUID(a.idempotency_key.split(":")[1]), [])
        with dryrun.use(rec):
            b, new_b = await engine.create_job(s, ACTOR, "t.vis", **kw)  # type: ignore[arg-type]
            assert b.id == a.id and not new_b  # found despite being hidden by default
            with pytest.raises(Exception, match="thật"):  # recorder on + explicit dry_run=False
                await engine.create_job(s, ACTOR, "t.vis", dry_run=False, **kw)  # type: ignore[arg-type]
        real, new_r = await engine.create_job(s, ACTOR, "t.vis", **kw)  # type: ignore[arg-type]
        assert new_r and not real.dry_run and real.id != a.id and real.idempotency_key == "same"
        # a real job squatting on the dry key is refused, never handed out as the dry job
        real.idempotency_key = f"dryrun:{rec.job_id}:clash"
        await s.flush()
        with dryrun.use(rec), pytest.raises(Conflict) as e:
            await engine.create_job(s, ACTOR, "t.vis", **{**kw, "idempotency_key": "clash"})  # type: ignore[arg-type]
        assert e.value.code == "dry_run_conflict"
        await s.rollback()


async def test_load_requires_dry_run_permission_or_404(admin, client, pair) -> None:  # type: ignore[no-untyped-def]
    real_id, dry_id = pair
    await _user(admin, "operator", f"vis-op-{TAG}@test.local")
    await _user(admin, "supervisor", f"vis-sup-{TAG}@test.local")
    await client.login(f"vis-op-{TAG}@test.local")
    async with get_sessionmaker()() as s:  # make the jobs unassigned so scope is not what answers 404
        await s.execute(Job.__table__.update().where(Job.id.in_(pair)).values(assignee_user_id=None))
        await s.commit()
    assert (await client.get(f"/api/core/jobs/{real_id}")).status_code == 200
    assert (await client.get(f"/api/core/jobs/{dry_id}")).status_code == 404
    assert (await admin.get(f"/api/core/jobs/{dry_id}")).status_code == 200  # holds the permission
    await client.login(f"vis-sup-{TAG}@test.local")  # a supervisor holds core.workflow.dry_run by default
    assert (await client.get(f"/api/core/jobs/{dry_id}")).status_code == 200


def test_step_context_is_built_only_in_the_engine() -> None:
    root = Path(__file__).resolve().parents[1] / "app"
    hits = [
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if any(
            isinstance(n, ast.Call) and getattr(n.func, "id", "") == "StepContext"
            for n in ast.walk(ast.parse(p.read_text()))
        )
    ]
    assert hits == ["core/workflow/engine.py"]


def test_not_yet_effective_never_waits_in_a_dry_run() -> None:
    from datetime import date

    from app.core.connectors import dryrun
    from app.modules.lifecycle.microsoft import not_yet_effective

    future = (date.today() + timedelta(days=400)).isoformat()
    assert not_yet_effective(future) is not None
    with dryrun.use(dryrun.DryRunRecorder(uuid.uuid4(), [])):
        assert not_yet_effective(future) is None


def test_job_table_is_only_touched_where_the_dry_run_filter_is_accounted_for() -> None:
    """The loader criteria covers ORM statements on Job only: raw SQL or Core on core_job must be allow-listed."""
    root = Path(__file__).resolve().parents[1] / "app"
    allowed = {
        "core/workflow/models.py",  # the table itself + child foreign keys
        "modules/playbook/models.py",
        "modules/lifecycle/models.py",  # AssetMovement.job_id foreign key only (never written in a dry run)
        "core/documents/models.py",
        "modules/workload/purchases_api.py",  # raw SQL that adds AND NOT j.dry_run
    }
    for p in root.rglob("*.py"):
        text = p.read_text()
        rel = p.relative_to(root).as_posix()
        assert "Job.__table__" not in text, rel
        if re.search(r"core_job(?![a-z_])", text):
            assert rel in allowed, rel


async def test_refresh_of_a_dry_job_is_not_hidden(pair) -> None:  # type: ignore[no-untyped-def]
    """Pins SQLAlchemy behaviour the API relies on: session.refresh() is not filtered by the loader criteria."""
    _, dry_id = pair
    async with get_sessionmaker()() as s:
        job = await engine.get_job(s, dry_id, include_dry_run=True)
        job.subject_label = "changed in memory"
        await s.refresh(job)
        assert job.subject_label == f"ZZDRY{TAG}"
