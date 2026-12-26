"""Urgent e-mail: every ``AlertSource`` item goes at once to everyone holding its permission, once per key.

Rows of ``core_notification_sent`` (channel "alert") are committed BEFORE sending. An ``aborted`` row (relay
broken) is claimable again after ``RETRY``; a ``pending`` row (crash or timeout: delivery unknown) is retried
exactly once, because a lost safety alert is worse than a duplicate. ``sent`` / ``failed`` are final.
"""

from __future__ import annotations

import hashlib
import html
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import User
from app.core.connections.service import open_connection
from app.core.connectors import smtp
from app.core.connectors.base import Purpose
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.mail.service import shared_smtp_profile
from app.core.modules.manifest import AlertSource
from app.core.modules.registry import get_registry
from app.core.notifications import service
from app.core.notifications.models import NotificationSent
from app.core.rbac.service import permissions_for_user

log = get_logger(__name__)

CHANNEL = "alert"
RETRY = timedelta(minutes=30)
MAX_LINES = 20
FOOTER = "Thư tự động từ infra-ops, gửi cho người có quyền nhận cảnh báo khẩn."


def _slot(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16]


async def _people(session: AsyncSession) -> list[tuple[User, set[str]]]:
    """Active users with an e-mail address, each with their effective permissions."""
    users = await session.scalars(
        select(User)
        .where(User.is_active.is_(True), User.email.is_not(None), User.email != "")
        .order_by(User.id)
    )
    return [(u, await permissions_for_user(session, u.id, get_registry())) for u in users.all()]


async def recipients(session: AsyncSession, permission: str) -> list[User]:
    """Who an alert needing ``permission`` is mailed to (digest opt-in is not required)."""
    return [u for u, perms in await _people(session) if permission in perms]


async def _collect(
    session: AsyncSession, now: datetime
) -> tuple[list[tuple[AlertSource, dict[str, dict[str, Any]]]], list[str]]:
    """Items per source, and the keys of the sources that could not be read."""
    out, broken = [], []
    for module in get_registry().modules:
        for source in module.alerts:
            try:
                async with session.begin_nested():  # a failing source must not poison the others
                    items = {str(i["key"]): i for i in await source.load(session, now)}
            except Exception:
                log.exception("alert_source_failed", source=source.key)
                broken.append(source.key)
                continue
            if items:
                out.append((source, items))
    return out, broken


async def _handled(session: AsyncSession, user_id: uuid.UUID, keys: list[str]) -> set[str]:
    """Keys already settled for this person: an old open item must not cost writes on every run."""
    slots = {_slot(k): k for k in keys}
    rows = await session.scalars(
        select(NotificationSent.slot).where(
            NotificationSent.user_id == user_id,
            NotificationSent.channel == CHANNEL,
            NotificationSent.status.in_(("sent", "failed")),
            NotificationSent.slot.in_(slots),
        )
    )
    return {slots[r] for r in rows}


async def _claim(session: AsyncSession, user_id: uuid.UUID, key: str, now: datetime) -> uuid.UUID | None:
    """Pending log row for (person, key), or None when already handled. The caller commits before sending."""
    slot = _slot(key)
    row_id = await session.scalar(
        insert(NotificationSent)
        .values(
            id=uuid.uuid4(),
            user_id=user_id,
            channel=CHANNEL,
            slot=slot,
            item_key=key[:256],
            status="pending",
            created_at=now,
        )
        .on_conflict_do_nothing()
        .returning(NotificationSent.id)
    )
    if row_id is not None:
        return row_id
    mine = and_(
        NotificationSent.user_id == user_id,
        NotificationSent.channel == CHANNEL,
        NotificationSent.slot == slot,
    )
    cutoff = now - RETRY
    for stale, mark in (
        (and_(NotificationSent.status == "aborted", NotificationSent.sent_at <= cutoff), None),
        (
            and_(
                NotificationSent.status == "pending",
                NotificationSent.created_at <= cutoff,
                NotificationSent.error_code.is_(None),
            ),
            "retried",
        ),
    ):
        row_id = await session.scalar(
            update(NotificationSent)
            .where(mine, stale)
            .values(status="pending", error_code=mark, created_at=now)
            .returning(NotificationSent.id)
        )
        if row_id is not None:
            return row_id
    return None


def build_mail(
    display_name: str, title: str, items: list[dict[str, Any]], base_url: str
) -> tuple[str, str, str]:
    """(subject, plain text, html). The subject carries the source title only: no personal data."""
    lines = [service.mail_row(i, base_url) for i in items[:MAX_LINES]]
    more = len(items) - len(lines)
    if more > 0:
        lines.append((f"- và {more} việc khác", f"<li>và {more} việc khác</li>"))
    text = [f"Chào {display_name},", "", f"{title}:", "", *(t for t, _ in lines), "", FOOTER]
    body = (
        f"<p>Chào {html.escape(display_name)},</p><p>{html.escape(title)}:</p>"
        f"<ul>{''.join(r for _, r in lines)}</ul><p><small>{FOOTER}</small></p>"
    )
    return f"infra-ops – Khẩn: {title}", "\n".join(text), body


async def run(session: AsyncSession, now: datetime | None = None) -> dict[str, Any]:
    """Scheduled task body; idempotent thanks to the per-key claim."""
    now = now or datetime.now(UTC)
    cfg = await service.load(session)
    if not cfg.enabled:
        return {"enabled": False}
    found, broken = await _collect(session, now)
    summary: dict[str, Any] = {"items": sum(len(i) for _, i in found)}
    if broken:
        summary["source_errors"] = broken
    if not found:
        return summary
    shared = await shared_smtp_profile(session)
    if shared is None:
        log.warning("alerts_smtp_unavailable", code="no_smtp")
        return {**summary, "error": "no_smtp"}
    try:
        _, ctx = await open_connection(session, "smtp", Purpose.WRITE, profile_id=shared.id)
    except AppError as exc:
        log.warning("alerts_smtp_unavailable", code=exc.code)
        return {**summary, "error": exc.code}
    # plain values: the commits below must not depend on ORM instances staying loaded
    people = [(u.id, str(u.email), u.display_name, perms) for u, perms in await _people(session)]
    wanted = {s.permission for s, _ in found}
    summary |= {"recipients": sum(bool(wanted & p[3]) for p in people), "sent": 0, "failed": 0}
    for source, items in found:
        for uid, to, name, perms in people:
            if source.permission not in perms:
                continue
            handled = await _handled(session, uid, list(items))
            new = [(key, item) for key, item in items.items() if key not in handled]
            claimed = [(await _claim(session, uid, key, now), item) for key, item in new]
            claimed = [(row_id, item) for row_id, item in claimed if row_id is not None]
            await session.commit()
            if not claimed:
                continue
            subject, text, body = build_mail(name, source.title, [i for _, i in claimed], cfg.app_base_url)
            error = await service.send_code(ctx, to=to, subject=subject, text=text, html=body)
            if error == "smtp_unknown":  # delivery unknown: rows stay pending
                summary["aborted"] = error
                return summary
            status = "aborted" if error in smtp.SYSTEM_CODES else "failed"
            for row_id, _ in claimed:
                await service._finish(session, row_id, error, status, now)
            await session.commit()
            if error in smtp.SYSTEM_CODES:  # relay is broken: do not hammer it for the others
                summary["aborted"] = error
                return summary
            summary["failed" if error else "sent"] += 1
    return summary
