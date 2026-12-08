"""Mail drafts of the attendance groups: compose (or re-compose) one draft per group and pay period."""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from jinja2 import TemplateError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import Actor, record
from app.core.branding.service import logo_bytes
from app.core.errors import AppError, Conflict
from app.core.logging import get_logger
from app.core.storage.service import delete_blobs, delete_file, save_file
from app.core.text import fold
from app.core.timeutil import TZ, today_vn
from app.modules.lifecycle import attendance_groups as ag
from app.modules.lifecycle.attendance import (
    MAX_EMPLOYEES,
    build_report,
    latest_closed_period,
    period_for_label,
    period_label,
    to_xlsx,
)
from app.modules.lifecycle.attendance_mail import expire_stale_sending
from app.modules.lifecycle.models import AttendanceDraft
from app.modules.lifecycle.settings import MODULE_ID

log = get_logger(__name__)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
KEEP = {"sent", "sending", "unknown"}  # never overwritten by a re-compose
MAX_AUTO_ATTEMPTS = 3
EDITABLE = {"draft", "failed", "error"}  # subject/body may change, the draft may be cancelled


def file_name(group_name: str, date_to: date) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", fold(group_name)).strip("-") or "nhom"
    return f"ChamCong_{slug}_{date_to:%Y-%m}.xlsx"


def period_end_of(label: str) -> date:
    """End (the 25th) of the pay period "MM/yyyy"; a period far in the past or future is refused."""
    month, year = (int(x) for x in label.split("/"))
    end = period_for_label(year, month)[1]
    today = today_vn()
    if year < 2020 or year > today.year + 1 or end > today + timedelta(days=31):
        raise AppError("Kỳ chấm công không hợp lệ.", code="bad_period")
    return end


async def _compose_one(
    session: AsyncSession,
    actor: Actor,
    draft: AttendanceDraft,
    group: ag.AttendanceGroup,
    settings: ag.AttendanceSettings,
    members: dict[str, Any] | None,
    data: dict[str, Any],
    users_cache: dict[str, list[dict[str, Any]]] | None,
    auto: bool = False,
) -> None:
    date_from, date_to = period_for_label(draft.period_end.year, draft.period_end.month)
    draft.group_name, draft.to, draft.cc = (
        group.name,
        list(group.to),
        list(group.cc),
    )  # recipients: group config only
    draft.file_id, draft.filename, draft.warnings = None, "", []
    draft.employee_count = draft.missing_count = 0
    draft.synced_at = data["synced_at"]
    draft.downloaded_at = draft.downloaded_by = None
    draft.rejected = []
    if members is None:
        raise AppError("Không tìm thấy nhóm trong dữ liệu thành viên.", code="no_member_snapshot")
    ids = list(dict.fromkeys(m["employee_id"] for m in members["members"]))
    if members["too_large"]:
        raise AppError(
            f"Nhóm có hơn {MAX_EMPLOYEES} nhân sự – tách nhóm trước khi soạn.", code="group_too_large"
        )
    if not ids:
        raise AppError("Nhóm chưa có nhân sự nào theo dữ liệu đồng bộ BioStar.", code="group_empty")
    report = await build_report(session, ids, date_from, date_to, users_cache=users_cache)
    synced = data["synced_at"].astimezone(TZ)
    inactive = [m for m in members["members"] if not m["active"]]
    report.notes += [
        f"Thành viên theo nhóm BioStar ({', '.join(group.biostar_groups)}) tại {synced:%d/%m/%Y %H:%M}.",
        *(f"Không còn hoạt động trên BioStar: {m['employee_id']} – {m['name']}" for m in inactive),
    ]
    if auto and report.errors:  # a source could not be read: a half report must not wait as a normal draft
        raise AppError("Đọc thiếu nguồn dữ liệu: " + "; ".join(report.errors)[:400], code="read_incomplete")
    warnings = [*report.collisions, *report.errors]
    if data.get("tree_missing"):
        warnings.append(ag.TREE_WARNING)
    if inactive:
        warnings.append(f"{len(inactive)} người không còn hoạt động trên BioStar (xem sheet Ghi chú).")
    if draft.period_end > today_vn():
        warnings.append("Kỳ chưa kết thúc – dữ liệu tính đến hôm nay.")
    missing = len(report.not_found) + len(report.unresolved)
    ctx = {
        "nhom": group.name,
        "ky": period_label(date_to),
        "tu_ngay": f"{date_from:%d/%m/%Y}",
        "den_ngay": f"{date_to:%d/%m/%Y}",
        "so_nguoi": len(ids),
        "nhom_biostar": ", ".join(group.biostar_groups),
        "thieu_du_lieu": missing,
    }
    try:  # render first: a bad template must not leave an orphan file behind
        subject = " ".join(ag.render(settings.mail_subject, ctx).split())[:300]
        body = ag.render(settings.mail_body, ctx)
    except TemplateError as exc:
        raise AppError(f"Mẫu email không dùng được: {exc}", code="bad_mail_template") from exc
    stored = await save_file(
        session,
        await asyncio.to_thread(to_xlsx, report, await logo_bytes(session), group.name),
        file_name(group.name, date_to),
        XLSX,
        actor.upn,
    )
    draft.file_id, draft.filename = stored.id, file_name(group.name, date_to)
    draft.subject, draft.body = subject, body
    draft.employee_count, draft.missing_count, draft.warnings = len(ids), missing, warnings
    draft.status, draft.status_detail = "draft", ""


async def _lock_draft(
    session: AsyncSession, actor: Actor, period_end: date, group: ag.AttendanceGroup
) -> AttendanceDraft:
    """Row of (period, group), created if missing, locked FOR UPDATE: concurrent composes queue up and the
    loser sees the winner's committed state (no unique-key error, no overwrite of a sent draft)."""
    await session.execute(
        pg_insert(AttendanceDraft)
        .values(
            id=uuid.uuid4(),
            period_end=period_end,
            group_id=group.id,
            group_name=group.name,
            created_by=actor.upn or "system",
        )
        .on_conflict_do_nothing(index_elements=["period_end", "group_id"])
    )
    return await session.scalar(
        select(AttendanceDraft)
        .where(AttendanceDraft.period_end == period_end, AttendanceDraft.group_id == group.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )  # type: ignore[return-value]


async def compose(
    session: AsyncSession,
    actor: Actor,
    period_end: date,
    group_ids: list[str] | None = None,
    *,
    users_cache: dict[str, list[dict[str, Any]]] | None = None,
    force: bool = False,
    auto: bool = False,
) -> list[AttendanceDraft]:
    """Create or refresh the draft of each group, committing after every group. Drafts already sent / being
    sent / unknown are returned untouched; one already downloaded needs ``force`` (409 ``draft_downloaded``).
    A group that cannot be composed gets status ``error`` and never blocks the others; with no complete
    BioStar snapshot at all nothing is composed and the call raises (a general error, not a group's).
    ``auto`` (worker): only a missing draft or one in ``error`` is composed (never revives ``cancelled``),
    and every automatic try counts in ``attempts``."""
    settings = await ag.load(session)
    groups = [g for g in settings.groups if group_ids is None or g.id in group_ids]
    if not groups:
        return []
    data = await ag.group_members(session, settings)
    if data["error"]:
        raise AppError(data["error"] + " – chưa xác định được thành viên nhóm.", code="no_member_snapshot")
    if not force and (
        names := (
            await session.scalars(
                select(AttendanceDraft.group_name).where(
                    AttendanceDraft.period_end == period_end,
                    AttendanceDraft.group_id.in_([g.id for g in groups]),
                    AttendanceDraft.downloaded_at.is_not(None),
                    AttendanceDraft.status.not_in(KEEP),
                )
            )
        ).all()
    ):
        raise Conflict(
            f"Bản nháp đã được tải xuống ({', '.join(names)}). Soạn lại sẽ thay file – xác nhận để tiếp tục.",
            code="draft_downloaded",
        )
    by_id = {g["id"]: g for g in data["groups"]}
    out: list[AttendanceDraft] = []
    for g in groups:
        draft = await _lock_draft(session, actor, period_end, g)
        fresh = (
            draft.status == "draft" and draft.file_id is None
        )  # just inserted (a composed draft has a file)
        if (
            draft.status in KEEP
            or (draft.downloaded_at and not force)
            or (auto and not (fresh or (draft.status == "error" and draft.attempts < MAX_AUTO_ATTEMPTS)))
        ):  # decided on the locked row
            await session.commit()
            out.append(draft)
            continue
        if auto:
            draft.attempts += 1
        # The previous file goes with the re-compose, unless it was downloaded (it may have been sent by hand)
        # or a failed send already reached some recipients (Cc received it). Excel/zip downloads do not count.
        sent_partly = draft.status == "failed" and bool(draft.rejected)
        old = draft.file_id if draft.downloaded_at is None and not sent_partly else None
        try:
            await _compose_one(session, actor, draft, g, settings, by_id.get(g.id), data, users_cache, auto)
        except AppError as exc:
            draft.status, draft.status_detail = "error", exc.message[:500]
        except Exception:
            log.exception("attendance_draft_compose_failed", group=g.name)
            draft.status, draft.status_detail = (
                "error",
                "Không soạn được bản nháp (lỗi hệ thống, xem nhật ký).",
            )
        await session.flush()
        old_key = await delete_file(session, old) if old and old != draft.file_id else None
        await record(
            session,
            actor=actor,
            module_id=MODULE_ID,
            action="lifecycle.attendance_draft_composed",
            result="failure" if draft.status == "error" else "success",
            target_type="attendance_draft",
            target_id=str(draft.id),
            target_label=g.name,
            message=f"Nhóm {g.name}, kỳ {period_label(period_end)}: {draft.status}"
            + (f" – {draft.status_detail}" if draft.status_detail else f", {draft.employee_count} Mã NV"),
        )
        await session.commit()
        if old_key:
            await delete_blobs([old_key])
        out.append(draft)
    return out


async def cancel_unsent(session: AsyncSession, actor: Actor, group_ids: set[str]) -> int:
    """Cancel the not-yet-sent drafts of groups removed from the configuration."""
    if not group_ids:
        return 0
    rows = (
        await session.scalars(
            select(AttendanceDraft).where(
                AttendanceDraft.group_id.in_(group_ids), AttendanceDraft.status.in_(EDITABLE)
            )
        )
    ).all()
    for d in rows:
        d.status, d.status_detail = "cancelled", "Nhóm đã bị xoá khỏi cấu hình."
        await record(
            session,
            actor=actor,
            module_id=MODULE_ID,
            action="lifecycle.attendance_draft_cancelled",
            target_type="attendance_draft",
            target_id=str(d.id),
            target_label=d.group_name,
            message=f"Nhóm {d.group_name}, kỳ {period_label(d.period_end)}: nhóm bị xoá khỏi cấu hình",
        )
    return len(rows)


def auto_period_end(now: datetime) -> date:
    """Period (its 25th) the worker composes: this month's from 08:00 on the 26th (VN), else last month's,
    so a worker that was off still catches up."""
    now = now.astimezone(TZ)
    return latest_closed_period((now - timedelta(hours=8)).date())[1]


async def auto_compose(session: AsyncSession, now: datetime) -> dict[str, Any]:
    """Hourly task: compose the drafts of the latest closed period that are missing (or in ``error`` with
    fewer than 3 automatic tries). Sent / cancelled / any existing draft is never touched."""
    await expire_stale_sending(session)  # hourly: a stuck "sending" becomes "unknown" and is counted
    settings = await ag.load(session)
    if not settings.auto_draft or not settings.groups:
        return {"skipped": "off"}
    end = auto_period_end(now)
    taken = {
        gid
        for gid, st, n in (
            await session.execute(
                select(AttendanceDraft.group_id, AttendanceDraft.status, AttendanceDraft.attempts).where(
                    AttendanceDraft.period_end == end
                )
            )
        ).all()
        if st != "error" or n >= MAX_AUTO_ATTEMPTS
    }
    todo = [g.id for g in settings.groups if g.id not in taken]
    if not todo:
        return {"period": period_label(end), "composed": 0}
    try:
        drafts = await compose(session, Actor(None, "worker"), end, todo, users_cache={}, auto=True)
    except AppError as exc:  # no complete BioStar snapshot: general, no attempt burned
        log.warning("attendance_auto_draft_skipped", code=exc.code)
        return {"period": period_label(end), "error": exc.code}
    return {
        "period": period_label(end),
        "composed": sum(d.status == "draft" for d in drafts),
        "errors": sum(d.status == "error" for d in drafts),
    }


async def next_action(session: AsyncSession, user: Any) -> list[dict[str, Any]]:
    """One item per pay period that still has drafts to send (not downloaded, not finished)."""
    is_error = AttendanceDraft.status == "error"
    rows = (
        await session.execute(
            select(
                AttendanceDraft.period_end,
                func.count().filter(~is_error),
                func.count().filter(is_error),
            )
            .where(
                AttendanceDraft.status.in_(("draft", "failed", "unknown", "error")),
                AttendanceDraft.downloaded_at.is_(None),
            )
            .group_by(AttendanceDraft.period_end)
        )
    ).all()
    return [
        {
            "key": f"lifecycle.attendance_drafts.{end:%Y-%m}",
            "kind": "attendance_drafts",
            "priority": 2,
            # A group whose draft could not be composed (error) needs a person too.
            "title": f"Email chấm công kỳ {period_label(end)}: "
            + ", ".join(
                part for part in (f"{n} nhóm chờ gửi" if n else "", f"{e} nhóm lỗi soạn" if e else "") if part
            ),
            "detail": "",
            "due": None,
            "href": f"/lifecycle/attendance?tab=groups&period={period_label(end)}",
            "action": "Xem và gửi",
        }
        for end, n, e in rows
    ]
