"""Offboard cases a coordinator must hear about: past the lock time, or with no Job to lock them at all.

The queue (``next_actions``) and the immediate mail (``ALERT``) both read from here.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.core.modules.manifest import AlertSource
from app.core.timeutil import TZ
from app.core.workflow.models import Job
from app.modules.lifecycle.lateness import effective, lock_overdue
from app.modules.lifecycle.models import LifecycleRequest
from app.modules.lifecycle.offboard_lock import default_lock_time, fmt_at, lock_time
from app.modules.lifecycle.offboard_review import account_locked
from app.modules.lifecycle.settings import LifecycleSettings
from app.modules.lifecycle.settings import load as load_module_settings

ESCALATION = "lifecycle.escalation.receive"
OFFBOARD_KEY = "lifecycle.offboard"
NO_JOB_DAYS = 7  # older requests were handled before / outside the app: listing them would bury today's


async def open_offboards(session: AsyncSession) -> list[Job]:
    return list(
        await session.scalars(
            select(Job)
            .where(Job.workflow_key == OFFBOARD_KEY, Job.status.not_in(["completed", "cancelled"]))
            .options(raiseload(Job.evidence), raiseload(Job.assignments))
        )
    )


async def without_job(
    session: AsyncSession, s: LifecycleSettings, now: datetime, grace: timedelta
) -> list[LifecycleRequest]:
    """Recent offboard requests past their lock time that no Job is handling and no Job ever locked (e.g. an
    unreadable request, or a draft cancelled because the request was closed early on SDP)."""
    today = now.astimezone(TZ).date()
    reqs = (
        await session.scalars(
            select(LifecycleRequest)
            .where(
                LifecycleRequest.kind == "offboard",
                LifecycleRequest.effective_date >= today - timedelta(days=NO_JOB_DAYS),
                LifecycleRequest.effective_date <= today,
            )
            .order_by(LifecycleRequest.effective_date.desc())
        )
    ).all()
    reqs = [
        r
        for r in reqs
        if not s.is_cancelled(r.status)
        and (at := default_lock_time(r.effective_date)) is not None
        and at + grace <= now
    ]
    if not reqs:
        return []
    jobs = await session.scalars(
        select(Job)
        .where(Job.workflow_key == OFFBOARD_KEY, Job.external_ref.in_([r.id for r in reqs]))
        .options(raiseload(Job.evidence), raiseload(Job.assignments))
    )
    covered = {j.external_ref for j in jobs if j.status != "cancelled" or account_locked(j)}
    return [r for r in reqs if r.id not in covered]


async def _load(session: AsyncSession, now: datetime) -> list[dict[str, Any]]:
    s = await load_module_settings(session)
    grace = timedelta(hours=s.escalate_lock_hours)
    jobs = [j for j in await open_offboards(session) if lock_overdue(j, now, grace)]
    refs = [j.external_ref for j in jobs if j.external_ref]
    status = {
        i: st
        for i, st in (
            await session.execute(
                select(LifecycleRequest.id, LifecycleRequest.status).where(LifecycleRequest.id.in_(refs))
            )
        ).all()
    }
    items = []
    for j in jobs:
        at = lock_time(j.params, effective(j))
        if at is None or s.is_cancelled(status.get(j.external_ref or "")):
            continue  # nobody is leaving: the Job only has to be cancelled
        items.append(
            {
                "key": f"offboard_lock:{j.id}:{at.isoformat()}",  # a new lock time is news again
                "title": f"Chưa khoá: {j.subject_label}",
                "detail": f"Giờ khoá {fmt_at(at)}. Phụ trách: {j.assignee_name or 'chưa ai nhận'}.",
                "due": j.params.get("effective_date"),
                "href": f"/lifecycle/jobs/{j.id}",
            }
        )
    for r in await without_job(session, s, now, grace):
        if s.is_closed(r.status):
            continue  # someone closed it on SDP: the queue asks to check, no urgent mail
        items.append(
            {
                "key": f"offboard_no_job:{r.id}:{r.effective_date}",
                "title": f"Chưa có Job khoá: {r.full_name or r.employee_id or 'chưa rõ tên'}",
                "detail": f"Request #{r.display_id or r.id} đã quá giờ khoá mà app chưa có Job xử lý.",
                "due": r.effective_date.isoformat() if r.effective_date else None,
                "href": "/lifecycle/requests",
            }
        )
    items.sort(key=lambda i: str(i["due"] or ""), reverse=True)
    return items


ALERT = AlertSource("lifecycle.offboard_lock", "Offboard quá giờ khoá mà chưa khoá", ESCALATION, _load)
