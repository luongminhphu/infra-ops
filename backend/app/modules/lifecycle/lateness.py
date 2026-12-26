"""One definition of a late Job and of an Offboard past its lock time, shared by the queue, alerts and metrics."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from app.core.workflow.models import Job
from app.modules.lifecycle.offboard_lock import ACCOUNT_STEPS, lock_time
from app.modules.lifecycle.settings import LifecycleSettings

LOCK_GRACE = timedelta(minutes=5)  # the worker needs a few ticks


def effective(job: Job) -> date | None:
    raw = job.params.get("effective_date")
    return date.fromisoformat(raw) if raw else None


def is_late(job: Job, s: LifecycleSettings, today: date) -> bool:
    """Open, waiting on a person, and past the time allowed after its effective date. Collecting assets and
    signing come after the last working day, so an offboard gets the asset return days."""
    eff = effective(job)
    if eff is None or job.status not in ("draft", "waiting", "failed"):
        return False
    if job.workflow_key == "lifecycle.asset_debt":  # its effective date is the deadline a Supervisor set
        return today > eff
    offboard = job.workflow_key == "lifecycle.offboard"
    return today > eff + timedelta(days=s.kpi_assets_days if offboard else s.onboard_grace_days)


def lock_overdue(job: Job, now: datetime, grace: timedelta = LOCK_GRACE) -> bool:
    """Well past the lock time with an account or door lock still not performed. ``account_disable`` keeps its
    before_state only once AD is locked: waiting for Entra to follow is not late, giving up on it is
    (the cloud account may still be enabled)."""
    at = lock_time(job.params, effective(job))
    return (
        at is not None
        and at + grace <= now
        and any(
            (
                s.key in ACCOUNT_STEPS
                and s.status not in ("done", "verify")
                and not (s.key == "account_disable" and s.before_state is not None and s.status != "failed")
            )
            or (s.key == "biostar_offboard" and s.status not in ("done", "verify", "skipped"))
            for s in job.steps
        )
    )
