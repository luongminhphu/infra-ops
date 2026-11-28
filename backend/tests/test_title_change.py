"""Workflow lifecycle.title_change: only the AD title + ticked license lines, never OU / groups / BioStar."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select

from app.core.db import get_sessionmaker
from app.core.timeutil import today_vn
from app.core.workflow.models import Job
from app.modules.lifecycle import microsoft as ms
from app.modules.lifecycle.assignment import JOB_WORKFLOWS
from app.modules.lifecycle.models import LifecycleRequest
from app.modules.lifecycle.workflows import TITLE_CHANGE, WORKFLOW_BY_KIND
from tests.test_ms_offboard import ms_on  # noqa: F401  (fixture)
from tests.test_ms_transfer import (  # noqa: F401  (fixtures)
    G_IT,
    G_SALES,
    G_SHARED,
    IT,
    OTHER,
    SKU_E3,
    SKU_F1,
    TODAY,
    UPN,
    env,
    plan_and_pin,
    relic,
    relic_ctx,
    transfer_env,
)
from tests.test_ms_transfer import ctx as _ctx
from tests.test_workflows import systems  # noqa: F401  (fixture)


def ctx(emp: dict | None = None, **kw: Any):  # type: ignore[no-untyped-def]
    return _ctx(emp, kind="title_change", **kw)


async def pin(emp: dict, inp: dict | None = None) -> dict:
    return await plan_and_pin(emp, inp, kind="title_change")


def run(emp: dict, pinned: dict):  # type: ignore[no-untyped-def]
    return ms.ad_transfer(ctx(emp, outputs={"transfer_plan": pinned}))


def test_workflow_shape_and_registration() -> None:
    assert WORKFLOW_BY_KIND["title_change"] is TITLE_CHANGE and "lifecycle.title_change" in JOB_WORKFLOWS
    on = [x.key for x in TITLE_CHANGE.steps if x.when({"microsoft": True})]
    assert on == ["check_request", "find_sdp_user", "transfer_plan", "ad_transfer", "m365_relicense", "transfer_assets", "rtr_checklist", "close_request"]  # fmt: skip
    off = {x.key: x for x in TITLE_CHANGE.steps if x.when({})}
    assert list(off) == ["check_request", "find_sdp_user", "ad_title_manual", "close_request"]
    assert not off["ad_title_manual"].skippable and off["ad_title_manual"].evidence_required
    assert TITLE_CHANGE.required_for_close == ("ad_transfer", "ad_title_manual")
    assert all(x.key not in ("biostar_transfer", "groups_add", "handover_doc") for x in TITLE_CHANGE.steps)


async def test_plan_has_only_the_title_even_when_org_and_manager_differ(env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    # Department breaks the OU rules (IT), another AD manager is requested and the person sends an "ou" input.
    emp = {"job_title": "Dev", "department_only": "IT", "department": "IT", "manager_employee_id": "000777"}
    out = (await ms.prepare_transfer_plan(ctx(emp, effective_date=TODAY))).output
    assert out["attributes"] == {"title": "Dev"} and out["org"] is None and out["ou_options"] == []
    assert out["add"] == out["remove"] == [] and out["target_ou"] is None
    assert out["biostar"] == {"add": [], "remove": []}
    pinned = await pin(emp, {"ou": IT})
    assert pinned["target_ou"] is None and pinned["attributes"] == {"title": "Dev"}
    res = await run(emp, pinned)
    assert res.status == "done" and env.ad.calls == [("modify", {"title": "Dev"})]
    assert res.before_state["title"] == "Sales" and "đổi chức danh" in res.message
    u = env.ad.users[0]
    assert u["memberOf"] == [G_SALES, G_SHARED, OTHER]
    assert u["department"] == "Sales" and "OU=Sales" in u["dn"]


async def test_ad_title_idempotent_on_retry(env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    emp = {"job_title": "Dev"}
    pinned = await pin(emp)
    assert (await run(emp, pinned)).status == "done"
    env.ad.calls.clear()
    again = await run(emp, pinned)
    assert again.status == "done" and env.ad.calls == [] and again.before_state["title"] == "Dev"
    assert "đã đúng" in again.message


@pytest.mark.parametrize(
    "tamper",
    [
        {"add": [G_IT]},
        {"remove": [G_SALES]},
        {"target_ou": IT},
        {"attributes": {"title": "Dev", "department": "IT"}},
    ],
)
async def test_guard_fails_a_tampered_plan_without_writing(env, tamper) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    emp = {"job_title": "Dev"}
    out = await run(emp, {**await pin(emp), **tamper})
    assert out.status == "failed" and "đổi chức danh" in out.message and env.ad.calls == []


async def test_missing_title_is_blocked(env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    out = await ms.prepare_transfer_plan(ctx({"job_title": ""}, effective_date=TODAY))
    assert out.output["blocked"] and out.message == "Request chưa có chức danh mới"
    assert env.ad.calls == []


async def test_license_lines_unselected_by_default_and_applied_only_when_ticked(relic) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    emp = {"job_title": "Manager"}
    plan = (await ms.prepare_transfer_plan(ctx(emp, effective_date=TODAY))).output
    assert plan["licenses"]["add"] == [SKU_E3] and plan["licenses"]["remove"] == [SKU_F1]  # proposed
    none = await pin(emp)
    assert none["licenses"]["add"] == [] and none["licenses"]["remove"] == []
    out = await ms.m365_relicense(_ctx(None, kind="title_change", outputs={"transfer_plan": none, "ad_transfer": {"upn": UPN}}))  # fmt: skip
    assert out.status == "skipped" and relic.graph.calls == []
    ticked = await pin(emp, {"add_licenses": [SKU_E3], "remove_licenses": [SKU_F1]})
    out = await ms.m365_relicense(_ctx(None, kind="title_change", outputs={"transfer_plan": ticked, "ad_transfer": {"upn": UPN}}))  # fmt: skip
    assert out.status == "done" and relic.graph.calls == [("swap", [SKU_E3], [SKU_F1])]


async def test_ticked_license_must_be_in_the_plan(relic) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from app.core.errors import AppError

    with pytest.raises(AppError) as e:
        await pin({"job_title": "Manager"}, {"add_licenses": ["not-a-sku"]})
    assert e.value.code == "license_not_in_plan"


async def test_rtr_summary_has_no_group_line(env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    emp = {"job_title": "Dev"}
    pinned = await pin(emp)
    done = await run(emp, pinned)
    text = (await ms.prepare_rtr_checklist(ctx(emp, outputs={"transfer_plan": pinned, "ad_transfer": done.output}))).output["summary"]  # fmt: skip
    assert text.startswith("Đổi chức danh – ") and "Nhóm AD" not in text and "Chức danh: Sales → Dev" in text


async def test_microsoft_off_skips_the_plan(env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from tests.test_ms_onboard import cfg

    env.settings = cfg(microsoft_enabled=False)
    assert (await ms.prepare_transfer_plan(ctx({"job_title": "Dev"}))).status == "skipped"
    assert (await run({}, {"pinned": True})).status == "skipped" and env.ad.calls == []


async def test_sync_auto_creates_a_title_change_job(admin, transfer_env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from app.modules.lifecycle.jobs_api import auto_create_jobs

    async with get_sessionmaker()() as s:
        s.add(
            LifecycleRequest(
                id="9110",
                display_id="7910",
                subject="RTR thăng chức",
                employee_id="002100",
                full_name="Phạm Thị Bình",
                change_type_raw="Thăng chức",
                kind="title_change",
                effective_date=today_vn() - timedelta(days=1),
                fields={"job_title": "Manager"},
                parse_errors=[],
                description_text="",
            )
        )
        await s.commit()
    before: set[str] = set()
    try:
        async with get_sessionmaker()() as s:
            before = set((await s.scalars(select(Job.id))).all())
            assert await auto_create_jobs(s) >= 1
            await s.commit()
            job = await s.scalar(select(Job).where(Job.external_ref == "9110"))
            assert job is not None and job.workflow_key == "lifecycle.title_change"
            assert job.params["kind"] == "title_change" and job.params["employee"]["job_title"] == "Manager"
            assert [x.key for x in job.steps] == [x.key for x in TITLE_CHANGE.steps if x.when({"microsoft": True})]  # fmt: skip
    finally:
        async with get_sessionmaker()() as s:
            await s.execute(delete(Job).where(Job.id.not_in(before)))
            await s.execute(delete(LifecycleRequest).where(LifecycleRequest.id == "9110"))
            await s.commit()


async def test_fixture_titles_pin_in_full_and_equal_ad_title_is_not_rewritten(env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from app.modules.lifecycle.parsing import parse_rtr_description
    from app.modules.lifecycle.settings import LifecycleSettings
    from tests.test_title_change_parse import PROMOTION
    from tests.test_title_change_parse import TITLE_CHANGE as TC_TEXT

    for text in (PROMOTION, TC_TEXT):
        title = parse_rtr_description(text, LifecycleSettings()).fields["job_title"]
        assert len(title) > 64
        pinned = await pin({"job_title": title})
        assert pinned["attributes"] == {"title": title}
        env.ad.users[0]["title"] = title
        again = await pin({"job_title": title})
        assert again["attributes"] == {}
        env.ad.users[0]["title"] = "Sales"


async def test_title_over_128_chars_is_blocked(env) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    out = await ms.prepare_transfer_plan(ctx({"job_title": "x" * 129}, effective_date=TODAY))
    assert out.output["blocked"] and "128" in out.message and env.ad.calls == []
    ok = await ms.prepare_transfer_plan(ctx({"job_title": "x" * 128}, effective_date=TODAY))
    assert not ok.output["blocked"] and ok.output["attributes"] == {"title": "x" * 128}
