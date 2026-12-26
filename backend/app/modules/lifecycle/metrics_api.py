"""Read-only Job metrics: three on-time rates, the cases behind them and the current backlog."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.core.auth.deps import CurrentUser, require
from app.core.db import get_session
from app.core.errors import AppError
from app.core.mail.service import smtp_configured
from app.core.notifications import alerts
from app.core.notifications import service as notifications
from app.core.timeutil import TZ, today_vn
from app.core.workflow.models import Job
from app.modules.lifecycle import metrics
from app.modules.lifecycle.assignment import JOB_WORKFLOWS
from app.modules.lifecycle.escalation import ESCALATION
from app.modules.lifecycle.lateness import is_late
from app.modules.lifecycle.models import AssetMovement, LifecycleRequest
from app.modules.lifecycle.next_actions import job_item
from app.modules.lifecycle.settings import LifecycleSettings
from app.modules.lifecycle.settings import load as load_module_settings

router = APIRouter(tags=["lifecycle"])

STATES = ("on_time", "missed", "pending", "late_request", "unknown")
LISTED = ("missed", "late_request", "unknown")
MAX_CASES = 300
_NO_EXTRAS = (raiseload(Job.evidence), raiseload(Job.assignments))


async def _rates(session: AsyncSession, s: LifecycleSettings, start: date, end: date) -> dict[str, Any]:
    reqs = [
        r
        for r in await session.scalars(
            select(LifecycleRequest).where(
                LifecycleRequest.kind.in_(("onboard", "offboard")),
                LifecycleRequest.effective_date.between(start, end),
            )
        )
        if not s.is_cancelled(r.status)
    ]
    jobs: defaultdict[tuple[str | None, str], list[Job]] = defaultdict(list)
    for j in await session.scalars(
        select(Job)
        .where(
            Job.workflow_key.in_(("lifecycle.onboard", "lifecycle.offboard")),
            Job.external_ref.in_([r.id for r in reqs]),
        )
        .options(*_NO_EXTRAS)
        .order_by(Job.created_at)
    ):
        jobs[(j.external_ref, j.workflow_key)].append(j)

    returns: defaultdict[tuple[str | None, str], list[datetime]] = defaultdict(list)
    if ids := metrics.not_returned_ids([j for group in jobs.values() for j in group]):
        rows = await session.execute(
            select(AssetMovement.employee_id, AssetMovement.asset_id, AssetMovement.at).where(
                AssetMovement.direction == "return", AssetMovement.asset_id.in_(ids)
            )
        )
        for employee_id, asset_id, at in rows:
            returns[(employee_id, asset_id)].append(at)

    now = datetime.now(TZ)
    counts = {k: dict.fromkeys(STATES, 0) for k in ("lock", "onboard", "assets")}
    cases: list[dict[str, Any]] = []
    for r in reqs:
        mine = jobs.get((r.id, f"lifecycle.{r.kind}"), [])
        if r.kind == "onboard":
            results = {"onboard": metrics.classify_onboard(r, mine, s, now)}
        else:
            results = {
                "lock": metrics.classify_lock(r, mine, s, now),
                "assets": metrics.classify_assets(r, mine, returns, s, now),
            }
        for key, (state, reason, job) in results.items():
            if state == "none":
                continue
            counts[key][state] += 1
            if state in LISTED:
                cases.append(
                    {
                        "metric": key,
                        "state": state,
                        "employee_id": r.employee_id or "",
                        "full_name": r.full_name or "",
                        "effective_date": r.effective_date,
                        "request": r.display_id or r.id,
                        "job_id": str(job.id) if job else None,
                        "reason": reason,
                    }
                )

    goals = {
        "lock": (s.kpi_lock_target, s.escalate_lock_hours),
        "onboard": (s.kpi_onboard_target, s.kpi_onboard_days),
        "assets": (s.kpi_assets_target, s.kpi_assets_days),
    }
    out = []
    for key, c in counts.items():
        judged = c["on_time"] + c["missed"]
        out.append(
            {
                "key": key,
                "target": goals[key][0],
                "limit": goals[key][1],
                **c,
                "rate": round(c["on_time"] / judged, 4) if judged else None,
            }
        )
    cases.sort(key=lambda c: (c["effective_date"], c["employee_id"]), reverse=True)
    return {
        "accounts_measured": s.microsoft_enabled,
        "metrics": out,
        "cases": cases[:MAX_CASES],
        "cases_total": len(cases),
    }


async def _open_work(session: AsyncSession, s: LifecycleSettings) -> dict[str, Any]:
    """Where open Jobs are stuck right now (not tied to the period)."""
    jobs = await session.scalars(
        select(Job)
        .where(Job.workflow_key.in_(JOB_WORKFLOWS), Job.status.not_in(("completed", "cancelled")))
        .options(*_NO_EXTRAS)
    )
    today = today_vn()
    people: dict[str | None, dict[str, Any]] = {}
    steps: dict[tuple[str, str], dict[str, Any]] = {}
    for j in jobs:
        name = j.assignee_name or None
        p = people.setdefault(name, {"name": name, "open": 0, "late": 0, "failed": 0})
        p["open"] += 1
        p["late"] += is_late(j, s, today)
        p["failed"] += j.status == "failed"
        item = job_item(j, today)
        if item is None or item.get("passive"):
            continue
        current = next((st.title for st in j.steps if st.key == j.current_step), "")
        title = "Chưa bắt đầu" if j.status == "draft" else current
        w = steps.setdefault(
            (j.workflow_key, title), {"workflow_key": j.workflow_key, "step": title, "count": 0, "failed": 0}
        )
        w["count"] += 1
        w["failed"] += j.status == "failed"
    return {
        "backlog": sorted(people.values(), key=lambda p: (-p["late"], -p["open"], p["name"] or "")),
        "waiting_steps": sorted(steps.values(), key=lambda w: (-w["count"], w["step"])),
    }


@router.get("/metrics")
async def job_metrics(
    _: CurrentUser = Depends(require("lifecycle.job.view_all")),
    session: AsyncSession = Depends(get_session),
    date_from: date = Query(alias="from"),
    date_to: date = Query(alias="to"),
) -> dict[str, Any]:
    if date_to < date_from or (date_to - date_from).days > 1100:
        raise AppError("Khoảng thời gian không hợp lệ (tối đa 3 năm).", code="bad_period")
    s = await load_module_settings(session)
    cfg = await notifications.load(session)
    return {
        "from": date_from,
        "to": date_to,
        "alerts": {
            "enabled": cfg.enabled,
            "smtp": await smtp_configured(session),
            "recipients": len(await alerts.recipients(session, ESCALATION)),
        },
        **await _rates(session, s, date_from, date_to),
        **await _open_work(session, s),
    }


@router.get("/overdue-jobs")
async def overdue_jobs(
    _: CurrentUser = Depends(require("lifecycle.job.assign")), session: AsyncSession = Depends(get_session)
) -> list[str]:
    """Ids the Job list filters on, so the page and the queue line share ``is_late``."""
    s = await load_module_settings(session)
    today = today_vn()
    jobs = await session.scalars(
        select(Job)
        .where(Job.workflow_key.in_(JOB_WORKFLOWS), Job.status.in_(("draft", "waiting", "failed")))
        .options(raiseload(Job.steps), *_NO_EXTRAS)
    )
    return [str(j.id) for j in jobs if is_late(j, s, today)]
