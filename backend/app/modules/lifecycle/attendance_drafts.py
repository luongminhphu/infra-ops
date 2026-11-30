"""Mail drafts of the attendance groups: compose (or re-compose) one draft per group and pay period."""

from __future__ import annotations

import re
import uuid
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import Actor, record
from app.core.branding.service import logo_bytes
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.storage.service import save_file
from app.core.text import fold
from app.core.timeutil import TZ, today_vn
from app.modules.lifecycle import attendance_groups as ag
from app.modules.lifecycle.attendance import (
    MAX_EMPLOYEES,
    build_report,
    period_for_label,
    period_label,
    to_xlsx,
)
from app.modules.lifecycle.models import AttendanceDraft
from app.modules.lifecycle.settings import MODULE_ID

log = get_logger(__name__)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
KEEP = {"sent", "sending", "unknown"}  # never overwritten by a re-compose
EDITABLE = {"draft", "failed", "error"}  # subject/body may change, the draft may be cancelled


def file_name(group_name: str, date_to: date) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", fold(group_name)).strip("-") or "nhom"
    return f"ChamCong_{slug}_{date_to:%Y-%m}.xlsx"


def period_end_of(label: str) -> date:
    month, year = (int(x) for x in label.split("/"))
    return period_for_label(year, month)[1]


async def _compose_one(
    session: AsyncSession,
    actor: Actor,
    draft: AttendanceDraft,
    group: ag.AttendanceGroup,
    settings: ag.AttendanceSettings,
    members: dict[str, Any] | None,
    data: dict[str, Any],
    users_cache: dict[str, list[dict[str, Any]]] | None,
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
    if data["error"] or members is None:
        raise AppError(
            (data["error"] or "Không tìm thấy nhóm") + " – chưa xác định được thành viên nhóm.",
            code="no_member_snapshot",
        )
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
    warnings = [*report.collisions, *report.errors]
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
    # shortcut: a re-compose leaves the previous file orphaned, core.storage has no delete yet
    stored = await save_file(
        session, to_xlsx(report, await logo_bytes(session)), file_name(group.name, date_to), XLSX, actor.upn
    )
    draft.file_id, draft.filename = stored.id, file_name(group.name, date_to)
    draft.subject = " ".join(ag.render(settings.mail_subject, ctx).split())[:300]
    draft.body = ag.render(settings.mail_body, ctx)
    draft.employee_count, draft.missing_count, draft.warnings = len(ids), missing, warnings
    draft.status, draft.status_detail = "draft", ""


async def compose(
    session: AsyncSession,
    actor: Actor,
    period_end: date,
    group_ids: list[str] | None = None,
    *,
    users_cache: dict[str, list[dict[str, Any]]] | None = None,
    commit_each: bool = False,
) -> list[AttendanceDraft]:
    """Create or refresh the draft of each group. Drafts already sent / being sent / unknown are returned
    untouched. A group that cannot be composed gets status ``error`` and never blocks the others."""
    settings = await ag.load(session)
    groups = [g for g in settings.groups if group_ids is None or g.id in group_ids]
    if not groups:
        return []
    data = await ag.group_members(session, settings)
    by_id = {g["id"]: g for g in data["groups"]}
    existing = {
        d.group_id: d
        for d in await session.scalars(
            select(AttendanceDraft).where(
                AttendanceDraft.period_end == period_end, AttendanceDraft.group_id.in_([g.id for g in groups])
            )
        )
    }
    out: list[AttendanceDraft] = []
    for g in groups:
        draft = existing.get(g.id)
        if draft is not None and draft.status in KEEP:
            out.append(draft)
            continue
        if draft is None:
            draft = AttendanceDraft(id=uuid.uuid4(), period_end=period_end, group_id=g.id,
                                    group_name=g.name, created_by=actor.upn or "system")  # fmt: skip
            session.add(draft)
        try:
            await _compose_one(session, actor, draft, g, settings, by_id.get(g.id), data, users_cache)
        except AppError as exc:
            draft.status, draft.status_detail = "error", exc.message[:500]
        except Exception:
            log.exception("attendance_draft_compose_failed", group=g.name)
            draft.status, draft.status_detail = (
                "error",
                "Không soạn được bản nháp (lỗi hệ thống, xem nhật ký).",
            )
        await session.flush()
        await record(
            session,
            actor=actor,
            module_id=MODULE_ID,
            action="lifecycle.attendance_draft_composed",
            target_type="attendance_draft",
            target_id=str(draft.id),
            target_label=g.name,
            message=f"Nhóm {g.name}, kỳ {period_label(period_end)}: {draft.status}"
            + (f" – {draft.status_detail}" if draft.status_detail else f", {draft.employee_count} Mã NV"),
        )
        if commit_each:
            await session.commit()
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
