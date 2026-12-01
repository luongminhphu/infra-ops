"""Attendance report export (BioStar access logs)."""

from __future__ import annotations

import asyncio
import io
import uuid
import zipfile
from datetime import date
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import record
from app.core.auth.deps import CurrentUser, current_user, require
from app.core.branding.service import logo_bytes
from app.core.connections.models import ConnectionProfile
from app.core.connections.service import open_connection
from app.core.connectors.base import Purpose
from app.core.db import get_session
from app.core.errors import AppError, Conflict, NotFound, PermissionDenied
from app.core.logging import get_logger
from app.core.settings.service import save_settings
from app.core.storage.service import read_file
from app.core.timeutil import TZ, today_vn
from app.modules.lifecycle import attendance_drafts, attendance_groups, attendance_mail
from app.modules.lifecycle import biostar_tree as bt
from app.modules.lifecycle.attendance import (
    MAX_DAYS,
    MAX_EMPLOYEES,
    Report,
    build_report,
    match_users,
    parse_ids,
    period_for_label,
    period_label,
    to_xlsx,
)
from app.modules.lifecycle.attendance_input import MAX_FILE_BYTES, extract, rows_from_file, rows_from_text
from app.modules.lifecycle.id_suggest import failed_sources
from app.modules.lifecycle.models import AttendanceDraft, Snapshot
from app.modules.lifecycle.normalize import id_key
from app.modules.lifecycle.parsing import name_key
from app.modules.lifecycle.queries import latest_run
from app.modules.lifecycle.settings import MODULE_ID, main_biostar
from app.modules.lifecycle.settings import load as load_settings

router = APIRouter(tags=["lifecycle"])
export_perm = require("lifecycle.attendance.export")
manage_perm = require("lifecycle.settings.manage")


async def view_settings_perm(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    """Settings are readable by whoever configures them or sends the mails (`require` demands all codes)."""
    if not (user.has("lifecycle.settings.manage") or user.has("lifecycle.attendance.send")):
        raise PermissionDenied("Bạn không có quyền thực hiện thao tác này.")
    return user


log = get_logger(__name__)
# Not-found IDs sent back in a header for the on-screen result (the full list is in the file's Ghi chú sheet).
SHOWN_NOT_FOUND = 50


def collision_headers(report: Report) -> dict[str, str]:
    """Last-5-digit clashes: how many and which Mã NV were left out (details in the Ghi chú sheet)."""
    return {
        "X-Collisions": str(len(report.collisions)),
        "X-Collision-Ids": ",".join(sorted(report.unresolved)[:SHOWN_NOT_FOUND]),
    }


class AttendanceIn(BaseModel):
    employee_ids: str = Field(min_length=1, max_length=20000)  # pasted list
    date_from: date
    date_to: date


@router.post("/attendance/parse")
async def parse_employee_list(
    file: UploadFile | None = File(None),
    text: str = Form("", max_length=200_000),
    _: CurrentUser = Depends(export_perm),
) -> dict[str, Any]:
    """Recognise the employees in HR's file or pasted table, for review before the report. Nothing is stored."""
    if file is not None and file.filename:
        data = await file.read(MAX_FILE_BYTES + 1)
        rows = await asyncio.to_thread(rows_from_file, file.filename, data)
    else:
        rows = rows_from_text(text)
    parsed = extract(rows)
    if not parsed.items:
        raise AppError(
            "Không nhận diện được Mã NV nào. Kiểm tra bảng có cột “Mã NV” hoặc mã 4–8 chữ số.",
            code="no_employee_ids",
        )
    return {"items": parsed.items[:MAX_EMPLOYEES], "total": len(parsed.items), "skipped": parsed.skipped,
            "column": parsed.header, "max": MAX_EMPLOYEES}  # fmt: skip


@router.get("/attendance/status")
async def attendance_status(
    _: CurrentUser = Depends(export_perm), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Whether the main BioStar can be opened, checked when the page opens (nothing is read from BioStar)."""
    try:
        await open_connection(session, "biostar", Purpose.READ, **main_biostar(await load_settings(session)))
    except AppError as exc:
        return {"ready": False, "message": exc.message}
    return {"ready": True, "message": None}


class PreviewIn(BaseModel):
    employee_ids: str = Field(min_length=1, max_length=20000)


@router.post("/attendance/preview")
async def preview_employees(
    body: PreviewIn, _: CurrentUser = Depends(export_perm), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Who the pasted IDs are in the latest synced SDP / BioStar data (last 5 digits). Nothing is read live."""
    ids = parse_ids(body.employee_ids)
    if not ids or len(ids) > MAX_EMPLOYEES or any(len(e) > 20 for e in ids):
        raise AppError(f"Nhập từ 1 đến {MAX_EMPLOYEES} Mã NV hợp lệ.", code="bad_employee_ids")
    run = await latest_run(session)
    if run is None:
        return {"synced_at": None, "failed_sources": [], "items": []}
    snaps = (
        await session.scalars(
            select(Snapshot).where(
                Snapshot.run_id == run.id, Snapshot.system.in_(["sdp_user", "biostar_user"])
            )
        )
    ).all()
    sdp_by_key: dict[str, list[str]] = {}
    for s_ in snaps:
        if s_.system == "sdp_user" and s_.data.get("employee_id"):
            sdp_by_key.setdefault(id_key(s_.data["employee_id"]), []).append(s_.data.get("name") or "")
    bs_users = [s_.data for s_ in snaps if s_.system == "biostar_user"]
    clash = Report(ids, today_vn(), today_vn())
    by_user = match_users(ids, bs_users, clash)  # one pass over all users
    users_by_id = {str(u.get("user_id")): u for u in bs_users}
    bs_by_emp: dict[str, list[dict[str, Any]]] = {}
    for uid, emp in by_user.items():
        u = users_by_id[uid]
        bs_by_emp.setdefault(emp, []).append(
            {
                "name": u.get("name") or "",
                "user_id": u.get("user_id"),
                "source": u.get("source"),
                "active": bool(u.get("active")),
            }
        )
    sdp_failed, bs_failed = failed_sources(run.errors)
    items = []
    for emp in ids:
        sdp_names = sdp_by_key.get(id_key(emp))
        sdp_name = sdp_names[0] if sdp_names else None
        bs = bs_by_emp.get(emp, [])
        if emp in clash.unresolved:  # last 5 digits shared with another ID / BioStar user: nobody is matched
            status = "collision"
        elif bs and sdp_names:
            keys = {name_key(n) for n in sdp_names}
            status = "ok" if any(name_key(b["name"]) in keys for b in bs) else "name_differs"
        elif bs:
            status = "unknown" if sdp_failed else "biostar_only"
        elif sdp_names:
            status = "unknown" if bs_failed else "sdp_only"
        else:
            status = "unknown" if bs_failed or sdp_failed else "not_found"
        items.append({"employee_id": emp, "sdp_name": sdp_name, "biostar": bs, "status": status})
    return {
        "synced_at": run.finished_at,
        "failed_sources": [str(k) for k in run.errors if str(k).startswith(("biostar", "sdp"))],
        "items": items,
    }


@router.post("/attendance/export")
async def export_attendance(
    body: AttendanceIn,
    user: CurrentUser = Depends(export_perm),
    session: AsyncSession = Depends(get_session),
) -> Response:
    ids = parse_ids(body.employee_ids)
    if not ids or len(ids) > MAX_EMPLOYEES or any(len(e) > 20 for e in ids):
        raise AppError(f"Nhập từ 1 đến {MAX_EMPLOYEES} Mã NV hợp lệ.", code="bad_employee_ids")
    if body.date_to < body.date_from or (body.date_to - body.date_from).days >= MAX_DAYS:
        raise AppError(f"Khoảng thời gian không hợp lệ (tối đa {MAX_DAYS} ngày).", code="bad_period")
    if body.date_from > today_vn():
        raise AppError("Ngày bắt đầu ở tương lai.", code="bad_period")

    report = await build_report(session, ids, body.date_from, body.date_to)

    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.attendance_exported",
        system_type="biostar",
        message=f"{len(ids)} Mã NV, {body.date_from:%d/%m/%Y}–{body.date_to:%d/%m/%Y}, {len(report.scans)} lượt quẹt",
    )
    await session.commit()
    name = f"cham-cong-{body.date_from:%Y%m%d}-{body.date_to:%Y%m%d}.xlsx"
    return Response(
        to_xlsx(report, await logo_bytes(session)),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Requested": str(len(ids)),
            "X-Not-Found": str(len(report.not_found)),
            "X-Not-Found-Ids": ",".join(report.not_found[:SHOWN_NOT_FOUND]),
            **collision_headers(report),
            "X-Read-Ok": str(report.read_ok),
            "X-Read-Errors": str(len(report.errors)),
            # Header values are latin-1: the (Vietnamese) reasons travel percent-encoded, one per line.
            "X-Read-Error-Detail": quote("\n".join(report.errors)[:1500]),
            "X-Source-Detail": quote("\n".join(report.sources)[:1500]),
        },
    )


# ---------------------------------------------------------------- attendance groups
@router.get("/attendance/settings")
async def get_attendance_settings(
    _: CurrentUser = Depends(view_settings_perm), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    return (await attendance_groups.load(session)).model_dump(mode="json")


def _bad_group(i: int, msg: str, code: str) -> AppError:
    return AppError(
        "Cấu hình không hợp lệ.",
        code=code,
        details=[{"loc": ["groups", str(i), "biostar_groups"], "msg": msg}],
    )


async def _check_tree_overlaps(session: AsyncSession, body: dict[str, Any]) -> None:
    """With a BioStar group tree: no root group, no NEW overlap (existing ones stay editable). Else name check only."""
    try:
        new = attendance_groups.AttendanceSettings.model_validate(body)
    except ValidationError:
        return  # save_settings reports the field errors
    run = await attendance_groups.latest_full_biostar_run(session)
    tree = (await attendance_groups.snapshot_tree(session, run))[1] if run else None
    if tree is None:
        return
    old = await attendance_groups.load(session)
    had = {g.id: set(g.biostar_groups) for g in old.groups}  # a root already saved stays editable (K4)
    for i, g in enumerate(new.groups):
        if any(s not in had.get(g.id, ()) and bt.is_root_selector(tree, s) for s in g.biostar_groups):
            raise _bad_group(i, "Không chọn nhóm gốc (gồm mọi người).", "invalid_settings")
    by_id = {g.id: (i, g) for i, g in enumerate(new.groups)}
    pairs = [[(g.id, g.biostar_groups) for g in st.groups] for st in (old, new)]
    for o in bt.new_overlaps(pairs[0], pairs[1], tree):
        # same_node: the later group's selector repeats a node; parent_child: the child's group sits under another
        bad, holder = (
            (o.other_group_id, o.group_id) if o.kind == "same_node" else (o.group_id, o.other_group_id)
        )
        anc = {o.node, *bt.ancestors(tree, o.node)}
        sel = next(s for s in by_id[holder][1].biostar_groups if bt.resolve(tree, s) & anc)
        raise _bad_group(
            by_id[bad][0],
            f"“{o.selector.removeprefix(bt.PREFIX)}” đã nằm trong “{sel}” của nhóm “{by_id[holder][1].name}”.",
            "group_overlap",
        )


@router.put("/attendance/settings")
async def put_attendance_settings(
    body: dict[str, Any],
    user: CurrentUser = Depends(manage_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Saved under its own key (audited by the core settings service); nothing is re-parsed."""
    if pid := body.get("smtp_profile_id"):
        try:
            profile = await session.get(ConnectionProfile, uuid.UUID(str(pid)))
        except ValueError:
            profile = None
        if profile is None or profile.system_type != "smtp":
            raise AppError(
                "Kết nối SMTP đã chọn không tồn tại hoặc không phải SMTP.", code="bad_smtp_profile"
            )
    await _check_tree_overlaps(session, body)
    known = body.pop("known_group_ids", None)  # ids the client saw: a group added meanwhile must not vanish
    before = {g.id for g in (await attendance_groups.load(session)).groups}
    sent_ids = {g.get("id") for g in body.get("groups") or [] if isinstance(g, dict)}
    if known is not None and before - set(known) - sent_ids:
        raise Conflict(
            "Cấu hình nhóm vừa được người khác thay đổi – tải lại trang rồi thử lại.", code="settings_changed"
        )
    saved = await save_settings(
        session,
        user.actor,
        MODULE_ID,
        attendance_groups.SETTINGS_KEY,
        attendance_groups.AttendanceSettings,
        body,
    )
    await attendance_drafts.cancel_unsent(session, user.actor, before - {g.id for g in saved.groups})
    await session.commit()
    return saved.model_dump(mode="json")


@router.get("/attendance/groups")
async def attendance_group_members(
    _: CurrentUser = Depends(export_perm), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    # Recipients are included: export users are internal staff and the e-mail needs them.
    return await attendance_groups.group_members(session, await attendance_groups.load(session))


class GroupExportIn(BaseModel):
    period: str = Field(pattern=r"^(0[1-9]|1[0-2])/\d{4}$")  # MM/yyyy = the period ending on the 25th


@router.post("/attendance/groups/{group_id}/export")
async def export_group_attendance(
    group_id: str,
    body: GroupExportIn,
    user: CurrentUser = Depends(export_perm),
    session: AsyncSession = Depends(get_session),
) -> Response:
    settings = await attendance_groups.load(session)
    group = next((g for g in settings.groups if g.id == group_id), None)
    if group is None:
        raise NotFound("Không tìm thấy nhóm chấm công.")
    month, year = (int(x) for x in body.period.split("/"))
    attendance_drafts.period_end_of(body.period)  # range check
    date_from, date_to = period_for_label(year, month)
    data = await attendance_groups.group_members(session, settings)
    if data["error"]:
        raise AppError(data["error"] + " – chưa xác định được thành viên nhóm.", code="no_member_snapshot")
    members = next(g for g in data["groups"] if g["id"] == group_id)
    if members["too_large"]:
        raise AppError(
            f"Nhóm có hơn {MAX_EMPLOYEES} nhân sự – tách nhóm trước khi xuất.", code="group_too_large"
        )
    ids = list(dict.fromkeys(m["employee_id"] for m in members["members"]))
    if not ids:
        raise AppError("Nhóm chưa có nhân sự nào theo dữ liệu đồng bộ BioStar.", code="group_empty")
    report = await build_report(session, ids, date_from, date_to)
    synced = data["synced_at"].astimezone(TZ)
    report.notes += [
        f"Thành viên theo nhóm BioStar ({', '.join(group.biostar_groups)}) tại {synced:%d/%m/%Y %H:%M}.",
        *([attendance_groups.TREE_WARNING] if data["tree_missing"] else []),
        *(
            f"Không còn hoạt động trên BioStar: {m['employee_id']} – {m['name']}"
            for m in members["members"]
            if not m["active"]
        ),
    ]
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.attendance_group_exported",
        system_type="biostar",
        message=f"Nhóm {group.name}, kỳ {body.period}: {len(ids)} Mã NV, {len(report.scans)} lượt quẹt",
    )
    await session.commit()
    name = attendance_drafts.file_name(group.name, date_to)
    return Response(
        to_xlsx(report, await logo_bytes(session)),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Requested": str(len(ids)),
            "X-Not-Found": str(len(report.not_found)),
            **collision_headers(report),
            "X-Read-Errors": str(len(report.errors)),
            "X-Read-Error-Detail": quote("\n".join(report.errors)[:1500]),
        },
    )


# ---------------------------------------------------------------- mail drafts
send_perm = require("lifecycle.attendance.send")
PeriodQ = Query(pattern=r"^(0[1-9]|1[0-2])/\d{4}$")  # MM/yyyy = the period ending on the 25th


def draft_json(
    d: AttendanceDraft | None,
    group: attendance_groups.AttendanceGroup,
    label: str,
    can_send: bool,
    names: dict[str, str] | None = None,
) -> dict[str, Any]:
    recipients: dict[str, Any]
    if d is None:
        recipients = {"to": group.to, "cc": group.cc, "rejected": []}
    else:
        unsent = d.status not in ("sent", "sending", "cancelled")  # a resend re-reads the configuration
        to, cc = (group.to, group.cc) if unsent else (d.to, d.cc)
        recipients = {"to": to, "cc": cc, "subject": d.subject, "rejected": d.rejected}
    if not can_send:  # least privilege: addresses and subject only for whoever may send
        recipients = {"to_count": len(recipients["to"]), "cc_count": len(recipients["cc"])}
    if d is None:
        return {"id": None, "group_id": group.id, "group_name": group.name, "period": label, "status": "none",
                "has_file": False, "warnings": [], "employee_count": 0, "missing_count": 0, **recipients}  # fmt: skip
    return {
        "id": str(d.id), "group_id": d.group_id, "group_name": group.name, "period": label, "status": d.status,
        "status_detail": d.status_detail, "employee_count": d.employee_count, "missing_count": d.missing_count,
        "warnings": d.warnings, **recipients,
        "body": d.body if can_send else None, "synced_at": d.synced_at, "created_at": d.created_at,
        "updated_at": d.updated_at,
        "downloaded_at": d.downloaded_at, "sent_at": d.sent_at, "sent_via": d.sent_via,
        "has_file": d.file_id is not None, "filename": d.filename,
        "sent_by_name": (names or {}).get(d.sent_by or "") if can_send else None,
    }  # fmt: skip


async def drafts_for(session: AsyncSession, user: CurrentUser, label: str) -> list[dict[str, Any]]:
    """Every configured group with its draft for the period (or status ``none``)."""
    end = attendance_drafts.period_end_of(label)
    await attendance_mail.expire_stale_sending(session)
    groups = (await attendance_groups.load(session)).groups
    rows = {
        d.group_id: d
        for d in await session.scalars(select(AttendanceDraft).where(AttendanceDraft.period_end == end))
    }
    can_send = user.has("lifecycle.attendance.send")
    names = await attendance_mail.names_by_upn(session, {d.sent_by for d in rows.values() if d.sent_by})
    return [draft_json(rows.get(g.id), g, label, can_send, names) for g in groups]


@router.get("/attendance/drafts")
async def list_drafts(
    period: str = PeriodQ,
    user: CurrentUser = Depends(export_perm),
    session: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    return await drafts_for(session, user, period)


class ComposeIn(BaseModel):
    period: str = Field(pattern=r"^(0[1-9]|1[0-2])/\d{4}$")
    group_ids: list[Annotated[str, StringConstraints(pattern=attendance_groups.GROUP_ID)]] | None = Field(
        default=None, max_length=30
    )
    force: bool = False  # re-compose drafts whose file was already downloaded


@router.post("/attendance/drafts/compose")
async def compose_drafts(
    body: ComposeIn, user: CurrentUser = Depends(send_perm), session: AsyncSession = Depends(get_session)
) -> list[dict[str, Any]]:
    await attendance_drafts.compose(
        session, user.actor, attendance_drafts.period_end_of(body.period), body.group_ids,
        users_cache={}, force=body.force,
    )  # fmt: skip
    return await drafts_for(session, user, body.period)


async def _editable(session: AsyncSession, draft_id: uuid.UUID) -> AttendanceDraft:
    d = await session.get(AttendanceDraft, draft_id, with_for_update=True)
    if d is None:
        raise NotFound("Không tìm thấy bản nháp.")
    if d.status not in attendance_drafts.EDITABLE:
        raise Conflict("Bản nháp đã gửi, đang gửi hoặc đã huỷ – không sửa được.", code="draft_not_editable")
    return d


class DraftPatch(BaseModel):
    model_config = {"extra": "forbid"}  # To / CC come from the group configuration only

    subject: str | None = Field(default=None, min_length=1, max_length=300, pattern=r"^[^\r\n]+$")
    body: str | None = Field(default=None, min_length=1, max_length=20000)


@router.patch("/attendance/drafts/{draft_id}")
async def patch_draft(
    draft_id: uuid.UUID,
    body: DraftPatch,
    user: CurrentUser = Depends(send_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    d = await _editable(session, draft_id)
    before = {"subject": d.subject, "body": d.body}
    if body.subject is not None:
        d.subject = body.subject
    if body.body is not None:
        d.body = body.body
    await record(
        session, actor=user.actor, module_id=MODULE_ID, action="lifecycle.attendance_draft_edited",
        target_type="attendance_draft", target_id=str(d.id), target_label=d.group_name,
        before=before, after={"subject": d.subject, "body": d.body},
    )  # fmt: skip
    await session.commit()
    await session.refresh(d)  # server-side updated_at
    group = next((g for g in (await attendance_groups.load(session)).groups if g.id == d.group_id), None)
    return draft_json(d, group, period_label(d.period_end), True) if group else {"id": str(d.id)}


@router.post("/attendance/drafts/{draft_id}/cancel")
async def cancel_draft(
    draft_id: uuid.UUID, user: CurrentUser = Depends(send_perm), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    d = await _editable(session, draft_id)
    d.status, d.status_detail = "cancelled", "Đã huỷ bởi người dùng."
    await record(
        session, actor=user.actor, module_id=MODULE_ID, action="lifecycle.attendance_draft_cancelled",
        target_type="attendance_draft", target_id=str(d.id), target_label=d.group_name,
        message=f"Nhóm {d.group_name}, kỳ {period_label(d.period_end)}",
    )  # fmt: skip
    await session.commit()
    return {"id": str(d.id), "status": d.status}


def _xlsx_response(data: bytes, name: str, synced: Any) -> Response:
    return Response(
        data,
        media_type=attendance_drafts.XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Data-At": synced.isoformat() if synced else "",
        },
    )


@router.get("/attendance/drafts/files.zip")
async def drafts_zip(
    period: str = PeriodQ,
    user: CurrentUser = Depends(export_perm),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """The Excel files of the period's drafts (what the mails carry), not a fresh export."""
    end = attendance_drafts.period_end_of(period)
    rows = (
        await session.scalars(
            select(AttendanceDraft)
            .where(
                AttendanceDraft.period_end == end,
                AttendanceDraft.file_id.is_not(None),
                AttendanceDraft.status != "cancelled",
            )
            .order_by(AttendanceDraft.group_name)
        )
    ).all()
    if not rows:
        raise NotFound("Kỳ này chưa có bản nháp nào có file Excel.")
    buf = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for d in rows:
            assert d.file_id is not None
            _, data = await read_file(session, d.file_id)
            name = d.filename
            while name in used:  # two group names can share a slug
                name = f"{len(used)}_{d.filename}"
            used.add(name)
            zf.writestr(name, data)
    await record(
        session, actor=user.actor, module_id=MODULE_ID, action="lifecycle.attendance_drafts_zipped",
        message=f"Kỳ {period}: {len(rows)} file",
    )  # fmt: skip
    await session.commit()
    return Response(
        buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="ChamCong_{end:%Y-%m}.zip"'},
    )


@router.get("/attendance/drafts/{draft_id}/file")
async def draft_file(
    draft_id: uuid.UUID,
    user: CurrentUser = Depends(export_perm),
    session: AsyncSession = Depends(get_session),
) -> Response:
    d = await session.get(AttendanceDraft, draft_id)
    if d is None or d.file_id is None:
        raise NotFound("Bản nháp chưa có file Excel.")
    _, data = await read_file(session, d.file_id)
    await record(
        session, actor=user.actor, module_id=MODULE_ID, action="lifecycle.attendance_draft_file_downloaded",
        target_type="attendance_draft", target_id=str(d.id), target_label=d.group_name,
        message=f"Nhóm {d.group_name}, kỳ {period_label(d.period_end)}",
    )  # fmt: skip
    await session.commit()
    return _xlsx_response(data, d.filename, d.synced_at)


async def _item(session: AsyncSession, user: CurrentUser, d: AttendanceDraft) -> dict[str, Any]:
    items = await drafts_for(session, user, period_label(d.period_end))
    if item := next((i for i in items if i["group_id"] == d.group_id), None):
        return item
    # group removed from the configuration: still return the full item
    ghost = attendance_groups.AttendanceGroup(
        id=d.group_id, name=d.group_name, biostar_groups=["-"], to=d.to, cc=d.cc
    )
    await session.refresh(d)  # server-side updated_at
    names = await attendance_mail.names_by_upn(session, {d.sent_by} if d.sent_by else set())
    return draft_json(d, ghost, period_label(d.period_end), user.has("lifecycle.attendance.send"), names)


class SendIn(BaseModel):
    confirm_resend: bool = False  # required to send again a draft whose result is unknown


@router.post("/attendance/drafts/{draft_id}/send")
async def send_draft(
    draft_id: uuid.UUID,
    body: SendIn | None = None,
    user: CurrentUser = Depends(send_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    sent = await attendance_mail.send(session, user, draft_id, bool(body and body.confirm_resend))
    return await _item(session, user, sent)


@router.post("/attendance/drafts/{draft_id}/eml")
async def draft_eml(
    draft_id: uuid.UUID, user: CurrentUser = Depends(send_perm), session: AsyncSession = Depends(get_session)
) -> Response:
    name, data = await attendance_mail.download_eml(session, user, draft_id)
    return Response(
        data,
        media_type="message/rfc822",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
    )


@router.post("/attendance/drafts/{draft_id}/mark-sent")
async def mark_draft_sent(
    draft_id: uuid.UUID, user: CurrentUser = Depends(send_perm), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    return await _item(session, user, await attendance_mail.mark_sent(session, user, draft_id))
