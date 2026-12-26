"""Phase 96: what coordinators see in the queue and which offboards are mailed at once."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, update

from app.core.auth.models import User
from app.core.connectors import smtp
from app.core.db import get_sessionmaker
from app.core.modules.registry import get_registry
from app.core.notifications import alerts as core_alerts
from app.core.timeutil import TZ, today_vn
from app.core.workflow.models import Job, JobStep
from app.modules.lifecycle import escalation
from app.modules.lifecycle.lateness import is_late
from app.modules.lifecycle.models import LifecycleRequest
from app.modules.lifecycle.next_actions import load
from app.modules.lifecycle.settings import LifecycleSettings
from tests.test_least_privilege import _user
from tests.test_notifications import FakeSMTP, setup_env

TODAY = today_vn()


@pytest.fixture
async def case(app):  # type: ignore[no-untyped-def]
    """``await case(rid, eff, ...)`` stores an offboard request and, unless job=None, its Job."""

    async def wipe() -> None:
        async with get_sessionmaker()() as s:
            await s.execute(
                delete(Job).where(Job.idempotency_key.like("esc-%")).execution_options(include_dry_run=True)
            )
            await s.execute(delete(LifecycleRequest).where(LifecycleRequest.id.like("esc-%")))
            await s.commit()

    async def add(
        rid: str,
        eff: date,
        *,
        job: str | None = "draft",
        account: str = "pending",
        request: str = "Open",
        assignee: str | None = None,
        **kw: Any,
    ) -> str:
        async with get_sessionmaker()() as s:
            s.add(
                LifecycleRequest(
                    id=f"esc-{rid}",
                    display_id=rid,
                    subject="x",
                    status=request,
                    kind="offboard",
                    employee_id="003551",
                    full_name=f"NV {rid}",
                    effective_date=eff,
                )
            )
            out = ""
            if job:
                j = Job(
                    workflow_key="lifecycle.offboard",
                    module_id="lifecycle",
                    status=job,
                    subject_key="003551",
                    subject_label=f"003551 – NV {rid}",
                    external_ref=f"esc-{rid}",
                    idempotency_key=f"esc-{rid}",
                    params={"effective_date": eff.isoformat()},
                    created_by="t",
                    assignee_name=assignee,
                    **kw,
                )
                j.steps = [
                    JobStep(
                        seq=1,
                        key="account_lock_manual",
                        title="Khoá",
                        kind="manual",
                        status=account,
                        output={"locked": True} if account == "done" else {},
                    )
                ]
                s.add(j)
                await s.flush()
                out = str(j.id)
            await s.commit()
            return out

    await wipe()
    yield add
    await wipe()


async def queue(*perms: str) -> dict[str, dict[str, Any]]:
    async with get_sessionmaker()() as s:
        user = SimpleNamespace(id="00000000-0000-0000-0000-000000000001", upn="x", has=lambda p: p in perms)
        return {i["key"]: i for i in await load(s, user)}


async def alerts(now: datetime) -> list[dict[str, Any]]:
    async with get_sessionmaker()() as s:
        items = await escalation.ALERT.load(s, now)
        return [i for i in items if "NV " in i["title"]]


def at(day: date, h: int, m: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


async def test_unclaimed_offboard_reaches_the_coordinator_a_day_before(case) -> None:  # type: ignore[no-untyped-def]
    soon = await case("s", TODAY + timedelta(days=1))
    far = await case("f", TODAY + timedelta(days=2))
    held = await case("h", TODAY + timedelta(days=1), assignee="An")
    q = await queue("lifecycle.job.assign")
    item = q[f"job:{soon}:unclaimed"]
    assert item["priority"] == 1 and "17:30" in item["detail"]
    assert f"job:{far}:unclaimed" not in q and f"job:{held}:unclaimed" not in q
    assert not any(
        k.endswith(":unclaimed") and k.startswith("job:") for k in await queue("lifecycle.job.view")
    )


async def test_past_lock_is_one_line_not_two(case) -> None:  # type: ignore[no-untyped-def]
    j = await case("o", TODAY - timedelta(days=1))
    q = await queue("lifecycle.job.assign")
    assert q[f"job:{j}:lock_overdue"]["priority"] == 0 and f"job:{j}:unclaimed" not in q


async def test_mail_after_the_limit_once_per_lock_time(case) -> None:  # type: ignore[no-untyped-def]
    j = await case("a", TODAY)
    assert await alerts(at(TODAY, 18, 29)) == []
    (item,) = await alerts(at(TODAY, 18, 30))
    assert item["key"] == f"offboard_lock:{j}:{at(TODAY, 17, 30).isoformat()}"
    assert item["href"] == f"/lifecycle/jobs/{j}" and "chưa ai nhận" in item["detail"]
    async with get_sessionmaker()() as s:
        row = await s.get(Job, j)
        row.params = {**row.params, "lock": {"at": at(TODAY, 20).isoformat(), "for": TODAY.isoformat()}}
        await s.commit()
    assert await alerts(at(TODAY, 20, 30)) == []
    (again,) = await alerts(at(TODAY, 21))
    assert again["key"] != item["key"]


async def test_no_mail_when_locked_cancelled_or_dry_run(case) -> None:  # type: ignore[no-untyped-def]
    await case("l", TODAY, job="waiting", account="done")
    await case("c", TODAY, request="Cancelled")
    await case("d", TODAY - timedelta(days=20), dry_run=True)
    assert await alerts(at(TODAY, 23)) == []


async def test_request_nobody_handles(case) -> None:  # type: ignore[no-untyped-def]
    day = TODAY - timedelta(days=1)
    await case("n", day, job=None)
    await case("x", day, job="cancelled")  # the draft was dropped, nothing locked
    await case("k", day, job="cancelled", account="done")  # locked before it was cancelled
    await case("z", day, job=None, request="Closed")  # queue only
    await case("old", TODAY - timedelta(days=30), job=None)
    titles = {i["title"] for i in await alerts(at(TODAY, 12))}
    assert titles == {"Chưa có Job khoá: NV n", "Chưa có Job khoá: NV x"}
    q = await queue("lifecycle.job.assign")
    assert {k for k in q if k.startswith("offboard:esc-")} == {f"offboard:esc-{r}:no_job" for r in "nxz"}
    assert not any(k.endswith(":no_job") for k in await queue("lifecycle.job.view"))


async def test_giving_up_on_entra_is_overdue(case) -> None:  # type: ignore[no-untyped-def]
    j = await case("e", TODAY)
    for status, mailed in (("waiting", 0), ("failed", 1)):
        async with get_sessionmaker()() as s:
            step = (await s.get(Job, j)).steps[0]
            step.key, step.status, step.before_state = "account_disable", status, {"uac": 512}
            await s.commit()
        assert len(await alerts(at(TODAY, 23))) == mailed


async def test_overdue_list_matches_the_queue(case, admin, client) -> None:  # type: ignore[no-untyped-def]
    old, fresh = (
        await case("p", TODAY - timedelta(days=6), job="waiting"),
        await case("r", TODAY - timedelta(days=5), job="waiting"),
    )
    ids = (await admin.get("/api/lifecycle/overdue-jobs")).json()
    assert old in ids and fresh not in ids
    line = (await queue("lifecycle.job.assign"))["jobs:late"]
    assert line["href"].endswith("status=overdue") and line["detail"].startswith(f"{len(ids)} Job")
    await _user(admin, "operator", "esc-op@test.local")
    await client.login("esc-op@test.local")
    assert (await client.get("/api/lifecycle/overdue-jobs")).status_code == 403


async def test_overdue_lock_is_mailed_to_the_manager_only(case, admin, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The whole path with the real registry: Job past its lock time -> core.alerts -> Manager's mailbox."""
    FakeSMTP.sent, FakeSMTP.calls = [], []
    monkeypatch.setattr(smtp, "smtp_factory", FakeSMTP)
    await setup_env(admin)
    people = {"manager": "esc-mgr@test.local", "supervisor": "esc-sup@test.local"}
    for role, upn in people.items():
        await _user(admin, role, upn)
    async with get_sessionmaker()() as s:
        await s.execute(update(User).values(email=None))
        for upn in people.values():
            await s.execute(update(User).where(User.upn == upn).values(email=upn))
        await s.commit()
    await case("w", TODAY)
    async with get_sessionmaker()() as s:
        await core_alerts.run(s, at(TODAY, 23))
    (msg,) = FakeSMTP.sent
    assert msg["To"] == people["manager"] and "NV w" not in msg["Subject"]
    assert "NV w" in msg.get_body(("plain",)).get_content()


def test_late_allows_time_after_the_effective_date() -> None:
    s, day = LifecycleSettings(), date(2026, 12, 1)

    def late(workflow: str, days: int, status: str = "waiting") -> bool:
        j: Any = SimpleNamespace(
            workflow_key=f"lifecycle.{workflow}", status=status, params={"effective_date": day.isoformat()}
        )
        return is_late(j, s, day + timedelta(days=days))

    assert not late("offboard", 5) and late("offboard", 6)
    assert not late("onboard", 3) and late("onboard", 4)
    assert not late("asset_debt", 0) and late("asset_debt", 1)
    assert not late("onboard", 9, "running") and not late("onboard", 9, "completed")


async def test_only_managers_get_the_mail_by_default() -> None:
    perm = next(p for _, p in get_registry().permissions() if p.code == escalation.ESCALATION)
    assert perm.default_roles == ("manager",)
    assert any(a is escalation.ALERT for m in get_registry().modules for a in m.alerts)
