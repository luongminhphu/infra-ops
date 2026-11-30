"""core.storage delete_file / delete_blobs, and their use when an attendance draft is re-composed."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
import respx
from sqlalchemy import func, select

from app.core.db import get_sessionmaker
from app.core.errors import NotFound
from app.core.storage.models import StoredFile
from app.core.storage.service import delete_blobs, delete_file, get_storage, save_file
from app.modules.lifecycle.models import AttendanceDraft
from tests.test_attendance import ev
from tests.test_attendance_drafts import D, S, _cfg, _seed, clean  # noqa: F401  (fixture)
from tests.test_attendance_group_export import _mock_bs
from tests.test_lifecycle_api import configured  # noqa: F401  (fixture)


async def _exists(file_id: uuid.UUID) -> bool:
    async with get_sessionmaker()() as s:
        return await s.get(StoredFile, file_id) is not None


async def _blob(key: str) -> bool:
    try:
        await get_storage().get(key)
    except NotFound:
        return False
    return True


async def test_delete_file_row_first_then_bytes() -> None:
    async with get_sessionmaker()() as s:
        f = await save_file(s, b"%PDF-1 delete me", "x.pdf", "application/pdf", "t@x")
        await s.commit()
        fid, key = f.id, f.storage_key
    async with get_sessionmaker()() as s:
        assert await delete_file(s, fid) == key
        assert await _blob(key)  # the bytes stay until the caller has committed
        await s.commit()
    assert not await _exists(fid) and await _blob(key)  # row gone, bytes still there until delete_blobs
    await delete_blobs([key])
    assert not await _blob(key)
    await delete_blobs([key])  # missing is fine
    async with get_sessionmaker()() as s:
        assert await delete_file(s, fid) is None


async def test_delete_file_referenced_by_fk_is_refused_and_transaction_survives() -> None:
    async with get_sessionmaker()() as s:
        used = await save_file(s, b"%PDF-1 used", "u.pdf", "application/pdf", "t@x")
        await s.commit()
    from app.modules.workload.models import PurchaseEvidence, PurchaseRequest

    async with get_sessionmaker()() as s:
        p = PurchaseRequest(
            kind="new",
            item="Chuột",
            quantity=1,
            reason="",
            status="proposed",
            created_by="t@x",
            source="manual",
        )
        s.add(p)
        await s.flush()
        s.add(
            PurchaseEvidence(
                purchase_id=p.id, file_id=used.id, filename="e.pdf", mime="application/pdf", created_by="t@x"
            )
        )
        await s.flush()
        before = await s.scalar(select(func.count()).select_from(StoredFile))
        loaded = await s.get(
            StoredFile, used.id
        )  # already in the session: must stay readable after the refusal
        assert await delete_file(s, used.id) is None
        assert loaded.filename == "u.pdf" and loaded.storage_key == used.storage_key  # no MissingGreenlet
        assert await s.scalar(select(func.count()).select_from(StoredFile)) == before  # session still usable
        await s.rollback()
    assert await _exists(used.id) and await _blob(used.storage_key)


async def test_delete_blobs_swallows_storage_errors(monkeypatch, caplog) -> None:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:
        f = await save_file(s, b"%PDF-1 two", "y.pdf", "application/pdf", "t@x")
        await s.commit()
    storage = get_storage()
    real = type(storage).delete

    async def flaky(self, key):  # type: ignore[no-untyped-def]
        if key == "bad/key":
            raise OSError("disk gone")
        await real(self, key)

    monkeypatch.setattr(type(storage), "delete", flaky)
    await delete_blobs(["bad/key", f.storage_key])  # must not raise, and must go on to the next key
    assert not await _blob(f.storage_key)


async def _compose(admin, gid: str | None = None, **extra):  # type: ignore[no-untyped-def]
    body = {"period": "11/2026", **({"group_ids": [gid]} if gid else {}), **extra}
    r = await admin.post(f"{D}/compose", json=body)
    assert r.status_code == 200, r.text
    return r.json()


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_recompose_deletes_previous_file(admin, client, configured, respx_mock, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    await _seed(["Alpha"])
    await admin.put(S, json=_cfg("Alpha"))
    first = (await _compose(admin))[0]
    did = uuid.UUID(first["id"])
    async with get_sessionmaker()() as s:
        old = (await s.get(AttendanceDraft, did)).file_id
        old_key = (await s.get(StoredFile, old)).storage_key
    assert await _exists(old) and await _blob(old_key)

    # Not downloaded yet: the re-compose removes the old row and its bytes.
    await _compose(admin, first["group_id"])
    async with get_sessionmaker()() as s:
        new = (await s.get(AttendanceDraft, did)).file_id
    assert new != old and await _exists(new)
    assert not await _exists(old) and not await _blob(old_key)

    # Downloaded (may have been sent by hand): a forced re-compose keeps the old file.
    async with get_sessionmaker()() as s:
        d = await s.get(AttendanceDraft, did)
        d.downloaded_at, d.downloaded_by = datetime.now(UTC), "t@x"
        await s.commit()
    kept_key = None
    async with get_sessionmaker()() as s:
        kept_key = (await s.get(StoredFile, new)).storage_key
    await _compose(admin, first["group_id"], force=True)
    async with get_sessionmaker()() as s:
        newer = (await s.get(AttendanceDraft, did)).file_id
    assert newer != new and await _exists(new) and await _blob(kept_key)

    # A compose that fails (group with no members) still drops the previous, not-downloaded file.
    async with get_sessionmaker()() as s:
        d = await s.get(AttendanceDraft, did)
        d.downloaded_at = d.downloaded_by = None
        await s.commit()
        cur = d.file_id
        cur_key = (await s.get(StoredFile, cur)).storage_key
    await admin.put(
        S,
        json={
            "groups": [
                {**_cfg("Alpha")["groups"][0], "id": first["group_id"], "biostar_groups": ["NoSuchGroup"]}
            ]
        },
    )
    res = (await _compose(admin, first["group_id"]))[0]
    assert res["status"] == "error"
    assert not await _exists(cur) and not await _blob(cur_key)
    await admin.put(S, json={})


@respx.mock(assert_all_mocked=True, assert_all_called=False)
@pytest.mark.usefixtures("configured", "clean")
async def test_recompose_survives_blob_failure_and_keeps_file_after_partial_send(
    admin, respx_mock, monkeypatch
) -> None:
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    await _seed(["Alpha"])
    await admin.put(S, json=_cfg("Alpha"))
    first = (await _compose(admin))[0]
    did = uuid.UUID(first["id"])

    # H2: the filesystem fails while deleting the old bytes; the compose still completes.
    async def boom(self, key):  # type: ignore[no-untyped-def]
        raise OSError("read-only")

    async with get_sessionmaker()() as s:
        old = (await s.get(AttendanceDraft, did)).file_id
    with monkeypatch.context() as m:
        m.setattr(type(get_storage()), "delete", boom)
        res = await _compose(admin, first["group_id"])
    assert res[0]["status"] == "draft"
    assert not await _exists(old)  # the row is gone even though the blob delete failed

    # H3: a failed send that reached some recipients keeps the file.
    async with get_sessionmaker()() as s:
        d = await s.get(AttendanceDraft, did)
        d.status, d.rejected = "failed", ["x@y.vn"]
        cur = d.file_id
        await s.commit()
    await _compose(admin, first["group_id"], force=True)
    assert await _exists(cur)
    await admin.put(S, json={})
