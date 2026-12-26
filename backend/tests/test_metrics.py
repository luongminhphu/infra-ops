"""Job metrics: pure classification per request and the read-only API."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace as NS
from typing import Any

import pytest

from app.core.db import get_sessionmaker
from app.core.timeutil import TZ
from app.core.workflow.models import Job, JobStep
from app.modules.lifecycle import metrics
from app.modules.lifecycle.models import LifecycleRequest
from app.modules.lifecycle.settings import LifecycleSettings
from tests.test_least_privilege import _user

S = LifecycleSettings()
DAY = date(2031, 3, 10)


def at(hour: int, minute: int = 0, day: int = 10) -> datetime:
    return datetime(2031, 3, day, hour, minute, tzinfo=TZ)


AFTER = at(12, day=28)
BEFORE = at(9, day=1)


def step(key: str, status: str = "done", done: datetime | None = None, **output: Any) -> NS:
    return NS(key=key, status=status, finished_at=done, output=output)


def job(*steps: NS, status: str = "waiting", **params: Any) -> NS:
    return NS(id=uuid.uuid4(), status=status, params=params, steps=list(steps))


def req(created: datetime = BEFORE) -> NS:
    return NS(employee_id="E", effective_date=DAY, created_at=created)


ACC = "account_disable"
MAN = "account_lock_manual"
BIO = "biostar_offboard"


@pytest.mark.parametrize(
    ("jobs", "now", "created", "state", "reason"),
    [
        ([job(step(MAN, done=at(17, 40)), step(BIO, done=at(18, 30)))], AFTER, BEFORE, "on_time", ""),
        ([job(step(MAN, "verify", at(18, 0)), step(BIO, "skipped"))], AFTER, BEFORE, "on_time", ""),
        ([job(step(MAN, done=at(20, 50)))], AFTER, BEFORE, "missed", "Khoá trễ 3 giờ 20 phút"),
        ([job(step(MAN, done=at(17, 40)), step(BIO, "failed"))], AFTER, BEFORE, "missed", "Chưa khoá (BioStar)"),
        # AD locked, still waiting for Entra
        ([job(step(ACC, "waiting", locked_at=at(17, 31).isoformat()))], AFTER, BEFORE, "on_time", ""),
        # AD locked but gave up on Entra: the cloud account may still be enabled
        ([job(step(ACC, "failed", locked_at=at(17, 31).isoformat()))], AFTER, BEFORE, "missed", "Chưa khoá (tài khoản)"),
        # locked_at wins over the much later finish
        ([job(step(ACC, done=at(21, 0), locked_at=at(17, 31).isoformat()))], AFTER, BEFORE, "on_time", ""),
        # rejected at verify: finished_at stays on a failed step
        ([job(step(ACC, "failed", at(17, 31), locked_at=at(17, 31).isoformat()))], AFTER, BEFORE, "missed",
         "Chưa khoá (tài khoản)"),
        ([job(step(MAN, "failed", at(17, 31)))], AFTER, BEFORE, "missed", "Chưa khoá (tài khoản)"),
        ([job(step(MAN, "waiting"))], at(18, 0), BEFORE, "pending", "Chưa tới hạn"),
        ([job(step(MAN, "waiting"))], AFTER, at(17, 30), "late_request", "Request tạo sau giờ khoá"),
        ([], AFTER, BEFORE, "unknown", "Không có Job"),
        ([job(step("check_request"))], AFTER, BEFORE, "unknown", "Job cũ không có bước khoá tài khoản"),
        # not due yet: a missing Job or step is not judged
        ([], at(18, 0), BEFORE, "pending", "Chưa tới hạn"),
        ([job(step("check_request"))], at(18, 0), BEFORE, "pending", "Chưa tới hạn"),
        # cancelled Job locked in time, the re-created one later
        ([job(step(MAN, done=at(17, 35)), status="cancelled"), job(step(MAN, done=at(9, day=12)))], AFTER, BEFORE,
         "on_time", ""),
        # lock time set on the Job
        ([job(step(MAN, done=at(21, 30)), lock={"at": at(21, 0).isoformat(), "for": DAY.isoformat()})], AFTER,
         BEFORE, "on_time", ""),
    ],
)  # fmt: skip
def test_lock(jobs: list[NS], now: datetime, created: datetime, state: str, reason: str) -> None:
    assert metrics.classify_lock(req(created), jobs, S, now)[:2] == (state, reason)


def onboard(done: datetime | None, status: str = "done", assigned: list[Any] | None = None) -> NS:
    return job(
        step("ad_account", done=at(9, day=8)),
        step("m365_license", "skipped"),
        step("assign_assets", status, done, assigned=[{"id": "1"}] if assigned is None else assigned),
    )


@pytest.mark.parametrize(
    ("jobs", "now", "created", "state", "reason"),
    [
        ([onboard(at(23, 59, 9))], AFTER, BEFORE, "on_time", ""),
        ([onboard(at(23, 59, 9))], BEFORE, BEFORE, "on_time", ""),
        ([onboard(at(0, 0))], AFTER, BEFORE, "missed", "Xong trễ: gán tài sản"),
        ([onboard(None, "failed")], AFTER, BEFORE, "missed", "Chưa xong: gán tài sản"),
        ([onboard(None, "pending")], BEFORE, BEFORE, "pending", "Chưa tới hạn"),
        ([onboard(at(9), assigned=[])], AFTER, BEFORE, "on_time", ""),  # nothing to assign
        ([onboard(at(9))], AFTER, at(8), "late_request", "Request tạo sau hạn sẵn sàng"),
        ([], BEFORE, BEFORE, "pending", "Chưa tới hạn"),
        ([job(step("check_request"))], BEFORE, BEFORE, "pending", "Chưa tới hạn"),
        ([job(status="cancelled")], BEFORE, BEFORE, "pending", "Chưa tới hạn"),
        ([job(step("check_request"))], AFTER, BEFORE, "unknown", "Job không có bước tài khoản hay tài sản"),
        ([job(status="cancelled")], AFTER, BEFORE, "unknown", "Không có Job"),
        ([], AFTER, BEFORE, "unknown", "Không có Job"),
    ],
)
def test_onboard(jobs: list[NS], now: datetime, created: datetime, state: str, reason: str) -> None:
    assert metrics.classify_onboard(req(created), jobs, S, now)[:2] == (state, reason)


def test_onboard_deadline_follows_the_setting() -> None:
    early = LifecycleSettings(kpi_onboard_days=2)  # due 08/03 00:00
    jobs = [onboard(at(9, day=8))]
    assert metrics.classify_onboard(req(), jobs, S, AFTER)[0] == "on_time"
    assert metrics.classify_onboard(req(), jobs, early, AFTER)[0] == "missed"


async def test_saved_targets_reach_the_page(admin) -> None:  # type: ignore[no-untyped-def]
    url, period = "/api/lifecycle/settings", {"from": "2032-01-01", "to": "2032-01-31"}
    old = (await admin.get(url)).json()["values"]
    new = {"escalate_lock_hours": 4, "kpi_lock_target": 98, "kpi_onboard_days": 2, "kpi_onboard_target": 90,
           "kpi_assets_days": 7, "kpi_assets_target": 80}  # fmt: skip
    try:
        assert (await admin.put(url, json={**old, **new})).status_code == 200
        got = (await admin.get("/api/lifecycle/metrics", params=period)).json()["metrics"]
        assert [(m["key"], m["limit"], m["target"]) for m in got] == [
            ("lock", 4, 98), ("onboard", 2, 90), ("assets", 7, 80),
        ]  # fmt: skip
        assert (await admin.put(url, json={**old, "kpi_lock_target": 101})).status_code == 400
    finally:
        await admin.put(url, json=old)


def assets(*conditions: str, back: datetime | None = None, **params: Any) -> NS:
    rows = [{"id": str(i), "condition": c} for i, c in enumerate(conditions)]
    stored = step("return_assets", "done" if back else "pending", back)
    return job(step("collect_assets", returned=rows), stored, **params)


LATE = at(9, day=20)


@pytest.mark.parametrize(
    ("jobs", "returns", "now", "state", "reason"),
    [
        ([assets("good", "damaged", back=at(23, day=15))], {}, AFTER, "on_time", ""),
        ([assets("good", back=at(0, day=16))], {}, AFTER, "missed", "Trả đủ nhưng trễ hạn"),
        ([assets()], {}, AFTER, "none", "Không có tài sản"),
        ([assets("not_returned")], {("E", "0"): [at(9, day=12)]}, AFTER, "on_time", ""),
        ([assets("not_returned")], {("E", "0"): [at(9, day=12) - timedelta(days=90)]}, AFTER, "missed",
         "Còn 1 tài sản chưa trả về kho"),
        ([assets("not_returned", debt={"due": "2031-04-01"})], {}, AFTER, "missed",
         "Còn 1 tài sản chưa trả về kho (đã duyệt nợ)"),
        ([assets("not_returned")], {("E", "0"): [LATE]}, AFTER, "missed", "Trả đủ nhưng trễ hạn"),
        ([assets("good")], {}, BEFORE, "pending", "Chưa tới hạn"),
        ([job(step("collect_assets", "waiting"))], {}, BEFORE, "pending", "Chưa tới hạn"),
        ([job(step("collect_assets", "waiting"))], {}, AFTER, "missed", "Chưa ghi nhận thu hồi"),
        # the re-created Job no longer lists what the cancelled one took back
        ([assets("good", back=at(9)), assets()], {}, AFTER, "on_time", ""),
        ([job(step("check_request"))], {}, AFTER, "unknown", "Job cũ không có bước thu hồi tài sản"),
        ([], {}, AFTER, "unknown", "Không có Job"),
        ([], {}, BEFORE, "pending", "Chưa tới hạn"),
        # the previous holder gave it back, not this person
        ([assets("not_returned")], {("other", "0"): [at(9, day=1)]}, AFTER, "missed",
         "Còn 1 tài sản chưa trả về kho"),
    ],
)  # fmt: skip
def test_assets(jobs: list[NS], returns: dict[Any, Any], now: datetime, state: str, reason: str) -> None:
    assert metrics.classify_assets(req(), jobs, returns, S, now)[:2] == (state, reason)


def test_assets_late_request() -> None:
    assert metrics.classify_assets(req(at(0, day=16)), [], {}, S, AFTER)[0] == "late_request"


async def test_api(admin, client) -> None:  # type: ignore[no-untyped-def]
    # Own period (2031) and employee ids: other tests leave data in the database.
    ref, emp = f"m-{uuid.uuid4().hex[:8]}", "009931"
    async with get_sessionmaker()() as s:
        s.add(
            LifecycleRequest(
                id=ref, display_id=ref, kind="offboard", employee_id=emp, full_name="Metric Test",
                effective_date=date(2031, 3, 10), created_at=at(9, day=1),
            )
        )  # fmt: skip
        for key, done, dry, extra in (
            ("lifecycle.offboard", at(21, 0), False, "real"),
            ("lifecycle.offboard", at(17, 35), True, "dry"),  # would be on time, but is a dry run
            ("lifecycle.asset_debt", at(17, 35), False, "debt"),  # same external_ref, other workflow
        ):
            s.add(
                Job(
                    workflow_key=key, module_id="lifecycle", status="completed", subject_key=emp,
                    subject_label=emp, external_ref=ref, idempotency_key=f"metrics:{ref}:{extra}",
                    created_by="t", dry_run=dry,
                    steps=[
                        JobStep(seq=1, key=MAN, title="Khoá", kind="manual", status="done", finished_at=done)
                    ],
                )
            )  # fmt: skip
        await s.commit()

    url = "/api/lifecycle/metrics"
    period = {"from": "2031-03-01", "to": "2031-03-31"}
    for role, code in (("operator", 403), ("viewer", 403), ("supervisor", 200)):
        await _user(admin, role, f"metrics-{role}@test.local")
        await client.login(f"metrics-{role}@test.local")
        r = await client.get(url, params=period)
        assert r.status_code == code, r.text

    bad = await client.get(url, params={"from": "2031-03-02", "to": "2031-03-01"})
    assert bad.json()["error"]["code"] == "bad_period"
    body = r.json()
    lock = next(m for m in body["metrics"] if m["key"] == "lock")
    assert (lock["on_time"], lock["missed"], lock["rate"], lock["limit"]) == (0, 1, 0.0, 1)
    case = next(c for c in body["cases"] if c["employee_id"] == emp and c["metric"] == "lock")
    assert case["reason"] == "Khoá trễ 3 giờ 30 phút" and case["request"] == ref
    assert set(body["alerts"]) == {"enabled", "smtp", "recipients"}
    assert isinstance(body["backlog"], list) and isinstance(body["waiting_steps"], list)
