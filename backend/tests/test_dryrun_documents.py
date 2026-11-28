"""Phase 79 T-06c: a dry-run Job never creates a Document; it gets a "DRY RUN" PDF preview instead."""

from __future__ import annotations

import shutil
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select

from app.core.connectors import dryrun
from app.core.connectors.dryrun import DryRunRecorder
from app.core.db import get_sessionmaker
from app.core.documents import service as documents
from app.core.documents.models import Document
from app.core.workflow.models import JobStep
from app.modules.lifecycle import workflows
from tests.test_dryrun_api import OPER, URL, _sup, env  # noqa: F401  (fixture)
from tests.test_dryrun_e2e_title_change import tidy  # noqa: F401  (fixture)
from tests.test_workflows import systems  # noqa: F401  (fixture)

needs_soffice = pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
EMP = {"id": "003551", "full_name": "Nguyễn Văn An", "department": "Kinh Doanh"}
ASSETS = {"assign_assets": {"assigned": [{"id": "5001", "name": "HSC-LT-0123", "tag": "LT0123"}]}}


@pytest.fixture
def rec():  # type: ignore[no-untyped-def]
    with dryrun.use(DryRunRecorder(uuid.uuid4())) as r:
        yield r


def _ctx(session, outputs: dict[str, Any], **params: Any):  # type: ignore[no-untyped-def]
    return SimpleNamespace(
        session=session,
        actor=None,
        params={"employee": EMP, "request_id": "9101", "kind": "onboard", **params},
        outputs=outputs,
        step=SimpleNamespace(output={}),
        job=SimpleNamespace(id=uuid.uuid4(), dry_run=True, started_by=None, steps=[]),
        input={},
    )


async def _documents(s) -> int:  # type: ignore[no-untyped-def]
    return await s.scalar(select(func.count()).select_from(Document))


async def test_dry_run_document_step_creates_no_document(rec, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def boom(*_a, **_k):  # type: ignore[no-untyped-def]
        raise AssertionError("a dry run must not create a draft or take a number")

    monkeypatch.setattr(documents, "create_draft", boom)
    monkeypatch.setattr(documents, "next_number", boom)
    async with get_sessionmaker()() as s:
        before = await _documents(s)
        out = await workflows.handover_doc(_ctx(s, ASSETS))
        assert await _documents(s) == before
    assert out.status == "done" and out.message.startswith("[Giả định] Biên bản")
    assert out.output["number"] == "DRY RUN" and "document_id" not in out.output
    pd = out.output["dry_run_document"]
    assert pd["kind"] == "lifecycle.handover" and pd["data"]["assets"][0]["tag"] == "LT0123"
    (eff,) = rec.effects  # P5: one assumption so the report shows the record
    assert (eff.system, eff.op, eff.target, eff.payload) == ("lifecycle", "document", "lifecycle.handover", {"number": "DRY RUN"})  # fmt: skip
    assert eff.assumption and eff.note.startswith("Khi chạy thật: lập, chốt số và ký")


async def test_dry_run_document_step_fails_like_the_real_one(rec) -> None:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:
        none = await workflows.handover_doc(_ctx(s, {}))  # no devices
        bad = await workflows.handover_doc(
            _ctx(s, {"assign_assets": {"assigned": [{"id": "1", "name": ""}]}})
        )
    assert none.status == "failed" and none.message.startswith("Không có thiết bị nào")
    assert bad.status == "failed" and bad.message == "Thông tin biên bản chưa hợp lệ."


class FakeSdp:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __aenter__(self):  # type: ignore[no-untyped-def]
        return self

    async def __aexit__(self, *_a):  # type: ignore[no-untyped-def]
        return None

    async def request_notes(self, _rid):  # type: ignore[no-untyped-def]
        return []

    async def add_note(self, *_a):  # type: ignore[no-untyped-def]
        self.calls.append("note")

    async def set_request_status(self, *_a):  # type: ignore[no-untyped-def]
        self.calls.append("status")

    async def post_file(self, *_a):  # type: ignore[no-untyped-def]
        self.calls.append("post_file")

    async def request_attachments(self, _rid):  # type: ignore[no-untyped-def]
        self.calls.append("attachments")
        return []


async def test_close_request_in_dry_run_assumes_attach_once(rec, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sdp = FakeSdp()

    async def fake(_ctx, _purpose):  # type: ignore[no-untyped-def]
        return sdp

    monkeypatch.setattr(workflows, "_sdp", fake)
    async with get_sessionmaker()() as s:
        step_out = await workflows.handover_doc(_ctx(s, ASSETS))
        c = _ctx(s, {"handover_doc": step_out.output})
        out = await workflows.close_request(c)
        c.step.output = out.output  # a retry reuses the recorded progress
        await workflows.close_request(c)
    assert out.status == "done", out.message
    hits = [e for e in rec.effects if e.op == "attach_document"]
    assert len(hits) == 1 and hits[0].assumption and hits[0].system == "sdp"
    assert hits[0].target == "/api/v3/requests/9101" and hits[0].payload == {"kind": "lifecycle.handover"}
    assert hits[0].note == "Khi chạy thật: đính kèm biên bản đã ký vào request."
    assert "post_file" not in sdp.calls and "attachments" not in sdp.calls


# ---- the PDF preview endpoint ----
async def _dry_job_with_preview(sup, step_out: dict[str, Any] | None) -> str:  # type: ignore[no-untyped-def]
    jid = (await sup.post(URL, json={"request_id": "9101"})).json()["id"]
    if step_out is not None:
        async with get_sessionmaker()() as s:
            st = await s.scalar(select(JobStep).where(JobStep.job_id == jid, JobStep.key == "handover_doc"))
            assert st is not None
            st.output = step_out
            await s.commit()
    return jid  # type: ignore[no-any-return]


async def _preview_output() -> dict[str, Any]:
    with dryrun.use(DryRunRecorder(uuid.uuid4())):
        async with get_sessionmaker()() as s:
            return (await workflows.handover_doc(_ctx(s, ASSETS))).output


@needs_soffice
async def test_preview_pdf_for_supervisor_only(env, client) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    sup = await _sup(client)
    jid = await _dry_job_with_preview(sup, await _preview_output())
    async with get_sessionmaker()() as s:
        before = await _documents(s)
    r = await sup.get(f"/api/lifecycle/jobs/{jid}/dry-run-document/handover_doc.pdf")
    assert r.status_code == 200, r.text
    assert r.content.startswith(b"%PDF") and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == "inline; filename=BG-DRY-RUN.pdf"
    async with get_sessionmaker()() as s:
        assert await _documents(s) == before  # nothing stored
    # the step has no preview / the other step is not a record step
    assert (await sup.get(f"/api/lifecycle/jobs/{jid}/dry-run-document/return_doc.pdf")).status_code == 404
    assert (await sup.get(f"/api/lifecycle/jobs/{jid}/dry-run-document/close_request.pdf")).status_code == 422
    await client.login(OPER)
    assert (
        await client.get(f"/api/lifecycle/jobs/{jid}/dry-run-document/handover_doc.pdf")
    ).status_code == 404


async def test_real_job_has_no_preview(env, client) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    sup = await _sup(client)
    real = await sup.post("/api/lifecycle/jobs", json={"request_id": "9101"})
    assert real.status_code == 201, real.text
    r = await sup.get(f"/api/lifecycle/jobs/{real.json()['id']}/dry-run-document/handover_doc.pdf")
    assert r.status_code == 404
