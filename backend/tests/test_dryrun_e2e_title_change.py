"""End to end dry run of lifecycle.title_change: real engine, real AdClient (fake ldap3), real SdpClient (respx).

Microsoft on, the effective date is in the future (a dry run never waits), nothing ticked on the license lines
(the Graph overlay is T-04c). Proves: Job completed, the effects are the title change + the SDP writes, not one
write reached LDAP / SDP, no real Job appeared, every event is tagged "[CHẠY THỬ]"."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
import respx
from sqlalchemy import delete, select

from app.core.audit.service import Actor
from app.core.connectors import active_directory as ad
from app.core.db import get_sessionmaker
from app.core.timeutil import today_vn
from app.core.workflow import engine
from app.core.workflow.models import DryRunEffect, Job, JobEvent
from app.modules.lifecycle import microsoft as ms
from app.modules.lifecycle.jobs_api import job_params
from app.modules.lifecycle.models import LifecycleRequest
from app.modules.lifecycle.workflows import TITLE_CHANGE
from tests.test_dryrun_overlay_ad_exchange import Directory, FakeConn
from tests.test_ms_offboard import acct, ms_on  # noqa: F401  (fixture)
from tests.test_ms_transfer import transfer_env  # noqa: F401  (fixture)
from tests.test_workflows import systems  # noqa: F401  (fixture)

ACTOR = Actor(None, "tester@test.local")
REAL_AD = ms.ad  # captured at import: the transfer_env fixture swaps ms.ad for a fake client
RID = "9104"


async def ad_profile(admin) -> str:  # type: ignore[no-untyped-def]
    existing = {p["name"]: p for p in (await admin.get("/api/core/connections")).json()}
    p = (
        existing.get("AD DRY")
        or (
            await admin.post(
                "/api/core/connections",
                json={
                    "system_type": "active_directory",
                    "name": "AD DRY",
                    "base_url": "ldaps://dc.corp.local:636",
                    "config": {"base_dn": "DC=corp,DC=local"},
                },
            )
        ).json()
    )
    r = await admin.put(  # a Read credential only: a dry run never needs (nor decrypts) the Write one
        f"/api/core/connections/{p['id']}/credentials/read",
        json={
            "auth_type": "username_password",
            "public": {"username": "svc@corp.local"},
            "secrets": {"password": "p"},
        },
    )
    assert r.status_code in (200, 201), r.text
    return p["id"]


@pytest.fixture
async def tidy(admin):  # type: ignore[no-untyped-def]
    """Put back the connections, requests and settings the `systems` fixture adds (test_lifecycle_api runs right after this file
    and counts the configured BioStar systems). Request it FIRST so it is set up first and torn down last."""
    before = {p["id"] for p in (await admin.get("/api/core/connections")).json()}
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    async with get_sessionmaker()() as s:
        reqs = set((await s.scalars(select(LifecycleRequest.id))).all())
    yield
    async with get_sessionmaker()() as s:
        await s.execute(delete(LifecycleRequest).where(LifecycleRequest.id.not_in(reqs)))
        await s.commit()
    assert (await admin.put("/api/lifecycle/settings", json=values)).status_code == 200
    for p in (await admin.get("/api/core/connections")).json():
        if p["id"] not in before:
            await admin.delete(f"/api/core/connections/{p['id']}")


async def drive(job_id: Any) -> list[str]:
    """Do what the people and the worker would: advance, confirm, complete manual steps. Returns the log."""
    log: list[str] = []
    for _ in range(40):
        async with get_sessionmaker()() as s:
            job = await engine.get_job(s, job_id, for_update=True, include_dry_run=True)
            await engine.advance(s, job, ACTOR)
            await s.commit()
            if job.status in ("completed", "failed", "cancelled"):
                return log
            st = next((x for x in sorted(job.steps, key=lambda x: x.seq) if x.status == "waiting"), None)
            assert st is not None, [(x.key, x.status, x.message) for x in job.steps]
            if st.requires_confirm and st.confirmed_at is None:
                await engine.confirm_step(s, ACTOR, job, st.key, job.subject_key)
                log.append(f"confirm {st.key}")
            elif st.kind == "manual":
                await engine.complete_manual(s, ACTOR, job, st.key, {"acknowledged": True})
                log.append(f"manual {st.key}")
            else:
                raise AssertionError(f"stuck at {st.key}: {st.message}")
            await s.commit()
    raise AssertionError("did not finish")


@respx.mock(assert_all_called=False)
async def test_title_change_dry_run_end_to_end(tidy, admin, systems, transfer_env, monkeypatch) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    e = transfer_env
    profile = await ad_profile(admin)
    e.settings = e.settings.model_copy(update={"ad_profile_id": profile})
    monkeypatch.setattr(ms, "ad", REAL_AD)  # the real AdClient, over a fake ldap3 connection
    monkeypatch.setattr(ad, "Connection", FakeConn)
    Directory.users, Directory.writes = [acct(title="Sales", department="Sales")], []
    dn = Directory.users[0]["dn"]
    systems.requests[RID] = "Open"
    async with get_sessionmaker()() as s:
        req = LifecycleRequest(
            id=RID, display_id="7904", subject="RTR đổi chức danh", employee_id="002100",
            full_name="Phạm Thị Bình", change_type_raw="Thăng chức", kind="title_change",
            effective_date=today_vn() + timedelta(days=30), fields={"job_title": "Manager"},
            parse_errors=[], description_text="",
        )  # fmt: skip
        s.add(req)
        await s.commit()
        real_jobs = set((await s.scalars(select(Job.id))).all())
        params = job_params(req)
        params["microsoft"] = True
        job, _ = await engine.create_job(
            s, ACTOR, TITLE_CHANGE.key, params=params, subject_key="002100",
            subject_label="Phạm Thị Bình (002100)", external_ref=RID, dry_run=True,
        )  # fmt: skip
        await engine.start_job(s, ACTOR, job, req.effective_date)
        await s.commit()
        job_id = job.id
    try:
        log = await drive(job_id)
        async with get_sessionmaker()() as s:
            job = await engine.get_job(s, job_id, include_dry_run=True)
            assert job.status == "completed", [(x.key, x.status, x.message) for x in job.steps]
            assert all(x.status == "done" for x in job.steps), [(x.key, x.status) for x in job.steps]
            effects = list(
                await s.scalars(
                    select(DryRunEffect).where(DryRunEffect.job_id == job_id).order_by(DryRunEffect.seq)
                )
            )
            seen = [(x.step_key, x.system, x.op, x.target) for x in effects if x.op != "warning"]
            assert ("ad_transfer", "active_directory", "modify", dn) in seen
            (title,) = [x for x in effects if x.system == "active_directory" and x.op != "warning"]
            assert title.payload == {"changes": {"title": [["MODIFY_REPLACE", ["Manager"]]]}}
            sdp = [x for x in effects if x.system == "sdp" and x.op != "warning"]
            assert {x.step_key for x in sdp} == {
                "close_request"
            }  # rtr_checklist only composes the summary the note carries, seen
            assert [x.op for x in sdp] == ["POST /api/v3/requests/9104/notes", "PUT /api/v3/requests/9104"]
            assert all(x.op.split()[0] in ("POST", "PUT") for x in sdp)
            msgs = list(await s.scalars(select(JobEvent.message).where(JobEvent.job_id == job_id)))
            assert msgs and all(m.startswith("[CHẠY THỬ]") for m in msgs), msgs
            assert set((await s.scalars(select(Job.id))).all()) - {job_id} == real_jobs  # no new real Job
        assert log == ["manual transfer_plan", "confirm ad_transfer", "confirm m365_relicense", "manual transfer_assets", "manual rtr_checklist"]  # fmt: skip
        assert Directory.writes == []  # not one LDAP write
        assert systems.calls == [] and systems.requests[RID] == "Open"  # not one SDP write
        assert e.graph.calls == []
        assert Directory.users[0]["title"] == "Sales"  # the fake directory itself was never touched
    finally:
        async with get_sessionmaker()() as s:
            await s.execute(Job.__table__.delete().where(Job.id == job_id))
            await s.execute(delete(LifecycleRequest).where(LifecycleRequest.id == RID))
            await s.commit()
