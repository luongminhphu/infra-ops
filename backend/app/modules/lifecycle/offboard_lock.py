"""Offboard lock time: accounts and door access are locked at 17:30 (Vietnam) on the last working day.

One gate for every locking step. Before the lock time only the synced request is read; at the lock time SDP is
read live once, and any failure there falls back to the synced copy: it must never block the lock.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from ldap3.core.exceptions import LDAPCommunicationError, LDAPResponseTimeoutError

from app.core.connections.service import open_connection
from app.core.connectors import dryrun
from app.core.connectors.active_directory import AdError
from app.core.connectors.base import Purpose
from app.core.connectors.http import ConnectorHttpError
from app.core.connectors.sdp import SdpClient
from app.core.logging import get_logger
from app.core.timeutil import TZ
from app.core.workflow.definitions import StepContext, StepOutcome
from app.modules.lifecycle.models import LifecycleRequest
from app.modules.lifecycle.parsing import parse_rtr_description
from app.modules.lifecycle.settings import LifecycleSettings
from app.modules.lifecycle.settings import load as load_module_settings

log = get_logger(__name__)

LOCK_TIME = time(17, 30)
ACCOUNT_STEPS = ("account_disable", "account_lock_manual")
LOCK_STEPS = (*ACCOUNT_STEPS, "biostar_offboard")
LIVE_READ_TIMEOUT = 10


def _now() -> datetime:
    return datetime.now(TZ)


async def sdp_as_owner(ctx: StepContext, purpose: Purpose, call_timeout: float = 20.0) -> SdpClient:
    """SDP as the person responsible for the Job (its assignee, else whoever started it, else whoever created
    it): their own API key reads and writes, so SDP records who did the work. A job the sync drafted has no
    human creator, so the person who pressed "Bắt đầu" is the fallback."""
    who = ctx.job.assignee_user_id or ctx.job.started_by or ctx.job.created_by
    s = await load_module_settings(ctx.session)
    _, conn = await open_connection(
        ctx.session, "sdp", purpose, profile_id=s.sdp_profile_id, as_user=who, call_timeout=call_timeout
    )
    return SdpClient(conn)


def transient(exc: BaseException) -> bool:
    """Worth retrying (connection lost, timeout, busy, 5xx), as opposed to permission / configuration errors."""
    if isinstance(exc, AdError):  # the connector wraps the ldap3 / socket error: it stays in __context__
        cause = (LDAPCommunicationError, LDAPResponseTimeoutError, OSError)
        return isinstance(exc.__context__, cause) or exc.message.endswith((": busy", ": unavailable"))
    if isinstance(exc, ConnectorHttpError):
        return exc.status is None or exc.status == 429 or exc.status >= 500
    return isinstance(exc, OSError | TimeoutError)


def _date(iso: str | None) -> date | None:
    return date.fromisoformat(iso) if iso else None


def default_lock_time(eff: date | None) -> datetime | None:
    return datetime.combine(eff, LOCK_TIME, TZ) if eff else None


def lock_time(params: dict[str, Any], eff: date | None = None) -> datetime | None:
    """The time set on the Job while it belongs to the current last working day, else 17:30 of that day."""
    eff = eff or _date(params.get("effective_date"))
    lock = params.get("lock") or {}
    if lock.get("at") and (eff is None or lock.get("for") == eff.isoformat()):
        return datetime.fromisoformat(lock["at"])
    return default_lock_time(eff)


def fmt_at(at: datetime) -> str:
    return f"{at.astimezone(TZ):%H:%M %d/%m/%Y}"


def lock_line(params: dict[str, Any]) -> str:
    at = lock_time(params)
    return f"Giờ khoá: {fmt_at(at)}." if at else "Chưa có ngày làm cuối – đặt giờ khoá trong Job."


async def lock_gate(ctx: StepContext, s: LifecycleSettings, *, live: bool = True) -> StepOutcome | None:
    """None = lock now. ``live=False`` in API requests (no external calls there). Skipped in a dry run and once the step has written something (finish what it started)."""
    if dryrun.active() is not None or getattr(getattr(ctx, "job", None), "dry_run", False):
        return None
    if getattr(ctx.step, "before_state", None) is not None:
        return None
    rid = ctx.params.get("request_id")
    row = await ctx.session.get(LifecycleRequest, rid, populate_existing=True) if rid else None
    status = row.status if row else None
    eff = (row.effective_date if row else None) or _date(ctx.params.get("effective_date"))
    at = lock_time(ctx.params, eff)
    if live and rid and (at is None or _now() >= at):
        try:
            async with await sdp_as_owner(ctx, Purpose.READ, LIVE_READ_TIMEOUT) as c:
                req = await c.get_request(rid)
            status = (req.get("status") or {}).get("name") or status
            eff = parse_rtr_description(str(req.get("description") or ""), s).effective_date or eff
        except Exception as exc:  # including a missing personal key: the lock goes on with the synced copy
            log.warning("offboard_lock_live_read_failed", error=type(exc).__name__)
    if s.is_cancelled(status):
        return StepOutcome(
            "failed",
            f"Request #{ctx.params.get('request_display_id') or rid} đã huỷ trên SDP (“{status}”) – không khoá. "
            "Huỷ Job, hoặc mở lại request rồi chạy lại.",
        )
    if eff and eff.isoformat() != ctx.params.get("effective_date"):
        ctx.job.params = {**ctx.job.params, "effective_date": eff.isoformat()}  # plain JSONB: reassign
    at = lock_time(ctx.params, eff)
    if at is None:
        return StepOutcome("failed", "Request chưa có ngày làm cuối – đặt giờ khoá trong Job rồi chạy lại.")
    now = _now()
    if now >= at:
        return None
    # Look again every hour: the last working day can change on SDP.
    next_hour = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return StepOutcome("waiting", f"Hẹn khoá lúc {fmt_at(at)} (ngày làm cuối)", run_at=min(at, next_hour))
