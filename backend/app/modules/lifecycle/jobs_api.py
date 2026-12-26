"""Lifecycle-specific job helpers: create a job from an RTR request, edit the draft, pick assets."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import Actor, record
from app.core.auth.deps import CurrentUser, require
from app.core.connections.models import Credential
from app.core.connections.service import open_connection, select_profile
from app.core.connectors.base import Purpose
from app.core.connectors.biostar import BioStarClient
from app.core.db import get_session
from app.core.errors import AppError, Conflict, NotFound, PermissionDenied, PersonalCredentialMissing
from app.core.permissions import DRY_RUN_PERMISSION
from app.core.scheduler.service import request_run
from app.core.timeutil import TZ, today_vn
from app.core.workflow import engine
from app.core.workflow.api import check_job_scope, job_out
from app.core.workflow.models import Job
from app.modules.lifecycle.assignment import ASSIGN, JOB_WORKFLOWS, assign_from_request, assignment_params
from app.modules.lifecycle.models import LifecycleRequest, ReconRow, Snapshot
from app.modules.lifecycle.offboard_lock import LOCK_STEPS, default_lock_time, lock_time
from app.modules.lifecycle.parsing import fold, split_person
from app.modules.lifecycle.queries import latest_run
from app.modules.lifecycle.settings import FIELD_TITLES, MODULE_ID, main_biostar, offboard_biostars
from app.modules.lifecycle.settings import load as load_module_settings
from app.modules.lifecycle.site_scope import in_stock_scope
from app.modules.lifecycle.workflows import ASSET_DEBT_KEY, OFFBOARD, WORKFLOW_BY_KIND

router = APIRouter(tags=["lifecycle-jobs"])
view = require("lifecycle.job.view")
execute = require("lifecycle.job.execute")


async def _sdp_user_guess(session: AsyncSession, employee_id: str) -> tuple[str | None, str | None]:
    run = await latest_run(session)
    if run is None:
        return None, None
    row = await session.scalar(
        select(ReconRow).where(ReconRow.run_id == run.id, ReconRow.employee_id == employee_id)
    )
    ids = (row.data.get("sdp_user_ids") if row else None) or []
    if len(ids) != 1:
        return None, None
    snap = await session.scalar(
        select(Snapshot).where(
            Snapshot.run_id == run.id, Snapshot.system == "sdp_user", Snapshot.external_id == ids[0]
        )
    )
    return ids[0], (snap.data.get("name") if snap else None)


def job_params(req: LifecycleRequest) -> dict[str, Any]:
    f = req.fields or {}
    dept, unit = f.get("department") or "", f.get("unit")
    params = {
        "kind": req.kind,
        "request_id": req.id,
        "request_display_id": req.display_id,
        "effective_date": req.effective_date.isoformat() if req.effective_date else None,
        "employee": {
            "id": req.employee_id,
            "full_name": req.full_name or "",
            "department": f"{dept} – {unit}" if dept and unit else dept,
            "job_title": f.get("job_title") or "",
            "work_location": f.get("work_location") or "",
            "manager_employee_id": split_person(f.get("manager"))[1],
            "phone": f.get("phone") or "",
            "division": f.get("division") or "",
            "department_only": dept,
            "unit": unit or "",
        },
        "options": {"mailbox_handover": False},
        "assets": [],
        "sdp_user_id": None,
        "sdp_user_name": None,
    }
    if req.kind == "transfer":
        # An absent key means "unchanged": nothing empty is ever written.
        emp = params["employee"]
        params["employee"] = {k: v for k, v in emp.items() if v or k in ("id", "full_name")}
        old = {k: v for k, v in (f.get("old") or {}).items() if v}
        employee_old = dict(old)
        if mid := split_person(old.get("manager"))[1]:
            employee_old["manager_employee_id"] = mid
        params["employee_old"] = employee_old
        params["sources"] = {
            **{k: "request" for k in FIELD_TITLES if f.get(k) and k not in ("change_type", "effective_date")},
            **{f"old.{k}": "request_old" for k in old},
        }
    return params


# Workflow `writes` label -> connection system_type (the systems a dry run still has to READ from).
# Limit: the systems are inferred from the labels in `writes`; a step that reads a system it does not list
# there is not pre-checked (it fails at run time instead).
_WRITES_SYSTEM = {
    "sdp": "sdp",
    "biostar": "biostar",
    "ad": "active_directory",
    "exchange": "exchange",
    "m365": "msgraph",
}
_SYSTEM_LABEL = {
    "sdp": "ServiceDesk Plus",
    "biostar": "BioStar",
    "active_directory": "Active Directory",
    "exchange": "Exchange",
    "msgraph": "Microsoft 365 (Graph)",
}


async def _dry_run_preflight(session: AsyncSession, settings: Any, wf: Any, params: dict[str, Any]) -> None:
    """A dry run reads with the shared Read credential: every system the steps will touch must have one.
    The profile choice is `select_profile`, the same as `open_connection`.
    Only checks that the credential exists (never decrypts it)."""
    systems = {"sdp"} | {_WRITES_SYSTEM[w] for s in wf.steps if s.when(params) for w in s.writes}
    chosen = {
        "sdp": settings.sdp_profile_id,
        "exchange": settings.exchange_profile_id,
        "active_directory": settings.ad_profile_id,
        "msgraph": settings.graph_profile_id,
    }
    missing: list[str] = []
    for system in sorted(systems):
        if system != "biostar":
            targets = [{"profile_id": chosen[system]}]
        else:  # an offboard also locks the extra BioStar systems
            targets = (
                offboard_biostars(settings) if params.get("kind") == "offboard" else [main_biostar(settings)]
            )
        for which in targets:
            profile = await select_profile(session, system, **which)
            label = _SYSTEM_LABEL[system]
            if profile is None:
                missing.append(f"Chưa cấu hình kết nối {label}")
            elif not profile.enabled:
                missing.append(f"Kết nối {profile.name} ({label}) đang tắt")
            elif not await session.scalar(
                select(Credential.id).where(
                    Credential.profile_id == profile.id, Credential.purpose == Purpose.READ.value
                )
            ):
                missing.append(f"Kết nối {profile.name} ({label}) chưa có credential Read")
    if missing:
        raise AppError(
            "Chưa chạy thử được: " + "; ".join(missing) + ". Chạy thử đọc dữ liệu thật bằng credential Read.",
            code="dry_run_missing_read",
            details={"missing": missing},
        )


async def create_job_for_request(
    session: AsyncSession, actor: Actor, req: LifecycleRequest, key_suffix: str = "", *, dry_run: bool = False
) -> tuple[Job, bool]:
    if req.kind not in WORKFLOW_BY_KIND:
        raise AppError(
            "Chỉ tạo Job cho request Nhân viên mới, Nghỉ việc, Thuyên chuyển hoặc Đổi chức danh. "
            "Phân loại request ở Cấu hình module nếu cần.",
            code="unsupported_kind",
        )
    if not req.employee_id:
        raise AppError(
            "Request chưa có Mã NV hợp lệ. Sửa nội dung request trên SDP rồi đồng bộ lại.", code="no_employee"
        )
    settings = await load_module_settings(session)
    if settings.is_closed(req.status) and not dry_run:  # a dry run only warns (the caller adds the event)
        raise AppError(
            f"Request #{req.display_id or req.id} đã đóng trên SDP (“{req.status}”) – không tạo Job.",
            code="request_closed",
        )
    wf = WORKFLOW_BY_KIND[req.kind]
    params = job_params(req)
    params["microsoft"] = settings.microsoft_enabled  # decides which steps the job gets
    params["sdp_user_id"], params["sdp_user_name"] = await _sdp_user_guess(session, req.employee_id)
    if params["sdp_user_id"] is None:
        params["sdp_user_name"] = None
    if dry_run:
        await _dry_run_preflight(session, settings, wf, params)
    job, new = await engine.create_job(
        session,
        actor,
        wf.key,
        params=params,
        subject_key=req.employee_id,
        subject_label=f"{req.full_name or req.employee_id} ({req.employee_id})",
        external_ref=req.id,
        idempotency_key=f"lifecycle:{req.kind}:{req.id}{key_suffix}",
        dry_run=dry_run or None,
    )
    if new and not dry_run:  # a dry run must not copy (or write back) the SDP technician
        await session.flush()
        await assign_from_request(session, job, req)
    return job, new


async def auto_create_jobs(session: AsyncSession) -> int:
    """Called after a sync: one draft job per onboard/offboard request (drafts never touch external systems)."""
    settings = await load_module_settings(session)
    if not settings.auto_create_jobs:
        return 0
    reqs = (
        await session.scalars(
            select(LifecycleRequest).where(
                LifecycleRequest.kind.in_(list(WORKFLOW_BY_KIND)), LifecycleRequest.employee_id.is_not(None)
            )
        )
    ).all()
    existing = set(
        (await session.scalars(select(Job.idempotency_key).where(Job.module_id == MODULE_ID))).all()
    )
    created = 0
    for r in reqs:
        if r.parse_errors or settings.is_closed(r.status) or f"lifecycle:{r.kind}:{r.id}" in existing:
            continue
        _, new = await create_job_for_request(session, Actor(None, "system (đồng bộ)"), r)
        created += int(new)
    return created


async def _requests_for(session: AsyncSession, jobs: list[Job]) -> dict[str, LifecycleRequest]:
    rows = await session.scalars(
        select(LifecycleRequest).where(LifecycleRequest.id.in_([j.external_ref for j in jobs]))
    )
    return {r.id: r for r in rows.all()}


async def cancel_closed_jobs(session: AsyncSession) -> int:
    """Called after a sync: a draft Job, or a failed one where no step did any work, whose RTR request is now closed
    on SDP leaves the queues – cancelled with the reason, marked `auto_cancelled_at` (= its closed_at) and audited.
    A failed job is cancelled only when the request itself was cancelled or (not for offboard: a closed request
    still locks the leaver) it failed at the first check."""
    settings = await load_module_settings(session)
    jobs = (
        await session.scalars(
            select(Job)
            .where(
                Job.module_id == MODULE_ID, Job.status.in_(("draft", "failed")), Job.external_ref.is_not(None)
            )
            .with_for_update(skip_locked=True)
        )
    ).all()
    reqs = await _requests_for(session, list(jobs))
    cancelled = 0
    for job in jobs:
        req = reqs.get(job.external_ref or "")
        if req is None or not settings.is_closed(req.status) or engine.steps_with_work(job):
            continue
        closed_counts = job.workflow_key != "lifecycle.offboard" and job.current_step == "check_request"
        if job.status == "failed" and not (settings.is_cancelled(req.status) or closed_counts):
            continue
        tail = "Job nháp tự huỷ." if job.status == "draft" else "Job chưa ghi gì ra hệ thống nên tự huỷ."
        reason = f"Request #{req.display_id or req.id} đã đóng trên SDP (“{req.status}”) – {tail}"
        await engine.cancel_job(session, Actor(None, "system (đồng bộ)"), job, reason)
        assert job.closed_at is not None  # set by cancel_job
        job.params = {**job.params, "auto_cancelled_at": job.closed_at.isoformat()}
        cancelled += 1
    return cancelled


async def refresh_last_day(session: AsyncSession, job: Job) -> bool:
    """Follow the last working day of the synced request: the shown lock time and the overdue alert read it from the
    Job. (The lock steps look themselves, but only once they were confirmed.)"""
    row = await session.get(LifecycleRequest, job.external_ref) if job.external_ref else None
    if row is None or row.effective_date is None:
        return False
    old, new = job.params.get("effective_date"), row.effective_date.isoformat()
    if old == new:
        return False
    job.params = {**job.params, "effective_date": new}
    dropped = " Giờ khoá đã đặt riêng không còn áp dụng." if job.params.get("lock") else ""
    was = f"{date.fromisoformat(old):%d/%m/%Y}" if old else "chưa có"
    engine.event(session, job, f"Ngày làm cuối trên SDP đổi: {was} → {row.effective_date:%d/%m/%Y}.{dropped}")
    return True


async def refresh_last_days(session: AsyncSession) -> int:
    """Called after a sync, for every open offboard."""
    jobs = await session.scalars(
        select(Job)
        .join(LifecycleRequest, LifecycleRequest.id == Job.external_ref)
        .where(
            Job.workflow_key == OFFBOARD.key,
            Job.status.not_in(("completed", "cancelled")),
            LifecycleRequest.effective_date.is_not(None),
            Job.params["effective_date"].astext.is_distinct_from(
                func.to_char(LifecycleRequest.effective_date, "YYYY-MM-DD")
            ),
        )
        .with_for_update(of=Job, skip_locked=True)  # only these: the sync commits much later
    )
    return sum([await refresh_last_day(session, j) for j in jobs.all()])


async def reopen_reopened_jobs(session: AsyncSession) -> int:
    """Called after a sync: a Job auto-cancelled because its request closed returns to draft when the request is open
    again. Jobs cancelled by a person carry no marker, or a stale one (closed_at moved on), and stay cancelled."""
    settings = await load_module_settings(session)
    jobs = (
        await session.scalars(
            select(Job)
            .where(Job.module_id == MODULE_ID, Job.status == "cancelled", Job.external_ref.is_not(None))
            .where(Job.params.has_key("auto_cancelled_at"))
            .with_for_update(skip_locked=True)
        )
    ).all()
    reqs = await _requests_for(session, list(jobs))
    reopened = 0
    for job in jobs:
        req = reqs.get(job.external_ref or "")
        if req is None or settings.is_closed(req.status):
            continue
        marker = job.params["auto_cancelled_at"]
        job.params = {k: v for k, v in job.params.items() if k != "auto_cancelled_at"}
        if job.closed_at is None or job.closed_at.isoformat() != marker:
            continue  # stale: a person cancelled it after the auto-cancel
        try:
            await engine.reopen_job(
                session,
                Actor(None, "system (đồng bộ)"),
                job,
                f"Request #{req.display_id or req.id} mở lại trên SDP",
            )
        except Conflict:  # job_has_work: leave it cancelled
            continue
        reopened += 1
    return reopened


class CreateIn(BaseModel):
    request_id: str = Field(max_length=32)


@router.post("/jobs", status_code=201)
async def create_job(
    body: CreateIn, user: CurrentUser = Depends(execute), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    req = await session.get(LifecycleRequest, body.request_id)
    if req is None:
        raise NotFound("Không tìm thấy request. Đồng bộ dữ liệu trước.")
    suffix = ""
    if req.kind in WORKFLOW_BY_KIND:
        # A cancelled job that did work cannot be reopened and holds the request's key: "huỷ và tạo lại" starts a
        # fresh one, unless another job for the request is still alive. Sync never does this (it keeps the key).
        old = await session.scalar(select(Job).where(Job.idempotency_key == f"lifecycle:{req.kind}:{req.id}"))
        if old is not None and old.status == "cancelled" and engine.steps_with_work(old):
            alive = await session.scalar(
                select(Job).where(
                    Job.workflow_key == old.workflow_key,
                    Job.external_ref == req.id,
                    Job.status != "cancelled",
                )
            )
            if alive is not None:
                return job_out(alive)
            suffix = f":{uuid.uuid4().hex[:8]}"
    job, _ = await create_job_for_request(session, user.actor, req, suffix)
    await session.commit()
    await session.refresh(job)
    return job_out(job)


@router.post("/jobs/dry-run")
async def create_dry_run_job(
    body: CreateIn,
    response: Response,
    user: CurrentUser = Depends(require(DRY_RUN_PERMISSION)),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Phase 79: a draft dry-run Job for a real RTR request (nothing is written to any system)."""
    req = await session.get(LifecycleRequest, body.request_id)
    if req is None:
        raise NotFound("Không tìm thấy request. Đồng bộ dữ liệu trước.")
    wf = WORKFLOW_BY_KIND.get(req.kind)
    if wf is None:
        raise AppError("Loại request này không có quy trình để chạy thử.", code="unsupported_kind")
    need = [wf.execute_permission, *([wf.view_all_permission] if wf.view_all_permission else [])]
    if missing := [c for c in need if not user.has(c)]:
        raise PermissionDenied("Bạn không có quyền thực hiện thao tác này.", details={"missing": missing})
    settings = await load_module_settings(session)
    if not settings.dry_run_enabled:
        raise Conflict(
            "Chạy thử đang tắt. Bật ở Cấu hình module sau khi đã cập nhật xong mọi máy chủ.",
            code="dry_run_disabled",
        )
    # Double click: reuse the unfinished dry run of the same person for the same request.
    open_one = await session.scalar(
        select(Job)
        .where(
            Job.workflow_key == wf.key,
            Job.external_ref == req.id,
            Job.created_by == (user.upn or "system"),
            Job.dry_run.is_(True),
            Job.status.notin_(["completed", "cancelled", "failed"]),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
        .execution_options(include_dry_run=True)
    )
    if open_one is not None:
        return {**job_out(open_one), "warnings": []}
    job, _ = await create_job_for_request(session, user.actor, req, dry_run=True)
    warnings: list[str] = []
    if settings.is_closed(req.status):
        warnings.append("Request đã đóng trên SDP – khi chạy thật sẽ không tạo được Job.")
        engine.event(
            session, job, "Request đã đóng trên SDP – khi chạy thật sẽ không tạo được Job", level="warn"
        )
    await engine.set_assignee(
        session, job, user_id=user.id, name=user.display_name, actor=user.upn, source="app", reason="Chạy thử"
    )
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.dry_run_created",
        target_type="job",
        target_id=str(job.id),
        target_label=engine.job_label(job, job.subject_label),
        after={"workflow": wf.key, "request": req.id, "warnings": warnings},
    )
    await session.commit()
    await session.refresh(job)
    response.status_code = 201
    return {**job_out(job), "warnings": warnings}


class AssetIn(BaseModel):
    id: str = Field(max_length=32)
    name: str = Field(max_length=200)
    tag: str | None = Field(None, max_length=100)
    product_type: str | None = Field(None, max_length=100)


class ParamsIn(BaseModel):
    version: int
    assets: list[AssetIn] | None = Field(None, max_length=50)
    sdp_user_id: str | None = Field(None, max_length=32)
    sdp_user_name: str | None = Field(None, max_length=200)
    clear_sdp_user: bool = False
    mailbox_handover: bool | None = None  # offboard drafts only
    lock_at: AwareDatetime | None = None  # offboard: when to lock accounts and door access


def _option_open(job: Job) -> bool:
    """The mailbox option can change until `ad_move_ban` is confirmed or has run (it reads the option when it runs)."""
    if job.status in ("completed", "cancelled"):
        return False
    st = next((x for x in job.steps if x.key == "ad_move_ban"), None)
    return st is not None and st.status in ("pending", "waiting") and st.confirmed_at is None


async def _check_new_assets_in_scope(session: AsyncSession, job: Job, ids: list[str]) -> None:
    """Assets newly added to a draft must be of the stock sites; ones already on it stay so they can be removed."""
    settings = await load_module_settings(session)
    old = {a["id"] for a in job.params.get("assets", [])}
    new = [i for i in ids if i not in old]
    if not settings.stock_sites or not new:
        return
    run = await latest_run(session)
    snaps = (
        {
            s.external_id: s.data
            for s in (
                await session.scalars(
                    select(Snapshot).where(
                        Snapshot.run_id == run.id,
                        Snapshot.system == "sdp_asset",
                        Snapshot.external_id.in_(new),
                    )
                )
            ).all()
        }
        if run
        else {}
    )
    if bad := [i for i in new if i not in snaps or not in_stock_scope(snaps[i], settings)]:
        names = ", ".join(
            (snaps.get(i) or {}).get("asset_tag") or (snaps.get(i) or {}).get("name") or i for i in bad[:5]
        )
        raise AppError(
            f"Tài sản ngoài phạm vi kho ({', '.join(settings.stock_sites)}) không chọn được: {names}. "
            "Sửa site trên SDP rồi đồng bộ lại.",
            code="asset_out_of_site",
        )


def _check_lock_change(user: CurrentUser, job: Job, lock_at: datetime) -> None:
    if job.workflow_key != "lifecycle.offboard":
        raise AppError("Chỉ Job offboard có giờ khoá.", code="option_not_applicable")
    if job.status in ("completed", "cancelled"):
        raise Conflict("Job đã kết thúc.", code="job_finished")
    if any(
        s.key in LOCK_STEPS and (s.before_state is not None or s.status in ("verify", "done"))
        for s in job.steps
    ):
        raise Conflict("Đã bắt đầu khoá – không đổi được giờ khoá.", code="lock_started")
    eff = job.params.get("effective_date")
    default = default_lock_time(date.fromisoformat(eff) if eff else None)
    # Without a last working day there is no default: anything in the future is a postponement.
    if lock_at > (default or engine.now()) and not user.has(ASSIGN):
        raise PermissionDenied(
            "Chỉ người có quyền phân công mới được dời giờ khoá muộn hơn 17:30 ngày làm cuối.",
            details={"missing": [ASSIGN]},
        )


@router.put("/jobs/{job_id}/params")
async def update_params(
    job_id: uuid.UUID,
    body: ParamsIn,
    user: CurrentUser = Depends(execute),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    job = await engine.get_job_for(session, user.permissions, job_id, for_update=True)
    if job.module_id != MODULE_ID:
        raise NotFound("Không tìm thấy Job.")
    check_job_scope(user, job)
    engine.check_version(job, body.version)
    if (body.assets is not None or body.sdp_user_id or body.clear_sdp_user) and job.status != "draft":
        raise Conflict("Chỉ sửa được Job ở trạng thái nháp.", code="job_not_draft")
    if body.assets is not None:
        await _check_new_assets_in_scope(session, job, [a.id for a in body.assets])
    if body.mailbox_handover is not None:
        if job.params.get("kind") != "offboard" or not job.params.get("microsoft"):
            raise AppError(
                "Chỉ Job offboard có bước Microsoft mới có tuỳ chọn giữ mailbox.",
                code="option_not_applicable",
            )
        if job.status != "draft" and not _option_open(job):
            raise Conflict(
                "Không đổi được tuỳ chọn giữ mailbox: bước chuyển vào Ban_Users đã được xác nhận hoặc đã chạy.",
                code="option_locked",
            )
    if body.lock_at is not None:
        await refresh_last_day(session, job)
        _check_lock_change(user, job, body.lock_at)
    before = {
        "assets": [a["id"] for a in job.params.get("assets", [])],
        "sdp_user_id": job.params.get("sdp_user_id"),
        "mailbox_handover": (job.params.get("options") or {}).get("mailbox_handover"),
    }
    params = dict(job.params)
    if body.mailbox_handover is not None:
        params["options"] = {**(params.get("options") or {}), "mailbox_handover": body.mailbox_handover}
    if body.assets is not None:
        params["assets"] = [a.model_dump() for a in body.assets]
    if body.clear_sdp_user:
        params["sdp_user_id"] = params["sdp_user_name"] = None
    elif body.sdp_user_id:
        params["sdp_user_id"], params["sdp_user_name"] = body.sdp_user_id, body.sdp_user_name
    if body.lock_at is not None:
        old_at = lock_time(job.params)
        at = body.lock_at.astimezone(TZ).isoformat()
        params["lock"] = {"at": at, "for": params.get("effective_date")}
        sooner = old_at is None or body.lock_at < old_at
        for step in job.steps:
            if step.key in LOCK_STEPS and step.status == "waiting":  # the worker looks at the new time now
                step.next_run_at, step.waiting_since = engine.now(), None
            if (
                step.key in LOCK_STEPS and sooner and step.confirmed_at is not None
            ):  # confirmed for a later time
                step.confirmed_at, step.next_run_at, step.status = None, None, "waiting"
                step.message = "Giờ khoá đổi sang sớm hơn: nhập lại Mã NV để xác nhận."
        await record(
            session,
            actor=user.actor,
            module_id=MODULE_ID,
            action="lifecycle.offboard_lock_changed",
            target_type="job",
            target_id=str(job.id),
            target_label=engine.job_label(job, job.subject_label),
            before={"lock_at": old_at.isoformat() if old_at else None},
            after={"lock_at": at},
        )
    job.params = params
    engine.touch(job)
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="workflow.job_params_updated",
        target_type="job",
        target_id=str(job.id),
        target_label=engine.job_label(job, job.subject_label),
        before=before,
        after={
            "assets": [a["id"] for a in params.get("assets", [])],
            "sdp_user_id": params.get("sdp_user_id"),
            "mailbox_handover": (params.get("options") or {}).get("mailbox_handover"),
        },
    )
    if body.lock_at is not None and job.status in ("running", "waiting", "failed"):
        await request_run(session, engine.PUMP_TASK_KEY, user.upn)
    await session.commit()
    await session.refresh(job)
    return job_out(job)


@router.get("/assets/in-store")
async def in_store_assets(
    _: CurrentUser = Depends(view),
    session: AsyncSession = Depends(get_session),
    q: str = Query("", max_length=100),
    product_type: str = "",
) -> dict[str, Any]:
    """In Store assets from the latest sync (re-checked live when the step runs)."""
    settings = await load_module_settings(session)
    run = await latest_run(session)
    if run is None:
        return {"items": [], "as_of": None, "types": [], "stock_sites": settings.stock_sites}
    snaps = (
        await session.scalars(
            select(Snapshot).where(Snapshot.run_id == run.id, Snapshot.system == "sdp_asset")
        )
    ).all()
    items = [
        s.data
        for s in snaps
        if s.data.get("state") == settings.asset_state_in_store
        and not s.data.get("user_id")
        and in_stock_scope(s.data, settings)
    ]
    types = sorted({a.get("product_type") or "" for a in items} - {""})
    needle = fold(q) if q else ""
    items = [
        a
        for a in items
        if (not product_type or a.get("product_type") == product_type)
        and (
            not needle
            or needle in fold(f"{a.get('name')} {a.get('asset_tag')} {a.get('serial')} {a.get('product')}")
        )
    ]
    items.sort(key=lambda a: (a.get("product_type") or "", a.get("name") or ""))
    return {
        "items": items[:200],
        "total": len(items),
        "as_of": run.finished_at,
        "types": types,
        "stock_sites": settings.stock_sites,
    }


@router.get("/sdp-users")
async def sdp_users(
    _: CurrentUser = Depends(view),
    session: AsyncSession = Depends(get_session),
    q: str = Query("", min_length=2, max_length=100),
) -> list[dict[str, Any]]:
    run = await latest_run(session)
    if run is None:
        return []
    needle = fold(q)
    snaps = (
        await session.scalars(
            select(Snapshot).where(Snapshot.run_id == run.id, Snapshot.system == "sdp_user")
        )
    ).all()
    return [
        s.data
        for s in snaps
        if needle in fold(f"{s.data.get('name')} {s.data.get('email')} {s.data.get('employee_id')}")
    ][:20]


@router.get("/biostar/groups")
async def biostar_groups(
    _: CurrentUser = Depends(require("lifecycle.settings.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    settings = await load_module_settings(session)
    _, ctx = await open_connection(session, "biostar", Purpose.READ, **main_biostar(settings))
    async with BioStarClient(ctx) as c:
        ug = await c.user_groups()
        ag = await c.access_groups()
    return {
        "user_groups": [{"id": str(g.get("id")), "name": g.get("name")} for g in ug],
        "access_groups": [{"id": str(g.get("id")), "name": g.get("name")} for g in ag],
    }


# ---------------------------------------------------------------- unreturned assets
class AssetDebtIn(BaseModel):
    due: date
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
    version: int | None = None  # accepted, not checked: the worker bumps it while close_request waits


@router.post("/jobs/{job_id}/asset-debt")
async def approve_asset_debt(
    job_id: uuid.UUID,
    body: AssetDebtIn,
    user: CurrentUser = Depends(require(ASSIGN)),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Let an offboard close with assets still out: a follow-up Job collects them by the due date."""
    job = await engine.get_job_for(session, user.permissions, job_id, for_update=True)
    if job.module_id != MODULE_ID:
        raise NotFound("Không tìm thấy Job.")
    check_job_scope(user, job)
    if job.workflow_key != OFFBOARD.key or job.dry_run:
        raise AppError("Chỉ Job offboard thật mới duyệt nợ tài sản.", code="option_not_applicable")
    if job.params.get("debt"):
        raise Conflict("Job này đã được duyệt nợ tài sản.", code="debt_exists")
    if job.status in ("completed", "cancelled"):
        raise Conflict("Job đã kết thúc.", code="job_finished")
    steps = {s.key: s for s in job.steps}
    collect = steps.get("collect_assets")
    returned = (collect.output or {}).get("returned", []) if collect and collect.status == "done" else []
    debts = [r for r in returned if r.get("condition") == "not_returned"]
    if not debts:
        raise Conflict("Chưa có tài sản nào được xác nhận là chưa thu hồi.", code="no_debt")
    if body.due < today_vn():
        raise AppError("Hạn thu hồi không được ở quá khứ.", code="due_past")

    due = body.due.isoformat()
    found = (steps["find_sdp_user"].output or {}) if "find_sdp_user" in steps else {}
    keep = ("kind", "request_id", "request_display_id", "employee")
    params = {
        **{k: job.params.get(k) for k in keep},
        "sdp_user_id": found.get("sdp_user_id") or job.params.get("sdp_user_id"),
        "sdp_user_name": found.get("sdp_user_name") or job.params.get("sdp_user_name"),
        "effective_date": due,
        "debts": debts,
    }
    child, new = await engine.create_job(
        session,
        user.actor,
        ASSET_DEBT_KEY,
        params=params,
        subject_key=job.subject_key,
        subject_label=job.subject_label,
        external_ref=job.external_ref,
        idempotency_key=f"lifecycle:asset_debt:{job.id}",
    )
    if new:
        await session.flush()
        await engine.start_job(session, user.actor, child, None)
        if job.assignee_name:
            await engine.set_assignee(
                session,
                child,
                user_id=job.assignee_user_id,
                name=job.assignee_name,
                actor="system",
                source="system",
            )
    debt = {
        "job_id": str(child.id),
        "by": user.upn,
        "at": engine.now().isoformat(),
        "due": due,
        "reason": body.reason,
    }
    job.params = {**job.params, "debt": debt}
    close = steps.get("close_request")
    if close is not None and close.status == "waiting":
        close.next_run_at = engine.now()
    engine.touch(job)
    engine.event(session, job, f"Duyệt đóng khi còn nợ {len(debts)} tài sản.", actor=user.upn)
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.asset_debt_approved",
        target_type="job",
        target_id=str(job.id),
        target_label=job.subject_label,
        after={**debt, "assets": [d.get("name") for d in debts]},
    )
    await request_run(session, engine.PUMP_TASK_KEY, user.upn)
    await session.commit()
    await session.refresh(job)
    return job_out(job)


# ---------------------------------------------------------------- assignment
@router.get("/assignees")
async def assignees(
    _: CurrentUser = Depends(require(ASSIGN)), session: AsyncSession = Depends(get_session)
) -> list[dict[str, Any]]:
    """Active people who can run jobs (and have an e-mail to find them on SDP)."""
    from app.core.auth.models import User
    from app.core.rbac.models import Role, RolePermission, UserRole

    # Same rule as permissions_for_user: an all-permissions role, or a role granting the code.
    can_execute = (
        select(UserRole.user_id)
        .join(Role, Role.id == UserRole.role_id)
        .outerjoin(
            RolePermission,
            (RolePermission.role_id == Role.id) & (RolePermission.permission_code == "lifecycle.job.execute"),
        )
        .where(Role.all_permissions.is_(True) | RolePermission.role_id.is_not(None))
    )
    users = (
        await session.scalars(
            select(User).where(User.is_active.is_(True), User.id.in_(can_execute)).order_by(User.display_name)
        )
    ).all()
    return [{"id": str(u.id), "name": u.display_name, "upn": u.upn} for u in users if u.email or "@" in u.upn]


class AssignIn(BaseModel):
    user_id: uuid.UUID
    reason: str = Field("", max_length=500)


@router.post("/jobs/{job_id}/assign", status_code=201)
async def assign_job(
    job_id: uuid.UUID,
    body: AssignIn,
    user: CurrentUser = Depends(require(ASSIGN)),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Hand a job to another operator: the worker sets the request's technician on SDP, then the job."""
    from app.core.auth.models import User

    job = await engine.get_job_for(session, user.permissions, job_id)
    return await _request_assignment(session, user, job, await session.get(User, body.user_id), body.reason)


@router.post("/jobs/{job_id}/claim", status_code=201)
async def claim_job(
    job_id: uuid.UUID,
    user: CurrentUser = Depends(execute),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """An operator takes an unassigned job ("Nhận Job"): same path as a reassignment, to themselves."""
    from app.core.auth.models import User

    # Locked: two people pressing "Nhận" at once must not both take it.
    job = await engine.get_job_for(session, user.permissions, job_id, for_update=True)
    if job.dry_run:
        raise Conflict("Job chạy thử không chuyển giao.", code="dry_run_job")
    if job.assignee_user_id is not None:
        raise Conflict(f"Job đã do {job.assignee_name or 'người khác'} phụ trách.", code="job_assigned")
    # Taken a moment ago: the SDP write-back (an assignment job) has not finished yet.
    pending = await session.scalar(
        select(Job).where(
            Job.workflow_key == "lifecycle.assign",
            Job.external_ref == str(job.id),
            Job.status.notin_(["completed", "cancelled", "failed"]),
        )
    )
    if pending is not None:
        raise Conflict(
            f"{pending.params.get('to_name') or 'Người khác'} vừa nhận Job này.", code="job_being_assigned"
        )
    return await _request_assignment(session, user, job, await session.get(User, user.id), "Nhận Job")


@router.get("/jobs/{job_id}/assignment")
async def job_assignment(
    job_id: uuid.UUID,
    user: CurrentUser = Depends(view),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Latest hand-over of this job to someone (so an operator can see "being assigned" / a failure)."""
    job = await engine.get_job_for(session, user.permissions, job_id)
    if job.workflow_key not in JOB_WORKFLOWS:
        raise NotFound("Không tìm thấy Job onboard/offboard.")
    check_job_scope(user, job)
    if job.dry_run:  # never ask SDP about a dry run
        return {"pending": False}
    a = await session.scalar(
        select(Job)
        .where(Job.workflow_key == "lifecycle.assign", Job.external_ref == str(job.id))
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if a is None or a.status in ("completed", "cancelled"):
        return {"pending": False}
    from app.core.auth.models import User

    failed = a.status == "failed"
    by = await session.scalar(select(User.display_name).where(User.upn == a.params.get("requested_by")))
    return {
        "pending": not failed,
        "id": str(a.id),
        "status": a.status,
        "to_name": a.params.get("to_name"),
        "mine": a.params.get("to_user_id") == str(user.id),
        # The requester has not entered their own SDP key: the worker retries until they do.
        "waiting_reason": "personal_key" if a.status == "waiting" else None,
        "requested_by_name": by or a.params.get("requested_by"),
        "message": "Không ghi được người phụ trách lên SDP. Hãy thử nhận lại hoặc nhờ giám sát."
        if failed
        else None,
    }


async def _request_assignment(
    session: AsyncSession, user: CurrentUser, job: Any, target: Any, reason: str
) -> dict[str, Any]:
    if job.workflow_key not in JOB_WORKFLOWS:
        raise NotFound("Không tìm thấy Job onboard/offboard.")
    if job.dry_run:
        raise Conflict("Job chạy thử không chuyển giao.", code="dry_run_job")
    if job.status in ("completed", "cancelled"):
        raise Conflict("Job đã kết thúc.", code="job_finished")
    req = await session.get(LifecycleRequest, job.external_ref)
    if req is None or target is None or not target.is_active:
        raise NotFound("Không tìm thấy request hoặc người nhận.")
    if job.assignee_user_id == target.id:
        raise AppError(f"Job đang do {target.display_name} phụ trách.", code="same_assignee")
    # The worker writes SDP with the requester's own key: refuse now rather than leave an assignment waiting.
    try:
        await open_connection(
            session,
            "sdp",
            Purpose.WRITE,
            profile_id=(await load_module_settings(session)).sdp_profile_id,
            as_user=user.id,
        )
    except PersonalCredentialMissing:
        raise Conflict(
            "Bạn chưa nhập khoá API ServiceDesk Plus. Vào “Khoá API của tôi” để nhập rồi thực hiện lại.",
            code="personal_credential_missing",
        ) from None
    assign_job_, _ = await engine.create_job(
        session,
        user.actor,
        "lifecycle.assign",
        params=assignment_params(job, req, target, user.upn, reason.strip()),
        subject_key=job.subject_key,
        subject_label=f"Chuyển {job.subject_label} cho {target.display_name}",
        external_ref=str(job.id),
    )
    await engine.start_job(session, user.actor, assign_job_, None)
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.job_assign_requested",
        system_type="sdp",
        target_type="job",
        target_id=str(job.id),
        target_label=job.subject_label,
        before={"assignee": job.assignee_name},
        after={"assignee": target.display_name},
        message=reason.strip() or None,
    )
    await request_run(session, engine.PUMP_TASK_KEY, user.upn)  # run within seconds, not at the next tick
    await session.commit()
    return job_out(assign_job_)
