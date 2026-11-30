"""Scheduled clean-up of dry-run jobs: 14 days cancel, 30 days delete, real jobs never touched."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.core.audit.models import AuditLog
from app.core.db import get_sessionmaker
from app.core.errors import NotFound
from app.core.storage.models import StoredFile
from app.core.storage.service import get_storage, save_file
from app.core.workflow.dry_run_cleanup import run
from app.core.workflow.models import Job, JobEvidence, JobStep

STATUSES = ("draft", "scheduled", "running", "waiting", "completed", "cancelled", "failed")


def _job(*, dry: bool, status: str) -> Job:
    return Job(
        workflow_key="lifecycle.onboard",
        module_id="lifecycle",
        status=status,
        subject_key="009902",
        subject_label="ZZCLEAN",
        idempotency_key=f"test:clean:{uuid.uuid4()}",
        params={},
        created_by="test",
        dry_run=dry,
        steps=[JobStep(seq=1, key="check_request", title="Kiểm tra", kind="auto", status="pending")],
        evidence=[],
        assignments=[],
    )


async def _seed(
    *, dry: bool, status: str, days: int, file: bool = False
) -> tuple[uuid.UUID, uuid.UUID | None]:
    async with get_sessionmaker()() as s:
        job = _job(dry=dry, status=status)
        fid = None
        if file:
            f = await save_file(s, b"proof", "p.txt", "text/plain", "test")
            fid = f.id
            job.evidence = [JobEvidence(step_key="check_request", kind="file", file_id=fid, created_by="t")]
        s.add(job)
        await s.commit()
        await s.execute(
            update(Job)
            .where(Job.id == job.id)
            .values(updated_at=datetime.now(UTC) - timedelta(days=days))
            .execution_options(include_dry_run=True)
        )
        await s.commit()
        return job.id, fid


async def _state(job_id: uuid.UUID) -> str | None:
    async with get_sessionmaker()() as s:
        return await s.scalar(
            select(Job.status).where(Job.id == job_id).execution_options(include_dry_run=True)
        )


async def _run() -> dict:  # type: ignore[type-arg]
    async with get_sessionmaker()() as s:
        return await run(s)


async def test_cancels_abandoned_and_deletes_finished_dry_runs_only(app) -> None:  # type: ignore[no-untyped-def]
    old_open = {st: (await _seed(dry=True, status=st, days=15))[0] for st in STATUSES[:4]}
    fresh_open = (await _seed(dry=True, status="waiting", days=13))[0]
    old_done = {st: (await _seed(dry=True, status=st, days=31, file=True)) for st in STATUSES[4:]}
    fresh_done = (await _seed(dry=True, status="completed", days=29))[0]
    real = {st: (await _seed(dry=False, status=st, days=400))[0] for st in STATUSES}
    key = None
    async with get_sessionmaker()() as s:
        fid = old_done["completed"][1]
        key = (await s.get(StoredFile, fid)).storage_key  # type: ignore[union-attr]
        audits_before = len(
            (await s.scalars(select(AuditLog.id).where(AuditLog.action == "workflow.dry_run_cleanup"))).all()
        )

    out = await _run()

    assert out["cancelled"] >= 4 and out["deleted"] >= 3 and out["files"] >= 3
    for jid in old_open.values():
        assert await _state(jid) == "cancelled"
    assert await _state(fresh_open) == "waiting"
    assert await _state(fresh_done) == "completed"
    for jid, fid in old_done.values():
        assert await _state(jid) is None
        async with get_sessionmaker()() as s:
            assert await s.get(StoredFile, fid) is None
            assert not (await s.scalars(select(JobEvidence.id).where(JobEvidence.file_id == fid))).all()
    try:
        await get_storage().get(key)
        raise AssertionError("blob should be gone")
    except NotFound:
        pass
    for st, jid in real.items():
        assert await _state(jid) == st  # real jobs survive whatever their age/status
    async with get_sessionmaker()() as s:
        n = len(
            (await s.scalars(select(AuditLog.id).where(AuditLog.action == "workflow.dry_run_cleanup"))).all()
        )
        assert n == audits_before + 1
        await s.execute(
            Job.__table__.delete().where(
                Job.id.in_([*real.values(), *old_open.values(), fresh_open, fresh_done])
            )
        )
        await s.commit()


async def test_delete_batch_is_audited_even_if_blob_removal_fails(app, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.core.workflow import dry_run_cleanup

    jid, _ = await _seed(dry=True, status="completed", days=31, file=True)

    async def boom(keys):  # type: ignore[no-untyped-def]
        raise RuntimeError("fs")

    async def count() -> int:
        async with get_sessionmaker()() as s:
            return len(
                (
                    await s.scalars(select(AuditLog.id).where(AuditLog.action == "workflow.dry_run_delete"))
                ).all()
            )

    before = await count()
    monkeypatch.setattr(dry_run_cleanup, "delete_blobs", boom)
    try:
        await _run()
        raise AssertionError("expected the patched delete_blobs to fail")
    except RuntimeError:
        pass
    assert await _state(jid) is None  # the batch committed...
    assert await count() > before  # ...together with its audit record


async def test_locked_dry_run_is_skipped_without_error(app) -> None:  # type: ignore[no-untyped-def]
    jid, _ = await _seed(dry=True, status="running", days=20)
    async with get_sessionmaker()() as holder:
        await holder.scalar(
            select(Job).where(Job.id == jid).with_for_update().execution_options(include_dry_run=True)
        )
        await _run()  # must not block or raise
        assert await _state(jid) == "running"
        await holder.rollback()
    await _run()
    assert await _state(jid) == "cancelled"
    async with get_sessionmaker()() as s:
        await s.execute(Job.__table__.delete().where(Job.id == jid))
        await s.commit()
