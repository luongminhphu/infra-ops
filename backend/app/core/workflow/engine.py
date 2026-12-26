"""Generic workflow engine.

Jobs advance step by step in the worker (``core.workflow`` scheduled task). API actions only change
state (start, confirm, complete, retry, skip, cancel) and ask the worker to run soon, so calls to
external systems never happen inside an HTTP request. Each job is advanced under a row lock
(``FOR UPDATE SKIP LOCKED``) – two workers never run the same job.
"""

from __future__ import annotations

import traceback
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import Actor, record
from app.core.connectors import dryrun
from app.core.errors import AppError, Conflict, NotFound, PermissionDenied, PersonalCredentialMissing
from app.core.logging import correlation_id_var, get_logger
from app.core.modules.registry import get_registry
from app.core.permissions import DRY_RUN_PERMISSION
from app.core.timeutil import today_vn
from app.core.workflow.checklist import check_verification, snapshot, verifies
from app.core.workflow.definitions import StepContext, StepDefinition, StepOutcome, WorkflowDefinition
from app.core.workflow.models import DryRunEffect, Job, JobAssignment, JobEvent, JobStep

log = get_logger(__name__)
PUMP_TASK_KEY = "core.workflow"
ACTIVE = ("running", "waiting")
PUMPED = (*ACTIVE, "failed")
FINISHED_STEP = ("done", "skipped")
DRY_TAG = "[CHẠY THỬ] "
DRY_MAX_WAITS = 3  # a dry-run step that still "waits" after this many runs cannot be simulated


def now() -> datetime:
    return datetime.now(UTC)


def workflow_or_404(key: str) -> tuple[str, WorkflowDefinition]:
    found = get_registry().workflow(key)
    if found is None:
        raise NotFound("Quy trình không tồn tại hoặc module đang tắt.")
    return found


def step_def(wf: WorkflowDefinition, key: str) -> StepDefinition:
    for s in wf.steps:
        if s.key == key:
            return s
    raise NotFound(f"Bước {key} không còn trong quy trình.")


def event(
    session: AsyncSession,
    job: Job,
    message: str,
    *,
    step: str | None = None,
    level: str = "info",
    actor: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    if job.dry_run:
        message = DRY_TAG + message
    session.add(
        JobEvent(job_id=job.id, step_key=step, level=level, message=message[:4000], actor=actor, data=data)
    )


def _lbl(job: Job, text: str) -> str:
    return DRY_TAG + text if job.dry_run else text


async def _call_step(
    session: AsyncSession,
    job: Job,
    step_key: str,
    fn: Callable[[StepContext], Awaitable[Any]],
    ctx: StepContext,
    *,
    persist: bool = True,
) -> Any:
    """The only way the engine calls step code. A dry-run job runs it inside its recorder: earlier effects are
    loaded (read-your-writes), new ones are saved in the caller's transaction (even when ``fn`` raises) unless
    ``persist`` is False (preview). The caller holds the job row lock, so seq cannot collide."""
    if not job.dry_run:
        return await fn(ctx)
    rows = await session.scalars(
        select(DryRunEffect).where(DryRunEffect.job_id == job.id).order_by(DryRunEffect.seq)
    )
    rec = dryrun.DryRunRecorder(
        job.id,
        [
            dryrun.Effect(
                r.seq, r.step_key, r.system, r.op, r.target, r.payload, r.response, r.assumption, r.note
            )
            for r in rows
        ],
    )
    rec.current_step = step_key
    try:
        with dryrun.use(rec):
            return await fn(ctx)
    finally:
        if persist:
            for e in rec.new_effects():
                session.add(
                    DryRunEffect(
                        job_id=job.id,
                        seq=e.seq,
                        step_key=e.step_key,
                        system=e.system,
                        op=e.op,
                        target=e.target,
                        payload=e.payload,
                        response=e.response,
                        assumption=e.assumption,
                        note=e.note,
                    )
                )


def _auto_verify(session: AsyncSession, job: Job, step: JobStep) -> None:
    """Dry run: tick the step's checklist itself; nobody is asked for evidence."""
    step.status = "done"
    step.checklist = [{**i, "checked": True} for i in step.checklist or []]
    step.verified_by = "chạy thử"
    step.verified_at = now()
    event(session, job, f"Tự xác minh “{step.title}”.", step=step.key)


def outputs_of(job: Job) -> dict[str, dict[str, Any]]:
    return {s.key: s.output or {} for s in job.steps}


# ------------------------------------------------------------------ creation
async def create_job(
    session: AsyncSession,
    actor: Actor,
    workflow_key: str,
    *,
    params: dict[str, Any],
    subject_key: str,
    subject_label: str,
    external_ref: str | None,
    idempotency_key: str | None = None,
    dry_run: bool | None = None,
) -> tuple[Job, bool]:
    """Create a draft job, or return the existing one for the same idempotency key (default: always new).
    Created inside a dry-run step (recorder active) the job is a dry run too, keyed under the parent job."""
    rec = dryrun.active()
    if dry_run is None:
        dry_run = rec is not None
    if rec is not None and not dry_run:
        raise AppError("Chạy thử không được tạo Job thật.", code="dry_run_real_job")
    module_id, wf = workflow_or_404(workflow_key)
    if dry_run and not wf.dry_run_supported:
        raise AppError(f"Quy trình “{wf.title}” chưa hỗ trợ chạy thử.", code="dry_run_unsupported_workflow")
    if idempotency_key is None:
        idempotency_key = f"{workflow_key}:{uuid4()}"
    if dry_run:  # never share a key with a real job (a dry run outside a recorder gets a private one)
        idempotency_key = f"dryrun:{rec.job_id if rec else uuid4()}:{idempotency_key}"
    existing = await session.scalar(
        select(Job).where(Job.idempotency_key == idempotency_key).execution_options(include_dry_run=True)
    )
    if existing is not None:
        if existing.dry_run != dry_run:
            raise Conflict("Khoá idempotency đã dùng cho Job khác loại.", code="dry_run_conflict")
        return existing, False
    job = Job(
        workflow_key=wf.key,
        module_id=module_id,
        status="draft",
        subject_key=subject_key,
        subject_label=subject_label[:256],
        external_ref=external_ref,
        idempotency_key=idempotency_key,
        dry_run=dry_run,
        params=params,
        created_by=actor.upn or "system",
        steps=[],
        evidence=[],
        assignments=[],
    )
    seq = 0
    for s in wf.steps:
        if s.when(params):
            seq += 1
            job.steps.append(
                JobStep(
                    seq=seq,
                    key=s.key,
                    title=s.title,
                    kind=s.kind,
                    status="pending",
                    requires_confirm=s.confirm,
                    output={},
                )
            )
    session.add(job)
    await session.flush()
    event(session, job, "Đã tạo Job ở trạng thái nháp.", actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=module_id,
        action="workflow.job_created",
        target_type="job",
        target_id=str(job.id),
        target_label=f"{DRY_TAG}{wf.title} – {subject_label}" if dry_run else f"{wf.title} – {subject_label}",
        after={"workflow": wf.key, "subject": subject_key, "external_ref": external_ref},
    )
    return job, True


async def get_job(
    session: AsyncSession, job_id: Any, *, for_update: bool = False, include_dry_run: bool = False
) -> Job:
    """Fail closed: a dry-run job is NotFound unless the caller opts in (it must then check the permission).
    Caveat: the loader criteria only filters SQL. A dry-run job already in this session's identity map (created
    or loaded with include_dry_run in the same session) is returned as is, so open it in a fresh session."""
    # populate_existing: a locked re-read must not keep stale attributes from the identity map.
    job = await session.get(
        Job,
        job_id,
        with_for_update=for_update,
        populate_existing=for_update,
        execution_options={"include_dry_run": include_dry_run},
    )
    if job is None:
        raise NotFound("Không tìm thấy Job.")
    return job


async def get_job_for(
    session: AsyncSession, user_permissions: set[str], job_id: Any, *, for_update: bool = False
) -> Job:
    """get_job for endpoints that also serve dry-run jobs: they are visible only with ``core.workflow.dry_run``."""
    return await get_job(
        session, job_id, for_update=for_update, include_dry_run=DRY_RUN_PERMISSION in user_permissions
    )


def job_label(job: Job, text: str) -> str:
    """Audit target_label for a job: tagged when it is a dry run."""
    return _lbl(job, text)


def need(user_perms: set[str], code: str) -> None:
    if code not in user_perms:
        raise PermissionDenied("Bạn không có quyền thực hiện thao tác này.", details={"missing": [code]})


def check_version(job: Job, version: int | None) -> None:
    if version is not None and version != job.version:
        raise Conflict(
            "Job vừa được cập nhật bởi người khác hoặc bởi hệ thống. Tải lại trang.", code="stale_version"
        )


def touch(job: Job) -> None:
    job.version += 1


# ------------------------------------------------------------------ user actions
async def start_job(session: AsyncSession, actor: Actor, job: Job, scheduled_for: date | None) -> Job:
    if job.status not in ("draft", "scheduled"):
        raise Conflict("Job đã được bắt đầu.", code="already_started")
    _, wf = workflow_or_404(job.workflow_key)
    if wf.verify_steps:
        await snapshot(session, job, wf)
    job.started_by = actor.upn
    if scheduled_for and scheduled_for > today_vn() and not job.dry_run:  # a dry run starts right away
        job.status = "scheduled"
        job.scheduled_for = scheduled_for
        msg = f"Đã lên lịch chạy ngày {scheduled_for:%d/%m/%Y}."
    else:
        job.status = "running"
        job.started_at = now()
        job.scheduled_for = None
        msg = "Đã bắt đầu Job."
    touch(job)
    event(session, job, msg, actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.job_started",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, job.subject_label),
        after={
            "status": job.status,
            "scheduled_for": job.scheduled_for.isoformat() if job.scheduled_for else None,
        },
    )
    return job


def _find_step(job: Job, key: str) -> JobStep:
    for s in job.steps:
        if s.key == key:
            return s
    raise NotFound("Không tìm thấy bước.")


def _resume(job: Job) -> None:
    if job.status in ("waiting", "failed"):
        job.status = "running"


async def confirm_step(session: AsyncSession, actor: Actor, job: Job, key: str, typed: str) -> JobStep:
    step = _find_step(job, key)
    if not step.requires_confirm:
        raise AppError("Bước này không cần xác nhận.", code="no_confirm")
    if typed.strip() != job.subject_key:
        raise AppError("Mã xác nhận không khớp.", code="confirm_mismatch")
    if step.status in FINISHED_STEP:
        raise Conflict("Bước đã hoàn tất.", code="step_finished")
    step.confirmed_by = actor.upn
    step.confirmed_at = now()
    step.next_run_at = now()
    step.waiting_since = None  # the wait timeout must not count the time spent waiting for this confirmation
    if step.status == "waiting":
        step.status = "pending"
    _resume(job)
    touch(job)
    event(session, job, f"Đã xác nhận chạy bước “{step.title}”.", step=key, actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.step_confirmed",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, f"{job.subject_label} – {step.title}"),
    )
    return step


async def complete_manual(
    session: AsyncSession, actor: Actor, job: Job, key: str, data: dict[str, Any]
) -> JobStep:
    _, wf = workflow_or_404(job.workflow_key)
    step = _find_step(job, key)
    definition = step_def(wf, key)
    if step.kind != "manual":
        raise AppError("Bước tự động không xác nhận thủ công được.", code="not_manual")
    if step.status in FINISHED_STEP:
        raise Conflict("Bước đã hoàn tất.", code="step_finished")
    defs = _defs(wf)
    _check_active(job, step, defs)
    if not ready(job.steps, step, defs):
        raise Conflict("Hoàn tất các bước trước đó trước.", code="earlier_steps_open")
    ctx = StepContext(session=session, job=job, step=step, actor=actor, outputs=outputs_of(job), input=data)
    try:
        outcome = (
            await _call_step(session, job, key, definition.run, ctx)
            if definition.run
            else StepOutcome("done", "Đã xác nhận.")
        )
    except (
        AppError
    ) as exc:  # dry run: effects of this unfinished attempt are dropped with the request (intended)
        raise AppError(exc.message, code="manual_incomplete", details=exc.details) from exc
    if outcome.status != "done":
        raise AppError(outcome.message or "Chưa hoàn tất được bước này.", code="manual_incomplete")
    _apply(step, outcome, actor.upn)
    if verifies(job) and not job.dry_run:
        step.status = "verify"
    _resume(job)
    touch(job)
    event(session, job, outcome.message or f"Đã hoàn tất “{step.title}”.", step=key, actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.step_completed",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, f"{job.subject_label} – {step.title}"),
        after=outcome.output or None,
    )
    if verifies(job) and job.dry_run:
        _auto_verify(session, job, step)
    return step


async def set_assignee(
    session: AsyncSession,
    job: Job,
    *,
    user_id: Any,
    name: str,
    actor: str,
    source: str,
    reason: str = "",
) -> bool:
    """Record who is responsible now. No-op when unchanged. Returns whether it changed."""
    if job.assignee_name == name and job.assignee_user_id == user_id:
        return False
    before = job.assignee_name
    job.assignments.append(
        JobAssignment(
            from_name=before,
            to_name=name[:256],
            to_user_id=user_id,
            step_key=job.current_step if job.status not in ("draft", "scheduled") else None,
            source=source,
            actor=actor[:320],
            reason=reason[:500],
        )
    )
    job.assignee_user_id, job.assignee_name = user_id, name[:256]
    touch(job)
    via = "trên SDP" if source == "sdp" else "trong infra-ops"
    event(
        session,
        job,
        f"Giao cho {name}"
        if before is None
        else f"Chuyển từ {before} sang {name} ({via})" + (f": {reason}" if reason else ""),
        actor=actor,
    )
    await record(
        session,
        actor=Actor(None, actor),
        module_id=job.module_id,
        action="workflow.job_assigned",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, job.subject_label),
        before={"assignee": before},
        after={"assignee": name, "source": source},
        message=reason or None,
    )
    await session.flush()
    return True


async def verify_step(
    session: AsyncSession, actor: Actor, job: Job, key: str, ok: bool, checked: list[str], note: str
) -> JobStep:
    """Operator check of a performed step: confirm (checklist + evidence) or reject (step fails)."""
    step = _find_step(job, key)
    if step.status != "verify":
        raise Conflict("Bước không ở trạng thái chờ kiểm tra.", code="not_verifying")
    _check_active(job, step, _defs_of(job))
    note = note.strip()
    label = f"{job.subject_label} – {step.title}"
    if not ok:
        if len(note) < 3:
            raise AppError("Ghi rõ vì sao kiểm tra không đạt.", code="reason_required")
        step.status = "failed"
        step.message = f"Kiểm tra không đạt: {note}"[:1000]
        job.status = "failed"
        touch(job)
        event(
            session,
            job,
            f"Kiểm tra “{step.title}” không đạt: {note}",
            step=key,
            level="error",
            actor=actor.upn,
        )
        await record(
            session,
            actor=actor,
            module_id=job.module_id,
            action="workflow.step_rejected",
            result="failure",
            target_type="job",
            target_id=str(job.id),
            target_label=_lbl(job, label),
            message=note[:1000],
        )
        return step
    step.checklist = check_verification(job, step, checked)
    step.status = "done"
    step.verified_by = actor.upn
    step.verified_at = now()
    step.verify_note = note[:1000] or None
    _resume(job)
    touch(job)
    event(session, job, f"Đã kiểm tra và xác nhận “{step.title}”.", step=key, actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.step_verified",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, label),
        after={
            "checked": [i["text"] for i in step.checklist],
            "evidence": [e.filename or e.url or e.kind for e in job.evidence if e.step_key == key],
            "note": note or None,
        },
    )
    return step


async def retry_step(session: AsyncSession, actor: Actor, job: Job, key: str) -> JobStep:
    step = _find_step(job, key)
    if step.status != "failed":
        raise Conflict("Chỉ chạy lại bước đang lỗi.", code="not_failed")
    step.status = "pending"
    if job.dry_run:
        step.attempts = 0  # the waiting limit counts per retry, not cumulatively
    step.next_run_at = now()
    step.waiting_since = None
    _resume(job)
    touch(job)
    event(session, job, f"Chạy lại bước “{step.title}”.", step=key, actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.step_retried",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, f"{job.subject_label} – {step.title}"),
    )
    return step


async def reprepare_step(session: AsyncSession, actor: Actor, job: Job, key: str) -> JobStep:
    """Re-run `prepare` of a manual step that is waiting (e.g. a blocked plan): the worker does it, not the request."""
    step = _find_step(job, key)
    _, wf = workflow_or_404(job.workflow_key)
    if step.kind != "manual" or step.status != "waiting" or step_def(wf, key).prepare is None:
        raise Conflict("Chỉ chuẩn bị lại bước thủ công đang chờ có dữ liệu chuẩn bị.", code="not_preparable")
    _check_active(job, step, _defs(wf))
    step.status = "pending"  # advance() prepares a manual step that is not "waiting"
    step.waiting_since = None
    _resume(job)
    touch(job)
    event(session, job, f"Chuẩn bị lại bước “{step.title}”.", step=key, actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.step_reprepared",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, f"{job.subject_label} – {step.title}"),
    )
    return step


async def skip_step(session: AsyncSession, actor: Actor, job: Job, key: str, reason: str) -> JobStep:
    _, wf = workflow_or_404(job.workflow_key)
    step = _find_step(job, key)
    if not step_def(wf, key).skippable:
        raise AppError("Bước này không được bỏ qua.", code="not_skippable")
    if step.status in FINISHED_STEP:
        raise Conflict("Bước đã hoàn tất.", code="step_finished")
    if step.status == "verify":
        raise Conflict(
            "Bước đã thực hiện, đang chờ kiểm tra – hãy xác nhận hoặc báo không đạt.", code="step_verifying"
        )
    step.status = "skipped"
    step.finished_at = now()
    step.actor = actor.upn
    step.message = f"Bỏ qua: {reason}"
    _resume(job)
    touch(job)
    event(session, job, f"Bỏ qua bước “{step.title}”: {reason}", step=key, level="warn", actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.step_skipped",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, f"{job.subject_label} – {step.title}"),
        after={"reason": reason},
    )
    return step


async def cancel_job(session: AsyncSession, actor: Actor, job: Job, reason: str) -> Job:
    if job.status in ("completed", "cancelled"):
        raise Conflict("Job đã kết thúc.", code="job_finished")
    before = job.status
    job.status = "cancelled"
    job.closed_at = now()
    job.close_reason = reason[:500]
    touch(job)
    event(session, job, f"Đã huỷ Job: {reason}", level="warn", actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.job_cancelled",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, job.subject_label),
        before={"status": before},
        after={"reason": reason},
    )
    return job


def steps_with_work(job: Job) -> list[str]:
    """Titles of steps that wrote to an external system or that a person finished by hand."""
    _, wf = workflow_or_404(job.workflow_key)
    defs = {d.key: d for d in wf.steps}

    def did_work(s: JobStep) -> bool:
        d = defs.get(s.key)
        return bool(s.before_state) or (
            s.status in ("done", "verify") and d is not None and (bool(d.writes) or d.kind == "manual")
        )

    return [s.title for s in job.steps if did_work(s)]


async def reopen_job(session: AsyncSession, actor: Actor, job: Job, reason: str) -> Job:
    """Bring a cancelled job back to draft when none of its steps did anything (no step finished, none wrote to
    an external system): the case is handed back as not done. Anything else must be redone as a new job."""
    if job.dry_run:
        raise Conflict("Không mở lại Job chạy thử; tạo lần chạy thử mới.", code="dry_run_reopen")
    if job.status != "cancelled":
        raise Conflict("Chỉ mở lại được Job đã huỷ.", code="not_cancelled")
    touched = steps_with_work(job)
    if touched:
        raise Conflict(
            "Job đã có bước thực hiện (" + ", ".join(touched) + ") nên không mở lại được – tạo Job mới.",
            code="job_has_work",
        )
    for s in job.steps:
        s.status, s.message, s.output, s.attempts = "pending", "", {}, 0
        s.next_run_at = s.waiting_since = s.started_at = s.finished_at = None
        s.actor = s.confirmed_by = s.confirmed_at = None
        s.verified_by = s.verified_at = s.verify_note = None
    job.status = "draft"
    job.current_step = None
    job.started_at = job.closed_at = job.close_reason = job.scheduled_for = None
    job.started_by = None
    touch(job)
    event(session, job, f"Đã mở lại Job (về bản nháp): {reason}", actor=actor.upn)
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.job_reopened",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, job.subject_label),
        before={"status": "cancelled"},
        after={"status": "draft", "reason": reason},
    )
    return job


async def override_close(session: AsyncSession, actor: Actor, job: Job, reason: str) -> Job:
    """Admin: close a job although required steps (e.g. signed record) are missing."""
    if job.status in ("completed", "cancelled"):
        raise Conflict("Job đã kết thúc.", code="job_finished")
    before = job.status
    open_steps = [s.title for s in job.steps if s.status not in FINISHED_STEP]
    job.status = "completed"
    job.closed_at = now()
    job.close_reason = f"Đóng bắt buộc: {reason}"[:500]
    touch(job)
    event(
        session,
        job,
        f"Đóng Job bắt buộc: {reason}. Bước chưa xong: {', '.join(open_steps) or 'không'}",
        level="warn",
        actor=actor.upn,
    )
    await record(
        session,
        actor=actor,
        module_id=job.module_id,
        action="workflow.job_override_closed",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, job.subject_label),
        before={"status": before, "open_steps": open_steps},
        after={"reason": reason},
    )
    return job


async def preview(session: AsyncSession, actor: Actor, job: Job) -> list[dict[str, Any]]:
    """Dry run: what every remaining step would do. Read-only."""
    _, wf = workflow_or_404(job.workflow_key)
    out = []
    outputs = outputs_of(job)
    for step in job.steps:
        d = step_def(wf, step.key)
        lines: list[str] = []
        error = None
        if step.status in FINISHED_STEP:
            lines = [step.message or "Đã hoàn tất."]
        elif d.preview is not None:
            try:
                lines = await _call_step(
                    session,
                    job,
                    step.key,
                    d.preview,
                    StepContext(session=session, job=job, step=step, actor=actor, outputs=outputs),
                    persist=False,
                )
            except AppError as exc:
                error = exc.message
            except Exception as exc:  # preview must never break the page
                log.warning("workflow_preview_failed", step=step.key, error=str(exc))
                error = f"Không xem trước được: {type(exc).__name__}"
        else:
            lines = [d.description] if d.description else []
        out.append(
            {
                "key": step.key,
                "title": step.title,
                "status": step.status,
                "writes": list(d.writes),
                "lines": lines,
                "error": error,
            }
        )
    return out


# ------------------------------------------------------------------ worker
def _apply(step: JobStep, outcome: StepOutcome, actor: str | None) -> None:
    step.message = outcome.message
    if outcome.output:
        step.output = {**(step.output or {}), **outcome.output}
    _merge_before(step, outcome.before_state)
    if outcome.status in ("done", "skipped"):
        step.status = outcome.status
        step.finished_at = now()
        step.actor = actor
        step.next_run_at = None
        step.waiting_since = None


def _merge_before(step: JobStep, before: dict[str, Any] | None) -> None:
    """Keep the first-seen state across retries: existing keys win, nested dicts merged one level deep."""
    if before is None:
        return
    old = step.before_state or {}
    merged = {**before, **old}
    for k, v in before.items():
        if isinstance(v, dict) and isinstance(old.get(k), dict):
            merged[k] = {**v, **old[k]}
    step.before_state = merged


def _defs(wf: WorkflowDefinition) -> dict[str, StepDefinition]:
    return {d.key: d for d in wf.steps}


def _defs_of(job: Any) -> dict[str, StepDefinition]:
    """Step definitions of a job's workflow; empty when the module is off (every step then waits in order)."""
    found = get_registry().workflow(job.workflow_key)
    return _defs(found[1]) if found else {}


def ready(job_steps: Iterable[Any], step: Any, wf_defs: dict[str, StepDefinition]) -> bool:
    """Whether everything ``step`` waits for is finished (see ``StepDefinition.after``)."""
    definition = wf_defs.get(step.key)
    after = definition.after if definition else None
    return all(
        s.status in FINISHED_STEP
        for s in job_steps
        if (s.seq < step.seq if after is None else s.key in after)
    )


def _check_active(job: Job, step: JobStep, defs: dict[str, StepDefinition]) -> None:
    """A failed job still takes work on steps that do not depend on the failed one."""
    if job.status in ACTIVE:
        return
    if (
        job.status == "failed"
        and ready(job.steps, step, defs)
        and any(s.status == "failed" and s is not step for s in job.steps)
    ):
        return
    raise Conflict("Job chưa chạy hoặc đã kết thúc.", code="job_not_active")


def _error_ref() -> str:
    """Short reference shown to users; the same value is written to the log line."""
    return correlation_id_var.get() or uuid4().hex[:8]


async def _fail(
    session: AsyncSession, job: Job, step: JobStep, outcome: StepOutcome, worker_actor: Actor
) -> None:
    step.status = "failed"
    step.message = outcome.message
    if outcome.output:
        step.output = {**(step.output or {}), **outcome.output}
    _merge_before(step, outcome.before_state)
    event(session, job, f"Lỗi ở bước “{step.title}”: {outcome.message}", step=step.key, level="error")
    await record(
        session,
        actor=worker_actor,
        module_id=job.module_id,
        action="workflow.step_failed",
        result="failure",
        target_type="job",
        target_id=str(job.id),
        target_label=_lbl(job, f"{job.subject_label} – {step.title}"),
        message=outcome.message[:1000],
    )


def _manual_due(step: Any) -> bool:
    """A scheduled manual wait (``run_at``) has been reached."""
    return step.status == "waiting" and step.next_run_at is not None and step.next_run_at <= now()


def _needs_person(step: Any) -> bool:
    if step.status in ("failed", "verify"):
        return True
    if step.status != "waiting":
        return False
    if step.kind == "manual":
        return step.next_run_at is None or step.next_run_at <= now()
    return step.requires_confirm and step.confirmed_at is None


async def advance(session: AsyncSession, job: Job, worker_actor: Actor) -> bool:
    """Run every step that is ready. A step that stops (manual, wait, confirmation, check, failure) only holds
    back the steps that depend on it – by default all later ones.

    True = stopped after a step that writes to an external system: commit, then call again. What was written
    outside must be on record before anything else can fail."""
    _, wf = workflow_or_404(job.workflow_key)
    defs = _defs(wf)
    wrote = False
    for step in sorted(job.steps, key=lambda s: s.seq):
        if step.status in FINISHED_STEP or not ready(job.steps, step, defs):
            continue
        if wrote:
            job.status = "running"
            return True
        job.current_step = step.key
        definition = step_def(wf, step.key)
        ctx = StepContext(session=session, job=job, step=step, actor=worker_actor, outputs=outputs_of(job))
        if step.status in ("failed", "verify"):
            continue
        if step.kind == "manual":
            if step.status != "waiting" or _manual_due(step):
                step.status = "waiting"
                step.waiting_since = now()
                step.next_run_at = None
                if definition.prepare is not None:
                    try:
                        prep = await _call_step(session, job, step.key, definition.prepare, ctx)
                        if prep.status == "failed":
                            await _fail(session, job, step, prep, worker_actor)
                            continue
                        _apply(step, StepOutcome("waiting", prep.message, prep.output), None)
                        if not job.dry_run:
                            step.next_run_at = prep.run_at
                    except AppError as exc:
                        step.message = f"Không chuẩn bị được dữ liệu: {exc.message}"
                    except Exception as exc:
                        ref = _error_ref()
                        log.warning("workflow_prepare_failed", step=step.key, ref=ref, error=str(exc))
                        step.message = (
                            f"Không chuẩn bị được dữ liệu (mã tham chiếu: {ref}). Xem nhật ký hệ thống."
                        )
                if step.next_run_at is None:  # a scheduled wait is announced once a person is needed
                    event(session, job, f"Chờ xác nhận thủ công: “{step.title}”.", step=step.key)
            continue
        if step.requires_confirm and step.confirmed_at is None:
            if step.status != "waiting":
                step.status = "waiting"
                step.waiting_since = now()
                step.message = definition.confirm_text or "Chờ xác nhận bằng Mã NV trước khi chạy."
                event(session, job, f"Chờ xác nhận trước khi chạy “{step.title}”.", step=step.key)
            continue
        if step.next_run_at and step.next_run_at > now() and not job.dry_run:
            continue
        # Run the automatic step.
        step.status = "in_progress"
        step.attempts += 1
        step.started_at = step.started_at or now()
        wrote = bool(definition.writes) and not job.dry_run
        await session.flush()
        try:
            assert definition.run is not None
            outcome = await _call_step(session, job, step.key, definition.run, ctx)
        except PersonalCredentialMissing as exc:
            # Not a failure: the responsible person enters their own key, the step runs on its next check.
            outcome = StepOutcome("waiting", exc.message, retry_in_seconds=120)
        except AppError as exc:
            outcome = StepOutcome("failed", exc.message)
        except Exception as exc:
            ref = _error_ref()
            log.error(
                "workflow_step_crashed",
                step=step.key,
                ref=ref,
                error=str(exc),
                trace=traceback.format_exc(limit=5),
            )
            outcome = StepOutcome(
                "failed", f"Lỗi không mong đợi khi chạy bước (mã tham chiếu: {ref}). Xem nhật ký hệ thống."
            )
        if outcome.status == "waiting" and job.dry_run and step.attempts >= DRY_MAX_WAITS:
            outcome = StepOutcome(
                "failed",
                f"Khi chạy thật sẽ phải chờ: {outcome.message} (chạy thử dừng tại đây).",
                outcome.output,
                outcome.before_state,
            )
        if outcome.status == "waiting":
            _apply(step, outcome, None)
            step.status = "waiting"
            if outcome.run_at and not job.dry_run:
                # The timeout of a later, unplanned wait counts from the planned moment, not from now.
                step.next_run_at = outcome.run_at
                step.waiting_since = max(now(), outcome.run_at)
                continue
            step.waiting_since = step.waiting_since or now()
            step.next_run_at = now() + timedelta(seconds=0 if job.dry_run else outcome.retry_in_seconds)
            timeout = definition.wait_timeout_seconds
            if timeout and step.waiting_since + timedelta(seconds=timeout) < now():
                step.status = "failed"
                step.message = f"Quá thời gian chờ. {outcome.message}"
                event(session, job, f"Bước “{step.title}” quá thời gian chờ.", step=step.key, level="error")
            continue
        if outcome.status == "failed":
            await _fail(session, job, step, outcome, worker_actor)
            continue
        _apply(step, outcome, worker_actor.upn)
        event(session, job, outcome.message or f"Hoàn tất “{step.title}”.", step=step.key)
        if definition.writes:
            await record(
                session,
                actor=worker_actor,
                module_id=job.module_id,
                action="workflow.step_executed",
                system_type=",".join(definition.writes),
                target_type="job",
                target_id=str(job.id),
                target_label=_lbl(job, f"{job.subject_label} – {step.title}"),
                before=step.before_state,  # merged first-seen state, not just the last run
                after=outcome.output or None,
                message=(f"{DRY_TAG}sẽ: " if job.dry_run else "") + outcome.message[:1000],
            )
        if verifies(job) and job.dry_run:
            _auto_verify(session, job, step)
            continue
        if verifies(job):
            step.status = "verify"
            event(session, job, f"Chờ kiểm tra và xác nhận “{step.title}”.", step=step.key)
    open_steps = sorted((s for s in job.steps if s.status not in FINISHED_STEP), key=lambda s: s.seq)
    if open_steps:
        job.status = "failed" if any(s.status == "failed" for s in open_steps) else "waiting"
        stopped = next((s for s in open_steps if ready(job.steps, s, defs)), open_steps[0])
        job.current_step = next((s for s in open_steps if _needs_person(s)), stopped).key
        return False
    job.status = "completed"
    job.current_step = None
    job.closed_at = now()
    event(session, job, "Job đã hoàn tất.")
    return False


async def pump(session: AsyncSession) -> dict[str, Any]:
    """Scheduled task: start due scheduled jobs and advance active ones (one transaction per job,
    plus one after each step that writes to an external system)."""
    rows = (
        await session.execute(
            select(Job.id, Job.status, Job.workflow_key)
            .where(
                or_(
                    Job.status.in_(PUMPED),
                    (Job.status == "scheduled") & (Job.scheduled_for <= today_vn()),
                )
            )
            # No LIMIT: jobs waiting on people never change, so a capped oldest-first page starves new ones.
            .order_by(Job.updated_at)
            .execution_options(include_dry_run=True)
        )
    ).all()
    idle = ("waiting", "failed")  # only worth locking when a step is due
    steps: dict[Any, list[Any]] = {}
    if any(r.status in idle for r in rows):
        step_rows = await session.execute(
            select(
                JobStep.job_id,
                JobStep.seq,
                JobStep.key,
                JobStep.status,
                JobStep.kind,
                JobStep.requires_confirm,
                JobStep.confirmed_at,
                JobStep.next_run_at,
            )
            .where(JobStep.job_id.in_(select(Job.id).where(Job.status.in_(idle))))
            .execution_options(include_dry_run=True)
        )
        for r in step_rows:
            steps.setdefault(r.job_id, []).append(r)
    ids = [r.id for r in rows if r.status not in idle or _has_due_work(steps.get(r.id, []), _defs_of(r))]
    advanced, candidates = 0, len(ids)
    for job_id in ids:  # grows: a job that stopped after a write goes on in a new transaction
        job = await session.scalar(
            select(Job)
            .where(Job.id == job_id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True, include_dry_run=True)
        )
        if job is None:
            continue
        # Re-check under the lock: the job may have been cancelled/reopened since the candidate read.
        if job.status not in PUMPED and not (
            job.status == "scheduled" and job.scheduled_for is not None and job.scheduled_for <= today_vn()
        ):
            await session.rollback()
            continue
        if job.status == "scheduled":
            job.status = "running"
            job.started_at = now()
            event(session, job, "Đến ngày đã lên lịch – bắt đầu Job.")
        if job.status in idle and not _has_due_work(job.steps, _defs_of(job)):
            await session.commit()
            continue
        actor = Actor(user_id=None, upn=f"worker ({job.started_by or 'system'})")
        try:
            more = await advance(session, job, actor)
            touch(job)
            await session.commit()
            if more:
                ids.append(job_id)
            else:
                advanced += 1
        except Exception:
            await session.rollback()
            log.exception("workflow_advance_failed", job_id=str(job_id))
    return {"advanced": advanced, "candidates": candidates}


def _has_due_work(steps: Iterable[Any], wf_defs: dict[str, StepDefinition]) -> bool:
    """A waiting or failed job only needs the worker when a ready step is due (or nothing is left to do)."""
    steps = list(steps)
    open_steps = [s for s in steps if s.status not in FINISHED_STEP]
    return not open_steps or any(_due(s) for s in open_steps if ready(steps, s, wf_defs))


def _due(s: Any) -> bool:
    if s.status in ("failed", "verify"):
        return False
    if s.kind == "manual":
        return s.status != "waiting" or _manual_due(s)
    if s.requires_confirm and s.confirmed_at is None:
        return s.status != "waiting"
    return s.next_run_at is None or s.next_run_at <= now() or s.status == "pending"
