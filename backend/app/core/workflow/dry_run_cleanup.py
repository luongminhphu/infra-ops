"""Scheduled clean-up of dry-run ("Chạy thử") jobs: abandoned ones are cancelled, finished ones are deleted.

Every statement pins ``Job.dry_run.is_(True)`` explicitly: ``include_dry_run`` only means "also", so without
the predicate these queries would reach real jobs."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import Actor, record
from app.core.storage.service import delete_blobs, delete_file
from app.core.workflow import engine
from app.core.workflow.models import Job

CANCEL_AFTER = timedelta(days=14)
DELETE_AFTER = timedelta(days=30)
OPEN = ("draft", "scheduled", "running", "waiting")
DONE = ("completed", "cancelled", "failed")
BATCH = 200
REASON = "Tự huỷ: chạy thử bỏ dở quá 14 ngày"


def _stale(statuses: tuple[str, ...], age: timedelta) -> Any:
    return (
        select(Job.id)
        .where(Job.dry_run.is_(True), Job.status.in_(statuses), Job.updated_at < engine.now() - age)
        .order_by(Job.updated_at)
        .limit(BATCH)
        .execution_options(include_dry_run=True)
    )


async def _cancel_abandoned(session: AsyncSession) -> int:
    cancelled = 0
    skipped: set[UUID] = set()  # locked by someone else this run: do not retry them in the same run
    while True:
        ids = [i for i in (await session.scalars(_stale(OPEN, CANCEL_AFTER))).all() if i not in skipped]
        if not ids:
            return cancelled
        for job_id in ids:
            job = await session.scalar(
                select(Job)
                .where(Job.id == job_id, Job.dry_run.is_(True), Job.status.in_(OPEN))
                .where(Job.updated_at < engine.now() - CANCEL_AFTER)  # re-check under the lock
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True, include_dry_run=True)
            )
            if job is None:
                skipped.add(job_id)
                await session.rollback()
                continue
            await engine.cancel_job(session, Actor(None, "system"), job, REASON)
            await session.commit()
            cancelled += 1


async def _audit(session: AsyncSession, action: str, after: dict[str, int]) -> None:
    await record(session, actor=Actor(None, "system"), module_id="core", action=action, after=after)


async def _delete_finished(session: AsyncSession) -> tuple[int, int]:
    deleted = files = 0
    skipped: set[UUID] = set()
    while True:
        ids = [i for i in (await session.scalars(_stale(DONE, DELETE_AFTER))).all() if i not in skipped]
        if not ids:
            return deleted, files
        jobs = (
            await session.scalars(
                select(Job)
                .where(Job.id.in_(ids), Job.dry_run.is_(True), Job.status.in_(DONE))
                .where(Job.updated_at < engine.now() - DELETE_AFTER)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True, include_dry_run=True)
            )
        ).all()
        skipped |= set(ids) - {j.id for j in jobs}
        file_ids = [e.file_id for j in jobs for e in j.evidence if e.file_id is not None]
        for job in jobs:
            await session.delete(job)
        await session.flush()  # evidence rows go first (cascade), then the files they pointed at
        keys = [k for k in [await delete_file(session, f) for f in file_ids] if k]
        if jobs:  # audited in the batch's own transaction: a later failure cannot leave deletions unrecorded
            await _audit(session, "workflow.dry_run_delete", {"deleted": len(jobs), "files": len(keys)})
        await session.commit()
        await delete_blobs(keys)
        deleted += len(jobs)
        files += len(keys)
        if not jobs:  # everything left in this page is locked elsewhere
            return deleted, files


async def run(session: AsyncSession) -> dict[str, Any]:
    cancelled = await _cancel_abandoned(session)
    deleted, files = await _delete_finished(session)
    if cancelled:
        await _audit(session, "workflow.dry_run_cleanup", {"cancelled": cancelled})
        await session.commit()
    return {"cancelled": cancelled, "deleted": deleted, "files": files}
