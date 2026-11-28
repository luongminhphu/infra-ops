"""Dry-run read-your-writes overlay of GraphClient (write -> read table in msgraph.py)."""

from __future__ import annotations

import uuid

import httpx
import pytest
import respx

from app.core.connectors import dryrun
from app.core.connectors.dryrun import DryRunRecorder
from app.core.connectors.msgraph import GraphClient
from tests.test_dryrun_guards_http import TENANT, G, graph_ctx

UID = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
SKU = "33333333-3333-3333-3333-333333333333"
OLD = "44444444-4444-4444-4444-444444444444"


@pytest.fixture
def rec():  # type: ignore[no-untyped-def]
    with dryrun.use(DryRunRecorder(uuid.uuid4())) as r:
        yield r


def router() -> respx.MockRouter:
    r = respx.mock(assert_all_called=False)
    r.post(f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token").mock(
        return_value=httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
    )
    user = {
        "id": UID,
        "userPrincipalName": "a@x.test",
        "employeeId": "003551",
        "usageLocation": None,
        "assignedLicenses": [{"skuId": OLD, "disabledPlans": []}],
        "provisionedPlans": [],
    }
    r.get(f"{G}/users/{UID}").mock(return_value=httpx.Response(200, json=user))
    r.get(f"{G}/users").mock(
        side_effect=lambda req: httpx.Response(
            200, json={"value": [user] if ("a%40x.test" in str(req.url) or "003551" in str(req.url)) else []}
        )
    )
    return r


def writes(r: respx.MockRouter) -> list[str]:
    return [
        str(c.request.method)
        for c in r.calls
        if c.request.method != "GET" and "oauth2" not in str(c.request.url)
    ]


def ready(u: dict) -> bool:  # type: ignore[type-arg]
    # same condition as lifecycle/microsoft.py (licence step waits for the mailbox)
    return any(
        p.get("service") == "exchange"
        and p.get("capabilityStatus") == "Enabled"
        and p.get("provisioningStatus") == "Success"
        for p in u.get("provisionedPlans") or []
    )


async def test_usage_location_and_licenses_reflected(rec: DryRunRecorder) -> None:
    with router() as r:
        async with GraphClient(graph_ctx()) as c:
            before = await c.get_user(UID)
            assert before and not ready(before)
            await c.set_usage_location(UID, "VN")
            await c.assign_licenses(UID, [SKU])
            rec.assume("msgraph", "provision_plan", f"/users/{UID}", {"service": "exchange"}, "Giả định: x")
            u = await c.get_user(UID)
            assert u and u["usageLocation"] == "VN" and ready(u)
            assert [x["skuId"] for x in u["licenseAssignmentStates"]] == [SKU]
            assert [a["skuId"] for a in u["assignedLicenses"]] == [OLD, SKU]
            await c.swap_licenses(UID, [], [OLD])
            assert [a["skuId"] for a in (await c.get_user(UID) or {})["assignedLicenses"]] == [SKU]
            by_emp = (await c.find_user_by_employee_id("003551"))[0]
            by_upn = await c.find_user_by_upn("a@x.test")
            assert by_emp["usageLocation"] == "VN" and by_upn and by_upn["usageLocation"] == "VN"
            await c.revoke_sessions(UID)
        assert writes(r) == []


async def test_created_user_visible_without_get(rec: DryRunRecorder) -> None:
    with router() as r:
        async with GraphClient(graph_ctx()) as c:
            made = await c._call("POST", "/users", json={"userPrincipalName": "n@x.test", "employeeId": "9"})
            fake = made["id"]  # type: ignore[index]
            await c.assign_licenses(fake, [SKU])
            rec.assume("msgraph", "provision_plan", f"/users/{fake}", {"service": "exchange"}, "Giả định: x")
            u = await c.get_user(fake)
            assert u and u["userPrincipalName"] == "n@x.test" and ready(u)
            assert (await c.find_user_by_upn("n@x.test"))["id"] == fake  # type: ignore[index]
            assert [x["id"] for x in await c.find_user_by_employee_id("9")] == [fake]
        assert not [c for c in r.calls if fake in str(c.request.url)]
        assert writes(r) == []


async def test_other_job_does_not_see_and_live_has_no_overlay(rec: DryRunRecorder) -> None:
    with router():
        async with GraphClient(graph_ctx()) as c:
            await c.set_usage_location(UID, "VN")
        with dryrun.use(DryRunRecorder(uuid.uuid4())):
            async with GraphClient(graph_ctx()) as c2:
                assert (await c2.get_user(UID) or {})["usageLocation"] is None
    with router():
        async with GraphClient(graph_ctx(dry=False)) as live:
            assert (await live.get_user(UID) or {})["usageLocation"] is None
