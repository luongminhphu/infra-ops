"""Offboard lock time (17:30 on the last working day): the gate, the manual lock step, lock_at, review, queue."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import respx
from ldap3.core.exceptions import LDAPSocketOpenError
from sqlalchemy import select

from app.core.audit.models import AuditLog
from app.core.connectors.active_directory import AdError
from app.core.db import get_sessionmaker
from app.core.errors import PersonalCredentialMissing
from app.core.timeutil import TZ, today_vn
from app.core.workflow import engine
from app.core.workflow.models import Job, JobStep
from app.modules.lifecycle import microsoft as ms
from app.modules.lifecycle import offboard_lock as lock
from app.modules.lifecycle.jobs_api import refresh_last_days
from app.modules.lifecycle.models import LifecycleRequest
from app.modules.lifecycle.next_actions import job_item, lock_overdue
from app.modules.lifecycle.workflows import OFFBOARD
from tests.test_ms_offboard import ctx, env, fresh_job  # noqa: F401  (fixture)
from tests.test_ms_onboard import cfg
from tests.test_workflows import job, run_worker, settle, step, systems, verify  # noqa: F401  (fixture)

DAY = date(2026, 3, 10)


def at(hour: int, minute: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)


class Sdp:
    """Stands in for the live SDP read; ``answer`` is the request dict or the error to raise."""

    def __init__(self) -> None:
        self.answer: Any = {}
        self.reads = 0

    async def open(self, *_a: Any, **_k: Any) -> Sdp:
        return self

    async def __aenter__(self) -> Sdp:
        return self

    async def __aexit__(self, *_a: object) -> None:
        return None

    async def get_request(self, _rid: str) -> dict[str, Any]:
        self.reads += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def gate(monkeypatch):  # type: ignore[no-untyped-def]
    e = SimpleNamespace(now=at(9), sdp=Sdp(), row=SimpleNamespace(status="Open", effective_date=DAY))
    monkeypatch.setattr(lock, "_now", lambda: e.now)
    monkeypatch.setattr(lock, "sdp_as_owner", e.sdp.open)

    async def get(*_a: Any, **_k: Any) -> Any:
        return e.row

    params = {"request_id": "1", "effective_date": DAY.isoformat()}
    e.job = SimpleNamespace(params=params, dry_run=False)

    class Ctx(SimpleNamespace):
        @property
        def params(self) -> dict[str, Any]:
            return self.job.params

    e.ctx = Ctx(session=SimpleNamespace(get=get), job=e.job, step=SimpleNamespace(before_state=None))
    e.run = lambda: lock.lock_gate(e.ctx, cfg())
    return e


async def test_gate_waits_until_1730_with_hourly_looks(gate) -> None:  # type: ignore[no-untyped-def]
    out = await gate.run()
    assert out.status == "waiting" and out.run_at == at(10) and "17:30 10/03/2026" in out.message
    gate.now = at(17, 10)
    assert (await gate.run()).run_at == at(17, 30)
    assert gate.sdp.reads == 0  # before the time only the synced copy is used
    gate.now = at(17, 30)
    assert await gate.run() is None and gate.sdp.reads == 1


@pytest.mark.parametrize("error", [PersonalCredentialMissing("thiếu khoá"), RuntimeError("sdp down")])
async def test_gate_locks_when_sdp_cannot_be_read(gate, error) -> None:  # type: ignore[no-untyped-def]
    gate.now, gate.sdp.answer = at(17, 31), error
    assert await gate.run() is None


async def test_gate_cancelled_request_does_not_lock_closed_one_does(gate) -> None:  # type: ignore[no-untyped-def]
    gate.row.status = "Cancelled"
    assert (await gate.run()).status == "failed"  # synced, before the time
    gate.row.status, gate.now = "Open", at(18)
    gate.sdp.answer = {"status": {"name": "Cancelled"}}
    assert (await gate.run()).status == "failed"  # found by the live read
    gate.sdp.answer = {"status": {"name": "Closed"}}
    assert await gate.run() is None
    # a step that already wrote something is never gated again
    gate.sdp.answer = {"status": {"name": "Cancelled"}}
    gate.ctx.step.before_state = {"dn": "x"}
    assert await gate.run() is None


async def test_gate_follows_the_last_working_day(gate) -> None:  # type: ignore[no-untyped-def]
    gate.job.params = {**gate.job.params, "lock": {"at": at(12).isoformat(), "for": DAY.isoformat()}}
    gate.now = at(11, 30)
    assert (await gate.run()).run_at == at(12)
    later = DAY + timedelta(days=2)
    gate.row.effective_date = later  # synced change: the override no longer applies
    out = await gate.run()
    assert out.status == "waiting" and "17:30 12/03/2026" in out.message
    assert gate.job.params["effective_date"] == later.isoformat()
    gate.now = at(17, 30, later)  # changed on SDP after the last sync: the live read wins
    gate.sdp.answer = {"description": "<div>3. Ngày hiệu lực: 20/03/2026</div>"}
    assert (await gate.run()).status == "waiting"
    assert gate.job.params["effective_date"] == "2026-03-20"


async def test_gate_without_a_date_asks_for_a_time(gate) -> None:  # type: ignore[no-untyped-def]
    gate.row.effective_date = None
    gate.job.params = {"request_id": "1", "effective_date": None}
    out = await gate.run()
    assert out.status == "failed" and "đặt giờ khoá" in out.message


# ------------------------------------------------------------------ account_disable
async def test_disable_retries_transient_errors_and_resets_password_once(env, monkeypatch) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    real = env.ad.disable

    async def down(_dn: str) -> None:
        try:
            raise LDAPSocketOpenError("down")
        except LDAPSocketOpenError:
            raise AdError("Không kết nối được LDAPS.") from None

    env.ad.disable = down
    c = ctx()
    out = await ms.account_disable(c)
    assert out.status == "waiting" and out.retry_in_seconds == 120
    assert out.before_state is None  # nothing locked yet: the lock time still applies on the retry

    async def denied(_dn: str) -> None:
        raise AdError("Active Directory từ chối thao tác: insufficientAccessRights")

    env.ad.disable = denied
    assert (await ms.account_disable(c)).status == "failed"
    env.ad.disable = real
    assert "locked_at" not in (c.step.output or {})  # nothing locked so far
    await ms.account_disable(c)
    locked_at = c.step.output["locked_at"]
    env.graph.synced = True
    done = await ms.account_disable(c)
    assert (
        done.status == "done"
        and done.output["locked"] is True
        and c.step.output == {"password_reset": True, "locked_at": locked_at}  # waiting for Entra keeps it
    )
    assert [x[0] for x in env.ad.calls] == ["disable", "pwd", "pwd"]
    env.ad.users[0]["userAccountControl"] = (
        512  # someone enabled it again: the new lock is the one that counts
    )
    await ms.account_disable(c)
    assert c.step.output["locked_at"] > locked_at


async def test_disable_password_reset_failure_only_warns(env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async def boom(_dn: str) -> None:
        raise AdError("Active Directory từ chối thao tác: unwillingToPerform")

    env.ad.set_password_random = boom
    env.graph.synced = True
    out = await ms.account_disable(ctx())
    assert out.status == "done" and "đặt lại thủ công" in out.message


# ------------------------------------------------------------------ definitions, queue
def test_offboard_locks_do_not_wait_and_old_jobs_still_finish() -> None:
    defs = {d.key: d for d in OFFBOARD.steps}
    assert [d.key for d in OFFBOARD.steps][:4] == [
        "account_disable", "account_lock_manual", "biostar_offboard", "check_request",
    ]  # fmt: skip
    assert defs["account_lock_manual"].when({}) and not defs["account_lock_manual"].when({"microsoft": True})
    old = ["check_request", "biostar_offboard", "find_sdp_user", "account_disable", "mailbox_handover",
           "ad_move_ban", "collect_assets", "return_assets", "return_doc", "rtr_checklist", "close_request"]  # fmt: skip
    steps = [SimpleNamespace(key=k, seq=i, status="pending") for i, k in enumerate(old)]
    while open_ := [s for s in steps if s.status != "done"]:
        now_ready = [s for s in open_ if engine.ready(steps, s, defs)]
        assert now_ready, [s.key for s in open_]  # never deadlocks
        now_ready[0].status = "done"


def _job(status: str, *steps: SimpleNamespace, **params: Any) -> Any:
    return SimpleNamespace(
        id="1", workflow_key="lifecycle.offboard", subject_label="A", status=status, steps=list(steps),
        current_step=steps[0].key, params={"effective_date": DAY.isoformat(), **params},
    )  # fmt: skip


def _step(key: str, status: str = "waiting", kind: str = "manual", **kw: Any) -> SimpleNamespace:
    base = dict(key=key, seq=1, title=key, status=status, kind=kind, next_run_at=None, message="",
                requires_confirm=False, confirmed_at=None, before_state=None)  # fmt: skip
    return SimpleNamespace(**{**base, **kw})


def test_queue_items() -> None:
    later = datetime.now(UTC) + timedelta(hours=1)
    assert job_item(_job("waiting", _step("account_lock_manual", next_run_at=later)), DAY) is None
    # a failed Job whose current step is other ready work shows that work
    item = job_item(_job("failed", _step("collect_assets")), DAY)
    assert item and item["action"] == "Thực hiện"
    after, before = at(18), at(17)
    assert lock_overdue(_job("draft", _step("account_disable", "pending")), after)
    assert not lock_overdue(_job("draft", _step("account_disable", "pending")), before)
    assert not lock_overdue(_job("draft", _step("account_disable", "pending")), at(17, 31))  # grace
    waiting = _step("account_disable", "waiting", before_state={"uac": 512})  # AD locked, Entra follows
    assert not lock_overdue(_job("waiting", waiting), after)
    assert lock_overdue(_job("failed", _step("biostar_offboard", "failed")), after)
    assert not lock_overdue(
        _job("waiting", _step("account_disable", "verify"), _step("biostar_offboard", "skipped")), after
    )


# ------------------------------------------------------------------ end to end, Microsoft off
async def _set_day(day: date) -> None:
    async with get_sessionmaker()() as s:
        row = await s.get(LifecycleRequest, "9102")
        row.effective_date = day
        await s.commit()


@respx.mock(assert_all_called=False)
async def test_offboard_locks_on_time_review_and_confirm(admin, client, systems) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    day = today_vn() + timedelta(days=3)
    await _set_day(day + timedelta(days=9))
    systems.requests["9102"] = "Closed"  # check_request fails; the locks must not care
    j = await fresh_job(admin, "9102")
    await _set_day(day)  # HR moves the date before anybody confirmed: the sync updates the Job
    async with get_sessionmaker()() as s:
        assert await refresh_last_days(s) == 1 and await refresh_last_days(s) == 0
        await s.commit()
    j = await job(admin, j["id"])
    assert j["params"]["effective_date"] == day.isoformat()
    j = (await admin.post(f"/api/core/jobs/{j['id']}/start", json={"version": j["version"]})).json()
    j = await settle(admin, j["id"])
    assert step(j, "check_request")["status"] == "failed" and j["status"] == "failed"
    manual = step(j, "account_lock_manual")
    assert manual["status"] == "waiting" and manual["next_run_at"] and manual["ready"]
    early = await admin.post(
        f"/api/core/jobs/{j['id']}/steps/account_lock_manual/complete", json={"data": {}}
    )
    assert early.json()["error"]["message"].startswith("Hẹn khoá lúc 17:30"), early.text
    await admin.post(f"/api/core/jobs/{j['id']}/steps/biostar_offboard/confirm", json={"typed": "002100"})
    await run_worker()
    j = await job(admin, j["id"])
    assert (
        step(j, "biostar_offboard")["status"] == "waiting"
        and systems.bs_users["002100"]["disabled"] == "false"
    )

    url = f"/api/lifecycle/jobs/{j['id']}/params"
    await client.login("hd-wf@test.local")  # operator: may not postpone
    later = datetime.combine(day, lock.LOCK_TIME, TZ) + timedelta(hours=1)
    r = await client.put(url, json={"version": j["version"], "lock_at": later.isoformat()})
    assert r.status_code == 403, r.text
    now = datetime.now(TZ).isoformat()
    r = await admin.put(url, json={"version": j["version"], "lock_at": now})
    assert r.status_code == 200, r.text
    assert r.json()["params"]["lock"] == {"at": now, "for": day.isoformat()}
    await run_worker()  # locking sooner than confirmed: nothing happens until the ID is typed again
    j = await job(admin, j["id"])
    assert not step(j, "biostar_offboard")["confirmed_at"], step(j, "biostar_offboard")
    assert systems.bs_users["002100"]["disabled"] == "false"
    await admin.post(f"/api/core/jobs/{j['id']}/steps/biostar_offboard/confirm", json={"typed": "002100"})
    j = await settle(admin, j["id"])
    assert systems.bs_users["002100"]["disabled"] == "true"
    r = await admin.post(f"/api/core/jobs/{j['id']}/steps/account_lock_manual/complete", json={"data": {}})
    assert r.status_code == 200, r.text
    assert j["status"] != "completed"
    r = await admin.put(url, json={"version": (await job(admin, j["id"]))["version"], "lock_at": now})
    assert r.json()["error"]["code"] == "lock_started", r.text
    async with get_sessionmaker()() as s:
        row = await s.scalar(
            select(AuditLog).where(
                AuditLog.target_id == j["id"], AuditLog.action == "lifecycle.offboard_lock_changed"
            )
        )
    assert row.after == {"lock_at": now} and row.before["lock_at"].startswith(f"{day.isoformat()}T17:30")

    # review: a completed Job without a lock step is not "Đã thu hồi" until someone confirms
    async with get_sessionmaker()() as s:
        for st in await s.scalars(select(JobStep).where(JobStep.job_id == j["id"])):
            if st.key == "account_lock_manual":
                await s.delete(st)
        (await s.get(Job, j["id"])).status = "completed"
        await s.commit()
    review = f"/api/lifecycle/offboard-review?month={day:%Y-%m}"
    item = next(i for i in (await admin.get(review)).json()["items"] if i["employee_id"] == "002100")
    assert not item["account_locked"] and item["can_confirm_account"] and not item["done"]
    assert "chưa xác nhận khoá tài khoản" in item["hr_status"]
    confirm = f"/api/lifecycle/offboard-review/{j['id']}/confirm-account"
    assert (await admin.post(confirm, json={"note": " a "})).status_code == 422
    r = await admin.post(confirm, json={"note": "Đã kiểm tra trên AD"})
    assert r.status_code == 204, r.text
    item = next(i for i in (await admin.get(review)).json()["items"] if i["employee_id"] == "002100")
    assert item["account_locked"] and not item["can_confirm_account"]
    async with get_sessionmaker()() as s:
        await s.delete(await s.get(Job, j["id"]))
        await s.commit()
    await _set_day(date(2026, 11, 10))
