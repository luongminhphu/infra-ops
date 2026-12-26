"""Offboard with unreturned assets: close waits for a Supervisor, the debt Job collects them."""

from __future__ import annotations

from datetime import timedelta

import respx
from sqlalchemy import select

from app.core.auth.models import User
from app.core.db import get_sessionmaker
from app.core.timeutil import today_vn
from app.core.workflow.models import JobStep
from app.modules.lifecycle.models import AssetMovement
from app.modules.lifecycle.next_actions import load
from tests.test_workflows import job, run_worker, settle, step, systems, verify  # noqa: F401  (fixture)


async def _queue() -> dict[str, dict]:  # type: ignore[type-arg]
    async with get_sessionmaker()() as s:
        me = await s.scalar(select(User).where(User.upn == "admin@test.local"))
        me.has = lambda _code: True  # type: ignore[attr-defined]
        return {i["key"]: i for i in await load(s, me)}


@respx.mock(assert_all_called=False)
async def test_debt_blocks_close_until_approved_then_is_collected(admin, client, systems) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    j = (await admin.post("/api/lifecycle/jobs", json={"request_id": "9102"})).json()
    late = (await _queue())[f"job:{j['id']}:lock_overdue"]  # the last working day of 9102 has passed
    assert late["href"] == f"/lifecycle/jobs/{j['id']}" and "17:30" in late["detail"]
    j = (await admin.post(f"/api/core/jobs/{j['id']}/start", json={"version": j["version"]})).json()
    await admin.post(f"/api/core/jobs/{j['id']}/steps/biostar_offboard/confirm", json={"typed": "002100"})
    j = await settle(admin, j["id"])
    await admin.post(f"/api/core/jobs/{j['id']}/steps/account_lock_manual/complete", json={"data": {}})
    j = await settle(admin, j["id"])
    url = f"/api/lifecycle/jobs/{j['id']}/asset-debt"
    body = {"due": (today_vn() + timedelta(days=7)).isoformat(), "reason": "Hẹn gửi trả"}
    early = await admin.post(url, json=body)
    assert early.json()["error"]["code"] == "no_debt", early.text
    r = await admin.post(
        f"/api/core/jobs/{j['id']}/steps/collect_assets/complete",
        json={"data": {"assets": [{"id": "5002", "condition": "not_returned"}]}},
    )
    assert r.status_code == 200, r.text
    j = await settle(admin, j["id"])
    async with get_sessionmaker()() as s:  # signing the return record is not what is tested here
        for st in await s.scalars(select(JobStep).where(JobStep.job_id == j["id"])):
            if st.key == "return_doc":
                st.status = "done"
        await s.commit()
    await run_worker()
    j = await job(admin, j["id"])
    close = step(j, "close_request")
    assert close["status"] == "waiting" and close["output"]["debt_pending"] == 1, close
    assert "Chờ Supervisor duyệt" in close["message"]
    assert not any(c.startswith(("note", "status", "attach")) for c in systems.calls), systems.calls
    assert "jobs:debt_approval" in await _queue()

    await client.login("hd-wf@test.local")
    assert (await client.post(url, json=body)).status_code == 403
    past = {**body, "due": (today_vn() - timedelta(days=1)).isoformat()}
    assert (await admin.post(url, json=past)).json()["error"]["code"] == "due_past"
    r = await admin.post(url, json=body)
    assert r.status_code == 200, r.text
    debt = r.json()["params"]["debt"]
    assert (await admin.post(url, json=body)).json()["error"]["code"] == "debt_exists"
    assert "jobs:debt_approval" not in await _queue()

    child = await job(admin, debt["job_id"])
    assert child["workflow_key"] == "lifecycle.asset_debt" and child["subject_key"] == "002100"
    assert child["params"]["effective_date"] == body["due"]
    assert child["assignee"] == r.json()["assignee"]
    await run_worker()
    j = await job(admin, j["id"])
    assert step(j, "close_request")["status"] in ("verify", "done"), step(j, "close_request")

    done_url = f"/api/core/jobs/{child['id']}/steps/collect_assets/complete"
    bare = {"data": {"assets": [{"id": "5002", "condition": "not_returned"}]}}
    assert (await admin.post(done_url, json=bare)).json()["error"]["message"].startswith("Còn 1 tài sản")
    r = await admin.post(done_url, json={"data": {"assets": [{"id": "5002", "condition": "good"}]}})
    assert r.status_code == 200, r.text
    child = await settle(admin, child["id"])
    assert child["status"] == "completed", child
    assert systems.assets["5002"]["state"]["name"] == "In Store" and systems.assets["5002"]["user"] is None
    async with get_sessionmaker()() as s:
        moves = await s.scalars(select(AssetMovement).where(AssetMovement.job_id == child["id"]))
        assert [m.direction for m in moves] == ["return"]
