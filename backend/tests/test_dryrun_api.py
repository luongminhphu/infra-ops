"""Phase 79 T-06a: who may create a dry-run Job, what it may and may not do (real roles, real API)."""

from __future__ import annotations

from datetime import date

import pytest
import respx
from sqlalchemy import delete, select

from app.core.connections.models import Credential
from app.core.db import get_sessionmaker
from app.core.errors import AppError
from app.core.workflow import engine
from app.core.workflow.models import Job
from app.modules.lifecycle.models import LifecycleRequest
from tests.test_dryrun_e2e_title_change import tidy  # noqa: F401  (fixture: removes what `systems` adds)
from tests.test_workflows import systems  # noqa: F401  (fixture)
from tests.test_workload import _user

SUP, OPER = "dry-sup@test.local", "dry-oper@test.local"
URL = "/api/lifecycle/jobs/dry-run"


async def _put_settings(admin, values: dict, **change) -> None:  # type: ignore[no-untyped-def,type-arg]
    """Saving settings re-parses the requests (their descriptions are empty here): restore the kinds."""
    assert (await admin.put("/api/lifecycle/settings", json={**values, **change})).status_code == 200
    async with get_sessionmaker()() as s:
        for rid, kind, emp, name in (
            ("9101", "onboard", "003551", "Nguyễn Văn An"),
            ("9102", "offboard", "002100", "Phạm Thị Bình"),
        ):
            req = await s.get(LifecycleRequest, rid)
            assert req is not None
            req.kind, req.employee_id, req.full_name = kind, emp, name
            req.effective_date, req.fields, req.parse_errors = (
                date(2026, 11, 10),
                {"department": "Kinh Doanh"},
                [],
            )
        await s.commit()


@pytest.fixture
async def env(tidy, admin, systems, client):  # type: ignore[no-untyped-def]  # noqa: F811
    await _user(admin, "supervisor", SUP)
    await _user(admin, "operator", OPER)
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    await _put_settings(admin, values, dry_run_enabled=True)
    yield admin
    async with get_sessionmaker()() as s:
        await s.execute(Job.__table__.delete().where(Job.dry_run.is_(True)))
        await s.execute(Job.__table__.delete().where(Job.workflow_key == "lifecycle.assign"))
        await s.commit()
    await _put_settings(admin, values)


async def _sup(client):  # type: ignore[no-untyped-def]
    return await client.login(SUP)


async def test_create_dry_run_visibility_and_listing(env, client) -> None:  # type: ignore[no-untyped-def]
    sup = await _sup(client)
    r = await sup.post(URL, json={"request_id": "9101"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["warnings"] == [] and body["status"] == "draft"
    jid = body["id"]
    assert (await sup.get(f"/api/core/jobs/{jid}")).status_code == 200
    for path in ("/api/core/jobs", "/api/core/me/next", "/api/core/dashboard"):
        assert jid not in (await sup.get(path)).text, path
    async with get_sessionmaker()() as s:  # a fresh session: assigned to its creator, no SDP assignee copied
        job = await engine.get_job(s, jid, include_dry_run=True)
        assert job.dry_run and job.assignee_name == SUP
    await client.login(OPER)
    assert (await client.get(f"/api/core/jobs/{jid}")).status_code == 404
    assert (await client.post(URL, json={"request_id": "9101"})).status_code == 403


async def test_disabled_missing_read_and_double_click(env, client) -> None:  # type: ignore[no-untyped-def]
    admin = env
    sup = await _sup(client)
    first = (await sup.post(URL, json={"request_id": "9101"})).json()
    again = await sup.post(URL, json={"request_id": "9101"})
    assert again.status_code == 200 and again.json()["id"] == first["id"]  # no second job

    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    await _put_settings(admin, values, dry_run_enabled=False)
    r = await sup.post(URL, json={"request_id": "9102"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "dry_run_disabled", r.text
    await _put_settings(admin, values, dry_run_enabled=True)

    async with get_sessionmaker()() as s:  # drop the BioStar Read credential (never decrypted by the check)
        bs = values["biostar_profile_id"]
        saved = (
            await s.scalars(
                select(Credential).where(Credential.profile_id == bs, Credential.purpose == "read")
            )
        ).all()
        assert saved
        await s.execute(delete(Credential).where(Credential.profile_id == bs, Credential.purpose == "read"))
        await s.commit()
    r = await sup.post(URL, json={"request_id": "9102"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "dry_run_missing_read", r.text
    assert any("BioStar" in m and "Read" in m for m in r.json()["error"]["details"]["missing"])
    await admin.put(
        f"/api/core/connections/{bs}/credentials/read",
        json={"auth_type": "username_password", "public": {"username": "read"}, "secrets": {"password": "p"}},
    )


async def test_closed_request_warns_but_creates(env, client) -> None:  # type: ignore[no-untyped-def]
    sup = await _sup(client)
    async with get_sessionmaker()() as s:
        req = await s.get(LifecycleRequest, "9102")
        assert req is not None
        old, req.status = req.status, "Closed"
        await s.commit()
    try:
        r = await sup.post(URL, json={"request_id": "9102"})
        assert r.status_code == 201, r.text
        assert r.json()["warnings"] and "đã đóng" in r.json()["warnings"][0]
        real = await sup.post("/api/lifecycle/jobs", json={"request_id": "9102"})
        assert real.json()["error"]["code"] == "request_closed"  # a real run still refuses
    finally:
        async with get_sessionmaker()() as s:
            req = await s.get(LifecycleRequest, "9102")
            assert req is not None
            req.status = old
            await s.commit()


async def test_unsupported_workflow_is_refused(env) -> None:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:
        with pytest.raises(AppError) as e:
            await engine.create_job(
                s,
                engine.Actor(None, "t@test.local"),
                "workload.receive",
                params={},
                subject_key="x",
                subject_label="x",
                external_ref=None,
                dry_run=True,
            )
        assert e.value.code == "dry_run_unsupported_workflow"


@respx.mock(assert_all_called=False)
async def test_assign_claim_refused_and_endpoints_open_to_dry_jobs(env, client) -> None:  # type: ignore[no-untyped-def]
    sup = await _sup(client)
    jid = (await sup.post(URL, json={"request_id": "9101"})).json()["id"]
    j = (await sup.get(f"/api/core/jobs/{jid}")).json()
    me = (await sup.get("/api/core/me")).json()["id"]

    # assign needs lifecycle.job.assign: use the admin (holds everything) to reach the dry-run check
    a = await env.post(f"/api/lifecycle/jobs/{jid}/assign", json={"user_id": me})
    assert a.status_code == 409 and a.json()["error"]["code"] == "dry_run_job", a.text
    async with get_sessionmaker()() as s:  # claim: unassign first so the dry-run check is what answers
        await s.execute(
            Job.__table__.update().where(Job.id == jid).values(assignee_user_id=None, assignee_name=None)
        )
        await s.commit()
    c = await sup.post(f"/api/lifecycle/jobs/{jid}/claim")
    assert c.status_code == 409 and c.json()["error"]["code"] == "dry_run_job", c.text
    async with get_sessionmaker()() as s:
        n = await s.scalar(select(Job.id).where(Job.workflow_key == "lifecycle.assign").limit(1))
        assert n is None

    assert (await sup.get(f"/api/lifecycle/jobs/{jid}/assignment")).json() == {"pending": False}
    p = await sup.put(f"/api/lifecycle/jobs/{jid}/params", json={"version": j["version"], "assets": []})
    assert p.status_code == 200, p.text
    assert (await sup.get(f"/api/lifecycle/jobs/{jid}/prepare")).status_code == 200
    assert (await sup.get(f"/api/playbook/jobs/{jid}")).status_code == 200

    async with get_sessionmaker()() as s:  # the audit rows written on the dry job carry the tag
        from app.core.audit.models import AuditLog

        rows = (await s.scalars(select(AuditLog).where(AuditLog.target_id == jid))).all()
        labels = {r.action: r.target_label for r in rows}
        assert labels["workflow.job_params_updated"].startswith("[CHẠY THỬ] ")
        assert labels["lifecycle.dry_run_created"].startswith("[CHẠY THỬ] ")

    await client.login(OPER)  # an operator gets 404 on every endpoint, not a leak
    for path in (
        f"/api/lifecycle/jobs/{jid}/prepare",
        f"/api/lifecycle/jobs/{jid}/assignment",
        f"/api/playbook/jobs/{jid}",
    ):
        assert (await client.get(path)).status_code == 404, path


async def test_split_roles_and_viewers(env, client) -> None:  # type: ignore[no-untyped-def]
    """F10 is enforced for odd roles, not only the stock ones."""
    admin = env
    sup = await _sup(client)
    jid = (await sup.post(URL, json={"request_id": "9101"})).json()["id"]
    base = ["core.workflow.dry_run", "lifecycle.job.view"]
    cases = {
        "dr_noall": [*base, "lifecycle.job.execute"],  # no view_all
        "dr_noexec": [*base, "lifecycle.job.view_all"],  # no execute
        "dr_viewer": ["lifecycle.job.view", "lifecycle.job.view_all"],  # no dry_run
    }
    for code, perms in cases.items():
        r = await admin.post("/api/core/roles", json={"code": code, "name": code, "permissions": perms})
        assert r.status_code == 201, r.text
        await _user(admin, code, f"{code}@test.local")
        c = await client.login(f"{code}@test.local")
        if code == "dr_viewer":
            assert (await c.get(f"/api/core/jobs/{jid}")).status_code == 404
        else:
            assert (await c.post(URL, json={"request_id": "9102"})).status_code == 403, code
    await client.login(OPER)
    assert (
        await client.post(f"/api/core/jobs/{jid}/cancel", json={"reason": "thử nghiệm"})
    ).status_code == 404
    start = await client.post(f"/api/core/jobs/{jid}/start", json={"version": 1})
    assert start.status_code == 404
