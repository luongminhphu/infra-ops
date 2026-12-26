"""Onboard/offboard items for the "Việc tiếp theo" queue of the job's assignee.

An item with ``passive: True`` needs nothing from the person (e.g. an automatic step that did not run): the
queue shows it apart, never as the next thing to do. Supervisors get the actionable side ("kiểm tra worker").
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import String, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.core.connections.service import personal_key_item
from app.core.workflow.api import stalled_minutes
from app.core.workflow.engine import today_vn
from app.core.workflow.models import Job, JobStep
from app.modules.lifecycle.assignment import JOB_WORKFLOWS
from app.modules.lifecycle.escalation import open_offboards, without_job
from app.modules.lifecycle.lateness import LOCK_GRACE, effective, is_late, lock_overdue
from app.modules.lifecycle.offboard_lock import fmt_at, lock_time
from app.modules.lifecycle.settings import load as load_module_settings

OVERDUE_SHOWN = 5  # late locks / unclaimed offboards listed one by one; the rest is one line

KIND = {
    "lifecycle.onboard": "Onboard",
    "lifecycle.offboard": "Offboard",
    "lifecycle.transfer": "Thuyên chuyển",
    "lifecycle.title_change": "Đổi chức danh",
    "lifecycle.mailbox_release": "Hết hạn giữ mailbox",
    "lifecycle.asset_debt": "Thu hồi tài sản còn nợ",
}


def job_item(job: Job, today: Any) -> dict[str, Any] | None:
    """What this job needs from its assignee now, or None when it needs nothing (running, scheduled)."""
    name = f"{KIND.get(job.workflow_key, 'Job')} {job.subject_label}"
    eff = job.params.get("effective_date")
    href = f"/lifecycle/jobs/{job.id}?view=wizard"
    base = {"key": f"job:{job.id}", "kind": "job", "href": href, "due": eff}
    step = next((s for s in job.steps if s.key == job.current_step), None)
    label = f"bước {step.seq}: {step.title}" if step else ""
    if job.status == "failed" and step and step.status == "failed":
        return {
            **base,
            "priority": 0,
            "title": f"{name} – {label} bị lỗi",
            "detail": step.message or "",
            "action": "Xử lý",
        }
    if job.status in ("waiting", "failed") and step:  # a failed Job may still have other work ready
        if step.status == "verify":
            what, action = f"Kiểm tra và xác nhận {label}", "Kiểm tra"
        elif step.requires_confirm and not step.confirmed_at:
            what, action = f"Nhập lại Mã NV để chạy {label}", "Xác nhận"
        elif step.kind == "manual" and not (
            step.status == "waiting" and step.next_run_at and step.next_run_at > datetime.now(UTC)
        ):
            what, action = f"Thực hiện {label}", "Thực hiện"
        else:
            return None  # waiting on a timer / external system / a scheduled lock
        return {**base, "priority": 0, "title": f"{name} – {what}", "detail": "", "action": action}
    if job.status == "running":
        idle = stalled_minutes(job)
        if idle:
            return {**base, "priority": 3, "passive": True, "title": f"{name} đang chờ hệ thống ở {label}",
                    "action": "Xem", "detail": "Bước tự động chưa chạy. Bạn không cần làm gì – Supervisor được báo để xử lý."}  # fmt: skip
        return None
    if job.status == "draft":
        soon = bool(eff) and str(eff) <= str(today + timedelta(days=3))
        return {**base, "priority": 1 if soon else 2, "title": f"Chuẩn bị {name}", "action": "Chuẩn bị",
                "detail": "Xác nhận thông tin, user SDP và thiết bị rồi bắt đầu."}  # fmt: skip
    return None


async def load(session: AsyncSession, user: Any) -> list[dict[str, Any]]:
    jobs = (
        await session.scalars(
            select(Job)
            .where(
                Job.assignee_user_id == user.id,
                Job.workflow_key.in_(JOB_WORKFLOWS),
                Job.status.not_in(["completed", "cancelled"]),
            )
            .options(raiseload(Job.evidence), raiseload(Job.assignments))
        )
    ).all()
    today = today_vn()
    items = [i for j in jobs if (i := job_item(j, today))]
    # Unassigned Jobs, except those a hand-over is already on its way for.
    pending = select(Job.external_ref).where(
        Job.workflow_key == "lifecycle.assign", Job.status.notin_(["completed", "cancelled", "failed"])
    )
    if user.has("lifecycle.job.execute"):  # Job steps read/write SDP with the person's own key
        s = await load_module_settings(session)
        if key := await personal_key_item(session, user.id, "sdp", s.sdp_profile_id):
            items.append(key)
        # Unassigned open Jobs (visible to everyone, see check_job_scope): without this the queue claims "nothing to do".
        n = await session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.workflow_key.in_(JOB_WORKFLOWS),
                Job.status.not_in(["completed", "cancelled"]),
                Job.assignee_user_id.is_(None),
                or_(Job.assignee_name.is_(None), Job.assignee_name == ""),
                Job.id.cast(String).not_in(pending),
            )
        )
        if n:
            items.append(
                {
                    "key": "jobs:unclaimed",
                    "kind": "notice",
                    "priority": 4,
                    "title": "Có Job đang chờ nhận",
                    "detail": f"{n} Job onboard/offboard/thuyên chuyển chưa có người phụ trách",
                    "due": None,
                    "href": "/",
                    "action": "Xem hàng đợi",
                }
            )
    # Whoever coordinates jobs gets the stalled ones (anyone's) as work: the worker needs checking.
    if user.has("lifecycle.job.assign"):
        running = (
            await session.scalars(
                select(Job)
                .where(Job.workflow_key.in_(JOB_WORKFLOWS), Job.status == "running")
                .options(
                    raiseload(Job.steps), raiseload(Job.evidence), raiseload(Job.assignments)
                )  # only status / updated_at are read
            )
        ).all()
        offboards = await open_offboards(session)
        now = datetime.now(UTC)
        s = await load_module_settings(session)
        overdue = [j for j in offboards if lock_overdue(j, now)]
        overdue.sort(key=lambda j: str(j.params.get("effective_date") or ""), reverse=True)
        for j in overdue[:OVERDUE_SHOWN]:  # newest first: old leftovers must not bury today's leaver
            at = lock_time(j.params)
            items.append(
                {
                    "key": f"job:{j.id}:lock_overdue",
                    "kind": "job",
                    "priority": 0,
                    "title": f"Quá giờ khoá mà chưa khoá: Offboard {j.subject_label}",
                    "detail": f"Giờ khoá {fmt_at(at)}. Xác nhận bằng Mã NV, khoá thủ công hoặc xử lý bước đang lỗi."
                    if at
                    else "",
                    "due": j.params.get("effective_date"),
                    "href": f"/lifecycle/jobs/{j.id}",
                    "action": "Xử lý",
                }
            )
        if len(overdue) > OVERDUE_SHOWN:
            items.append(
                {
                    "key": "jobs:lock_overdue",
                    "kind": "job",
                    "priority": 0,
                    "title": f"{len(overdue) - OVERDUE_SHOWN} Offboard khác quá giờ khoá mà chưa khoá",
                    "detail": "Xác nhận bằng Mã NV, khoá thủ công hoặc xử lý bước đang lỗi.",
                    "due": None,
                    "href": "/lifecycle/jobs?status=open&workflow=lifecycle.offboard",
                    "action": "Xử lý",
                }
            )
        orphans = await without_job(session, s, now, LOCK_GRACE)
        for r in orphans[:OVERDUE_SHOWN]:  # one line each: the digest only repeats what is new
            items.append(
                {
                    "key": f"offboard:{r.id}:no_job",
                    "kind": "job",
                    "priority": 0,
                    "title": f"Quá giờ khoá mà không có Job: Offboard {r.full_name or r.employee_id or 'chưa rõ tên'}",
                    "detail": f"Request #{r.display_id or r.id}. Kiểm tra tài khoản đã khoá chưa rồi tạo Job.",
                    "due": r.effective_date.isoformat() if r.effective_date else None,
                    "href": "/lifecycle/requests",
                    "action": "Kiểm tra",
                }
            )
        if len(orphans) > OVERDUE_SHOWN:
            items.append(
                {
                    "key": "offboards:no_job",
                    "kind": "job",
                    "priority": 0,
                    "title": f"{len(orphans) - OVERDUE_SHOWN} Offboard khác quá giờ khoá mà không có Job",
                    "detail": "Kiểm tra tài khoản đã khoá chưa rồi tạo Job.",
                    "due": None,
                    "href": "/lifecycle/requests",
                    "action": "Kiểm tra",
                }
            )
        claiming = set(await session.scalars(pending))
        late = {j.id for j in overdue}
        limit = today + timedelta(days=s.escalate_unclaimed_days)
        unclaimed = [
            (eff, j)
            for j in offboards
            if j.assignee_user_id is None
            and not j.assignee_name
            and j.id not in late
            and str(j.id) not in claiming
            and (eff := effective(j)) is not None
            and eff <= limit
        ]
        unclaimed.sort(key=lambda x: x[0], reverse=True)
        for eff, j in unclaimed[:OVERDUE_SHOWN]:
            items.append(
                {
                    "key": f"job:{j.id}:unclaimed",
                    "kind": "job",
                    "priority": 1,
                    "title": f"Chưa ai nhận: Offboard {j.subject_label}",
                    "detail": f"Giờ khoá {fmt_at(at)}. Giao cho một Operator."
                    if (at := lock_time(j.params, eff))
                    else "",
                    "due": eff.isoformat(),
                    "href": f"/lifecycle/jobs/{j.id}",
                    "action": "Giao việc",
                }
            )
        if len(unclaimed) > OVERDUE_SHOWN:
            items.append(
                {
                    "key": "jobs:unclaimed_offboard",
                    "kind": "job",
                    "priority": 1,
                    "title": "Còn Offboard khác sắp tới ngày mà chưa ai nhận",
                    "detail": f"{len(unclaimed) - OVERDUE_SHOWN} Job.",
                    "due": None,
                    "href": "/lifecycle/jobs?status=open&workflow=lifecycle.offboard",
                    "action": "Giao việc",
                }
            )
        waiting = await session.scalars(
            select(Job)
            .where(Job.workflow_key.in_(JOB_WORKFLOWS), Job.status.in_(["draft", "waiting", "failed"]))
            .options(raiseload(Job.steps), raiseload(Job.evidence), raiseload(Job.assignments))
        )
        if n_late := sum(is_late(j, s, today) for j in waiting):
            items.append(
                {
                    "key": "jobs:late",
                    "kind": "job",
                    "priority": 1,
                    "title": "Có Job quá hạn chưa xong",  # no count: the digest repeats a retitled item
                    "detail": f"{n_late} Job quá thời gian cho phép sau ngày hiệu lực.",
                    "due": None,
                    "href": "/lifecycle/jobs?status=overdue",
                    "action": "Xem Job",
                }
            )
        unreturned = select(JobStep.job_id).where(
            JobStep.key == "collect_assets",
            JobStep.status == "done",
            JobStep.output.contains({"returned": [{"condition": "not_returned"}]}),
        )
        if debts := await session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.workflow_key == "lifecycle.offboard",
                Job.status.not_in(["completed", "cancelled"]),
                ~Job.params.has_key("debt"),
                Job.id.in_(unreturned),
            )
        ):
            items.append(
                {
                    "key": "jobs:debt_approval",
                    "kind": "job",
                    "priority": 1,
                    "title": f"{debts} Offboard chờ duyệt đóng khi còn nợ tài sản",
                    "detail": "Mở Job, đặt hạn thu hồi và duyệt để Offboard được đóng.",
                    "due": None,
                    "href": "/lifecycle/jobs?status=open&workflow=lifecycle.offboard",
                    "action": "Duyệt",
                }
            )
        stalled = [j for j in running if stalled_minutes(j)]
        if stalled:
            items.append(
                {
                    "key": "jobs:stalled",
                    "kind": "job",
                    "priority": 1,
                    "title": f"{len(stalled)} Job đứng yên – kiểm tra worker",
                    "detail": "Bước tự động không chạy: xem log container worker (docker compose logs worker).",
                    "due": None,
                    "href": "/lifecycle/jobs?status=needs",
                    "action": "Kiểm tra",
                }
            )
    return items


async def summary(session: AsyncSession, user: Any) -> list[dict[str, Any]]:
    """My onboard/offboard jobs: completed in 7 days, past the effective date, due within 3 days, open."""
    week_ago = datetime.now(UTC) - timedelta(days=7)
    jobs = (
        await session.scalars(
            select(Job)
            .where(
                Job.assignee_user_id == user.id,
                Job.workflow_key.in_(JOB_WORKFLOWS),
                Job.status != "cancelled",
                or_(
                    Job.status != "completed", Job.closed_at >= week_ago
                ),  # older completed jobs are not counted
            )
            .options(raiseload(Job.evidence), raiseload(Job.assignments))
        )
    ).all()
    today = today_vn()
    soon = str(today + timedelta(days=3))
    active = [j for j in jobs if j.status != "completed"]

    def eff(j: Job) -> str:
        return str(j.params.get("effective_date") or "")

    def mine_to_do(j: Job) -> bool:
        item = job_item(j, today)
        return bool(item) and not item.get("passive")  # type: ignore[union-attr]

    done = sum(1 for j in jobs if j.status == "completed" and j.closed_at and j.closed_at >= week_ago)
    # Late = past the effective date and waiting on this person (same rule as the queue); a job stuck on an
    # automatic step is not the person's lateness.
    late = sum(1 for j in active if eff(j) and eff(j) < str(today) and mine_to_do(j))
    near = sum(1 for j in active if eff(j) and str(today) <= eff(j) <= soon)
    href = "/lifecycle/jobs?assignee=me&status="
    return [
        {"key": "jobs:done", "group": "done", "label": "Job", "count": done, "href": href + "completed"},
        {"key": "jobs:late", "group": "late", "label": "Job", "count": late, "href": href + "late"},
        {"key": "jobs:soon", "group": "soon", "label": "Job", "count": near, "href": href + "soon"},
        {"key": "jobs:open", "group": "open", "label": "Job", "count": len(active), "href": href + "open"},
    ]
