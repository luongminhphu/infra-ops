"""Send, download (.eml) or mark as sent the attendance mail drafts.

Sending claims the draft first (status ``sending``, committed) so two clicks never send twice; a result the
server never confirmed (``smtp_unknown``) is kept as ``unknown`` and is never retried automatically.
To / Cc always come from the group's *current* configuration (the sender cannot change them).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import Actor, record
from app.core.auth.deps import CurrentUser
from app.core.auth.models import User
from app.core.connections.service import open_connection
from app.core.connectors import smtp
from app.core.connectors.base import Purpose
from app.core.errors import AppError, Conflict, NotFound
from app.core.logging import get_logger
from app.core.storage.service import read_file
from app.modules.lifecycle import attendance_groups
from app.modules.lifecycle.attendance import period_label
from app.modules.lifecycle.models import AttendanceDraft
from app.modules.lifecycle.settings import MODULE_ID

log = get_logger(__name__)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SENDABLE = {"draft", "failed"}
MANUAL = {"draft", "failed", "unknown"}  # may be downloaded as .eml / marked as sent by hand
UNKNOWN_DETAIL = (
    "Không rõ thư đã được máy chủ nhận chưa. Kiểm bản CC trong Hộp thư đến của bạn (hoặc hỏi người nhận) "
    "rồi bấm Đánh dấu đã gửi; chỉ gửi lại khi chắc chắn chưa nhận."
)
STALE_SENDING = timedelta(minutes=10)  # a worker killed mid-send leaves "sending" behind


async def expire_stale_sending(session: AsyncSession) -> None:
    """A draft stuck in ``sending`` (process died after the claim) becomes ``unknown``: a person decides."""
    rows = (
        await session.scalars(
            select(AttendanceDraft)
            .where(
                AttendanceDraft.status == "sending",
                AttendanceDraft.updated_at < datetime.now(UTC) - STALE_SENDING,
            )
            .with_for_update(skip_locked=True)
        )
    ).all()
    for d in rows:
        d.status, d.status_detail = "unknown", UNKNOWN_DETAIL
        await record(
            session, actor=Actor.system(), module_id=MODULE_ID, action="lifecycle.attendance_mail_sent",
            system_type="smtp", result="failure", after={"status": "unknown", "error": "sending_expired"},
            message=f"Nhóm {d.group_name}, kỳ {period_label(d.period_end)}: kẹt ở trạng thái đang gửi", **_target(d),
        )  # fmt: skip
    if rows:
        await session.commit()


async def _lock(session: AsyncSession, draft_id: uuid.UUID) -> AttendanceDraft:
    d = await session.get(AttendanceDraft, draft_id, with_for_update=True, populate_existing=True)
    if d is None:
        raise NotFound("Không tìm thấy bản nháp.")
    return d


async def _sync_recipients(session: AsyncSession, d: AttendanceDraft) -> None:
    """Take To / Cc from the group configuration as it is now (a deleted group cannot be mailed)."""
    group = next((g for g in (await attendance_groups.load(session)).groups if g.id == d.group_id), None)
    if group is None:
        raise Conflict("Nhóm chấm công đã bị xoá khỏi cấu hình – không gửi được.", code="group_deleted")
    d.group_name, d.to, d.cc = group.name, list(group.to), list(group.cc)


def _target(d: AttendanceDraft) -> dict[str, str]:
    return {"target_type": "attendance_draft", "target_id": str(d.id), "target_label": d.group_name}


async def send(
    session: AsyncSession, user: CurrentUser, draft_id: uuid.UUID, confirm_resend: bool = False
) -> AttendanceDraft:
    await expire_stale_sending(session)
    d = await _lock(session, draft_id)
    if d.status == "sending":
        raise Conflict("Bản nháp đang được gửi.", code="already_sending")
    resend = d.status == "unknown" and confirm_resend
    if not (d.status in SENDABLE or resend) or d.file_id is None:
        raise Conflict(
            "Bản nháp này không gửi được (đã gửi, đã huỷ hoặc chưa có file).", code="draft_not_sendable"
        )
    await _sync_recipients(session, d)
    if not d.to:
        raise AppError("Nhóm chưa có người nhận (To) – khai báo ở cấu hình nhóm.", code="no_recipients")
    profile_id = (await attendance_groups.load(session)).smtp_profile_id
    if profile_id is None:
        raise AppError(
            "Chọn kết nối SMTP ở Cấu hình module › BioStar › Nhóm chấm công.", code="no_smtp_profile"
        )
    u = await session.get(User, user.id)
    me = (u.email if u else None) or (user.upn if "@" in user.upn else None)
    if not me or not attendance_groups.EMAIL.match(me):
        raise AppError(
            "Tài khoản của bạn chưa có địa chỉ email hợp lệ (cần để người nhận trả lời và để bạn nhận bản CC). "
            "Dùng “Tải .eml” để gửi bằng Outlook.",
            code="sender_no_email",
        )
    _, ctx = await open_connection(
        session, "smtp", Purpose.WRITE, profile_id=profile_id
    )  # nothing claimed yet
    _, data = await read_file(session, d.file_id)
    to, cc = list(d.to), list(d.cc)
    if me.lower() not in {a.lower() for a in [*to, *cc]}:
        cc.append(me)  # the sender gets a copy (U10)
    subject, body, filename = d.subject, d.body, d.filename
    d.status, d.status_detail, d.sent_by = "sending", "", user.upn
    await record(
        session, actor=user.actor, module_id=MODULE_ID, action="lifecycle.attendance_mail_sending",
        system_type="smtp", after={"resend": True} if resend else None,
        message=f"Nhóm {d.group_name}, kỳ {period_label(d.period_end)}", **_target(d),
    )  # fmt: skip
    await session.commit()  # claim: a second request now sees "sending"

    status, detail, via, rejected, error = "unknown", UNKNOWN_DETAIL, "smtp", [], None
    try:
        rejected = await smtp.send_mail(
            ctx, to=to, cc=cc, reply_to=me, subject=subject, text=body, attachments=[(filename, data, XLSX)]
        )
        status, detail = "sent", ""
        total = len({a.lower() for a in [*to, *cc]})
        if {a.lower() for a in to} <= {str(r).lower() for r in rejected}:
            status, error = "failed", "to_rejected"
            detail = "Máy chủ từ chối mọi người nhận chính (To) – kiểm tra địa chỉ rồi gửi lại."
        elif rejected:
            detail = f"Gửi được {max(total - len(rejected), 0)}/{total} địa chỉ."
    except smtp.SmtpError as exc:
        error = exc.code
    except AppError as exc:  # refused before any connection (e.g. AUTH over an unencrypted channel)
        error = exc.code
    except Exception:  # outcome unknown once sending started
        log.exception("attendance_mail_send_failed")
        error = "smtp_unknown"
    if error and error not in ("smtp_unknown", "to_rejected"):
        status, detail = "failed", f"Gửi không thành công ({error}). Có thể gửi lại."
    rejected = [str(r) for r in rejected]

    d = await _lock(session, draft_id)
    d.status, d.status_detail, d.rejected = status, detail, rejected
    if status != "failed":
        d.sent_at, d.sent_via = datetime.now(UTC), via
    await record(
        session, actor=user.actor, module_id=MODULE_ID, action="lifecycle.attendance_mail_sent",
        system_type="smtp", result="failure" if status in ("failed", "unknown") else "success",
        after={"status": status, "to": to, "cc": cc, "filename": filename, "rejected": rejected, "error": error},
        message=f"Nhóm {d.group_name}, kỳ {period_label(d.period_end)}", **_target(d),
    )  # fmt: skip
    await session.commit()
    return d


def build_eml(d: AttendanceDraft, data: bytes) -> bytes:
    """Unsent draft (X-Unsent: Outlook opens it ready to send, no From) – same approach as offboard_review."""
    msg = EmailMessage(policy=policy.SMTP)
    msg["Subject"] = d.subject
    msg["To"] = ", ".join(d.to)
    if d.cc:
        msg["Cc"] = ", ".join(d.cc)
    msg["X-Unsent"] = "1"
    msg.set_content(d.body, cte="base64")
    maintype, _, subtype = XLSX.partition("/")
    msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=d.filename)
    return msg.as_bytes()


async def download_eml(session: AsyncSession, user: CurrentUser, draft_id: uuid.UUID) -> tuple[str, bytes]:
    await expire_stale_sending(session)
    d = await _lock(session, draft_id)
    if d.status not in MANUAL or d.file_id is None:
        raise Conflict("Bản nháp này không tải .eml được.", code="draft_not_sendable")
    await _sync_recipients(session, d)
    if not d.to:
        raise AppError("Nhóm chưa có người nhận (To) – khai báo ở cấu hình nhóm.", code="no_recipients")
    _, data = await read_file(session, d.file_id)
    eml = build_eml(d, data)
    d.downloaded_at, d.downloaded_by = datetime.now(UTC), user.upn
    await record(
        session, actor=user.actor, module_id=MODULE_ID, action="lifecycle.attendance_mail_downloaded",
        after={"to": d.to, "cc": d.cc, "filename": d.filename},
        message=f"Nhóm {d.group_name}, kỳ {period_label(d.period_end)}", **_target(d),
    )  # fmt: skip
    await session.commit()
    return d.filename.removesuffix(".xlsx") + ".eml", eml


async def mark_sent(session: AsyncSession, user: CurrentUser, draft_id: uuid.UUID) -> AttendanceDraft:
    await expire_stale_sending(session)
    d = await _lock(session, draft_id)
    if d.status not in MANUAL or not (d.downloaded_at or d.status == "unknown"):
        raise Conflict(
            "Chỉ đánh dấu đã gửi sau khi tải .eml hoặc khi chưa rõ kết quả gửi.", code="draft_not_markable"
        )
    d.sent_via = "manual" if d.status == "unknown" else "eml"
    d.status, d.status_detail, d.sent_at, d.sent_by = "sent", "", datetime.now(UTC), user.upn
    await record(
        session, actor=user.actor, module_id=MODULE_ID, action="lifecycle.attendance_mail_marked_sent",
        after={"via": d.sent_via}, message=f"Nhóm {d.group_name}, kỳ {period_label(d.period_end)}", **_target(d),
    )  # fmt: skip
    await session.commit()
    return d


async def names_by_upn(session: AsyncSession, upns: set[str]) -> dict[str, str]:
    if not upns:
        return {}
    rows = await session.execute(select(User.upn, User.display_name).where(User.upn.in_(upns)))
    return {u: n for u, n in rows if n}
