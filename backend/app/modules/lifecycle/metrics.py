"""Job metrics (lock on time, onboard ready, assets back): pure classification of one RTR request.

``jobs`` are all Jobs (cancelled included) of the request's own workflow, oldest first. Each function returns
``(state, reason_vi, job)``; state is on_time | missed | pending | late_request | unknown | none (not counted).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from typing import Any

from app.core.timeutil import TZ
from app.modules.lifecycle.offboard_lock import ACCOUNT_STEPS, lock_time
from app.modules.lifecycle.settings import LifecycleSettings

DONE = ("done", "verify")
RETURN_LOOKBACK = timedelta(days=30)  # a device handed in before the last working day still counts
ONBOARD_STEPS = {"ad_account": "tài khoản AD", "m365_license": "license M365", "assign_assets": "gán tài sản"}

Result = tuple[str, str, Any]


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, TZ)


def _steps(job: Any) -> dict[str, Any]:
    return {s.key: s for s in job.steps}


def _current(jobs: Sequence[Any]) -> Any:
    """Newest Job that is not cancelled; the newest one when all are."""
    return next((j for j in reversed(jobs) if j.status != "cancelled"), jobs[-1] if jobs else None)


def _locks(job: Any) -> tuple[datetime | None, list[str]] | None:
    """(when everything was locked, what is still open); None for a Job without an account step."""
    steps = _steps(job)
    account = next((steps[k] for k in ACCOUNT_STEPS if k in steps), None)
    if account is None:
        return None
    times: list[datetime] = []
    open_: list[str] = []
    at = (account.output or {}).get("locked_at")
    # locked_at alone = AD locked, still waiting for Entra (failed = gave up on it). A finished_at on an open step = rejected at verify.
    if account.status in DONE or (at and account.finished_at is None and account.status != "failed"):
        times.append(datetime.fromisoformat(at) if at else account.finished_at)
    else:
        open_.append("tài khoản")
    door = steps.get("biostar_offboard")
    if door is not None and door.status != "skipped":
        if door.status in DONE:
            times.append(door.finished_at)
        else:
            open_.append("BioStar")
    return (None if open_ else max(times)), open_


def classify_lock(req: Any, jobs: Sequence[Any], s: LifecycleSettings, now: datetime) -> Result:
    job = _current(jobs)
    live = job if job is not None and job.status != "cancelled" else None
    at = lock_time(live.params if live else {}, req.effective_date)
    assert at is not None  # requests are picked by effective date
    deadline = at + timedelta(hours=s.escalate_lock_hours)
    if req.created_at and req.created_at >= at:
        return "late_request", "Request tạo sau giờ khoá", job
    found = [(j, r) for j in jobs if (r := _locks(j)) is not None]
    locked = [(r[0], j) for j, r in found if r[0] is not None]
    if locked:
        when, first = min(locked, key=lambda x: x[0])
        if when <= deadline:
            return "on_time", "", first
        hours, minutes = divmod(int((when - at).total_seconds()) // 60, 60)
        return "missed", f"Khoá trễ {hours} giờ {minutes} phút", first
    if now < deadline:  # nothing is concluded before it is due, not even a missing Job
        return "pending", "Chưa tới hạn", job
    if job is None:
        return "unknown", "Không có Job", None
    if not found:
        return "unknown", "Job cũ không có bước khoá tài khoản", job
    return "missed", f"Chưa khoá ({', '.join(found[-1][1][1])})", job


def classify_onboard(req: Any, jobs: Sequence[Any], s: LifecycleSettings, now: datetime) -> Result:
    due = _midnight(req.effective_date - timedelta(days=s.kpi_onboard_days))
    job = _current(jobs)
    if req.created_at and req.created_at >= due:
        return "late_request", "Request tạo sau hạn sẵn sàng", job
    live = job is not None and job.status != "cancelled"
    wanted = [
        (label, step)
        for key, label in ONBOARD_STEPS.items()
        if live
        and (step := _steps(job).get(key)) is not None
        and step.status != "skipped"
        and not (key == "assign_assets" and step.status in DONE and not (step.output or {}).get("assigned"))
    ]
    open_ = [label for label, step in wanted if step.status not in DONE]
    late = [label for label, step in wanted if step.status in DONE and step.finished_at >= due]
    if wanted and not open_ and not late:
        return "on_time", "", job
    if now < due:  # nothing is concluded before it is due, not even a missing Job
        return "pending", "Chưa tới hạn", job
    if not live:
        return "unknown", "Không có Job", job
    if not wanted:
        return "unknown", "Job không có bước tài khoản hay tài sản", job
    parts = [
        f"Chưa xong: {', '.join(open_)}" if open_ else "",
        f"Xong trễ: {', '.join(late)}" if late else "",
    ]
    return "missed", "; ".join(p for p in parts if p), job


def classify_assets(
    req: Any,
    jobs: Sequence[Any],
    returns: dict[tuple[str | None, str], list[datetime]],  # (employee id, asset id): a device changes hands
    s: LifecycleSettings,
    now: datetime,
) -> Result:
    due = _midnight(req.effective_date + timedelta(days=s.kpi_assets_days + 1))  # end of the last day
    job = _current(jobs)
    if req.created_at and req.created_at >= due:
        return "late_request", "Request tạo sau hạn thu hồi", job
    if job is None:
        return ("pending", "Chưa tới hạn", None) if now < due else ("unknown", "Không có Job", None)
    if not any("collect_assets" in _steps(j) for j in jobs):
        return "unknown", "Job cũ không có bước thu hồi tài sản", job
    debt = " (đã duyệt nợ)" if any(j.params.get("debt") for j in jobs) else ""
    collected = False
    # Across all Jobs: a re-created Job no longer lists what a cancelled one already took back.
    items: dict[str, datetime | None] = {}
    for j in jobs:
        steps = _steps(j)
        collect = steps.get("collect_assets")
        if collect is None or collect.status not in DONE:
            continue
        collected = True
        stored = steps.get("return_assets")
        for row in (collect.output or {}).get("returned", []):
            key = str(row.get("id") or row.get("name"))
            if row.get("condition") == "not_returned":
                since = _midnight(req.effective_date) - RETURN_LOOKBACK
                back = min((t for t in returns.get((req.employee_id, key), []) if t > since), default=None)
            else:
                back = stored.finished_at if stored is not None and stored.status in DONE else None
            known = [t for t in (items.get(key), back) if t is not None]
            items[key] = min(known) if known else None
    if not collected:
        if now < due:
            return "pending", "Chưa tới hạn", job
        return "missed", "Chưa ghi nhận thu hồi" + debt, job
    if not items:
        return "none", "Không có tài sản", job
    missing = sum(1 for t in items.values() if t is None)
    if missing:
        if now < due:
            return "pending", "Chưa tới hạn" + debt, job
        return "missed", f"Còn {missing} tài sản chưa trả về kho" + debt, job
    if max(t for t in items.values() if t is not None) < due:
        return "on_time", "", job
    return "missed", "Trả đủ nhưng trễ hạn" + debt, job


def not_returned_ids(jobs: Sequence[Any]) -> set[str]:
    """Asset ids whose return only the handover ledger can show."""
    return {
        str(row["id"])
        for j in jobs
        for step in j.steps
        if step.key == "collect_assets" and step.status in DONE
        for row in (step.output or {}).get("returned", [])
        if row.get("condition") == "not_returned" and row.get("id")
    }
