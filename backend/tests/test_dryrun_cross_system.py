"""Dry-run cross-system assumptions (T-05): a write step records an assumed effect (``recorder.assume``) and the next
read of another system sees it. Steps run on module-level fake clients (the lifecycle fixtures); the overlay half uses
the real GraphClient / SdpClient on respx. Real clients end to end for every step: T-07."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
import respx

from app.core.connectors import dryrun
from app.core.connectors.dryrun import DryRunRecorder
from app.core.connectors.msgraph import GraphClient
from app.core.connectors.sdp import SdpClient
from app.core.timeutil import today_vn
from app.modules.lifecycle import microsoft as ms
from app.modules.lifecycle import normalize, workflows
from tests.test_dryrun_guards_http import SDP, TENANT, G, graph_ctx, sdp_ctx
from tests.test_dryrun_overlay_ad_exchange import DN as AD_DN
from tests.test_dryrun_overlay_ad_exchange import OU, OU2, client, directory  # noqa: F401  (fixture)
from tests.test_ms_offboard import BAN, DN, RETAINED, OffAd, OffGraph, acct, cfg, entra, install
from tests.test_ms_offboard import ctx as off_ctx
from tests.test_ms_onboard import GUID, SKU_E3, env, pinned  # noqa: F401  (fixture)

OK = {"response_status": {"status_code": 2000, "status": "success"}}


@pytest.fixture
def rec():  # type: ignore[no-untyped-def]
    with dryrun.use(DryRunRecorder(uuid.uuid4())) as r:
        yield r


def _ous_exist(a) -> None:  # type: ignore[no-untyped-def]
    """The module-level fake AD knows users only: make OUs readable (N2 reads the target OU in a dry run)."""
    users_get = a.get

    async def get(dn):  # type: ignore[no-untyped-def]
        return await users_get(dn) or (
            {"dn": dn} if dn.upper().startswith("OU=") and dn not in a.missing else None
        )

    a.missing = set()
    a.get = get


def _recording(a, rec) -> None:  # type: ignore[no-untyped-def]
    """Make the fake AD record its writes like the real client does in a dry run."""
    disable, move = a.disable, a.move

    async def dis(dn):  # type: ignore[no-untyped-def]
        await disable(dn)
        rec.write(
            "active_directory",
            "modify",
            dn,
            {"changes": {"userAccountControl": [["MODIFY_REPLACE", [514]]]}},
            {},
        )

    async def mv(dn, ou, new_rdn=None):  # type: ignore[no-untyped-def]
        rdn = new_rdn or dn.split(",", 1)[0]
        await move(dn, ou, new_rdn)
        rec.write("active_directory", "modify_dn", dn, {"new_rdn": rdn, "new_superior": ou}, {})

    a.disable, a.move = dis, mv


@pytest.fixture
def off(monkeypatch, rec):  # type: ignore[no-untyped-def]
    a = OffAd()
    a.users = [acct(userAccountControl=514)]
    _ous_exist(a)
    _recording(a, rec)
    g = OffGraph(a)
    g.users = [entra(employeeId="002100", userPrincipalName="binh.pt@corp.vn", accountEnabled=True)]
    e = SimpleNamespace(ad=a, ex=None, graph=g, settings=cfg(ad_ban_ou=BAN, ad_retained_ou=RETAINED))
    install(monkeypatch, e)
    return e


def graph_router() -> respx.MockRouter:
    r = respx.mock(assert_all_called=False)
    r.post(f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token").mock(
        return_value=httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
    )
    r.get(f"{G}/users").mock(return_value=httpx.Response(200, json={"value": []}))
    r.get(f"{G}/directory/deletedItems/microsoft.graph.user").mock(
        return_value=httpx.Response(200, json={"value": []})
    )
    r.get(f"{G}/subscribedSkus").mock(
        return_value=httpx.Response(
            200, json={"value": [{"skuId": SKU_E3, "skuPartNumber": "E3", "prepaidUnits": {"enabled": 5}}]}
        )
    )
    return r


def assumed(rec: DryRunRecorder, system: str, op: str):  # type: ignore[no-untyped-def]
    hits = [e for e in rec.effects if e.system == system and e.op == op and e.assumption]
    assert len(hits) == 1, [(e.system, e.op) for e in rec.effects]
    assert hits[0].note.startswith("Giả định:") or hits[0].note.startswith("Khi chạy thật")
    return hits[0]


def test_assume_is_flagged_and_pwdlastset_is_not_hidden() -> None:
    rec = DryRunRecorder(uuid.uuid4())
    e = rec.assume("x", "op", "t", {"pwdLastSet": 0, "userPassword": "s"}, "Giả định: a")
    assert e.assumption and e.payload == {"pwdLastSet": 0, "userPassword": dryrun.HIDDEN}
    assert [x.op for x in dryrun.writes("x", True)] == []  # no recorder active: nothing
    with dryrun.use(rec):
        assert [x.op for x in dryrun.writes("x", True)] == ["op"]


# ---- (1)(2) onboard: AD account -> Entra user + SDP user -> license -> mailbox plan ----
async def test_onboard_chain_ad_account_license_sdp_biostar(env, monkeypatch, rec) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    _ous_exist(env.ad)
    c = await pinned(env, license_skus=[SKU_E3], license_names=["E3"])
    out = await ms.ad_account(c)
    assert out.status == "done"
    entra_fx = assumed(rec, "msgraph", "POST /users")
    assert entra_fx.payload["employeeId"] == "003551" and entra_fx.payload["accountEnabled"] is True
    assert entra_fx.payload["userPrincipalName"] == c.outputs["account_plan"]["upn"]
    assert "Entra Connect" in entra_fx.note
    sdp_fx = assumed(rec, "sdp", "POST /api/v3/users")
    assert sdp_fx.payload["user"]["employee_id"] == "003551" and "SDP" in sdp_fx.note

    @asynccontextmanager
    async def real_graph(_ctx, _purpose):  # type: ignore[no-untyped-def]
        async with GraphClient(graph_ctx()) as g:
            yield g

    monkeypatch.setattr(ms, "graph", real_graph)
    with graph_router() as r:
        lic = await ms.m365_license(c)  # finds the assumed user, assigns, sees the assumed mailbox plan
        assert lic.status == "done" and lic.output["upn"] == entra_fx.payload["userPrincipalName"]
        assert [m for m in (str(x.request.method) for x in r.calls) if m != "GET"] == [
            "POST"
        ]  # only the token
    plan_fx = assumed(rec, "msgraph", "provision_plan")
    assert "mailbox" in plan_fx.note
    assert [e.op for e in rec.effects if e.system == "msgraph" and not e.assumption][-2:] == [
        "PATCH /users/" + lic.output["entra_id"],
        "POST /users/" + lic.output["entra_id"] + "/assignLicense",
    ]
    # the license step reads again on a rerun: nothing is recorded twice
    n = len(rec.effects)
    with graph_router():
        assert (await ms.m365_license(c)).status == "done"
    assert len(rec.effects) == n

    # find_sdp_user reads the SDP user through the same field/normalisation
    with respx.mock(assert_all_called=False) as r:
        r.get(f"{SDP}/api/v3/users").mock(
            return_value=httpx.Response(200, json={**OK, "users": [], "list_info": {"has_more_rows": False}})
        )
        async with SdpClient(sdp_ctx()) as sdp:
            users = await sdp.find_users("employee_id", "003551")
    n = [normalize.sdp_user(u, "employee_id") for u in users]
    assert (
        len(n) == 1
        and n[0]["employee_id"] == "003551"
        and n[0]["name"] == c.outputs["account_plan"]["display_name"]
    )
    assert await _sdp_other(rec, "999999") == []


async def _sdp_other(rec, value):  # type: ignore[no-untyped-def]
    with respx.mock(assert_all_called=False) as r:
        r.get(f"{SDP}/api/v3/users").mock(
            return_value=httpx.Response(200, json={**OK, "users": [], "list_info": {"has_more_rows": False}})
        )
        async with SdpClient(sdp_ctx()) as sdp:
            return await sdp.find_users("employee_id", value)


# ---- (3) offboard: AD disable -> Entra accountEnabled=False (only when this Job disabled the account) ----
async def test_account_disable_assumes_entra_sync(off, rec) -> None:  # type: ignore[no-untyped-def]
    off.ad.users = [acct(userAccountControl=512)]  # enabled: this Job disables it
    out = await ms.account_disable(off_ctx())
    fx = assumed(rec, "msgraph", f"PATCH /users/{GUID}")
    assert fx.payload == {"accountEnabled": False} and "Entra" in fx.note
    # Here the module-level fake Graph ignores the overlay, hence "waiting"; with the real GraphClient the step is done
    # on its first run (tests/test_dryrun_e2e_workflows.py). Below, the real client shows what the step assumed.
    assert out.status == "waiting"
    with graph_router() as r:
        r.get(f"{G}/users/{GUID}").mock(
            return_value=httpx.Response(200, json={"id": GUID, "accountEnabled": True, "displayName": "B"})
        )
        async with GraphClient(graph_ctx()) as g:
            u = await g.get_user(GUID)
    assert u and u["accountEnabled"] is False and u["displayName"] == "B"


async def test_account_disable_already_disabled_does_not_assume(off, rec) -> None:  # type: ignore[no-untyped-def]
    out = await ms.account_disable(off_ctx())  # AD was disabled before the Job: nothing of ours to sync
    assert [e for e in rec.effects if e.assumption] == [] and out.status == "waiting"


async def test_move_ban_already_there_does_not_assume_deletion(off, rec) -> None:  # type: ignore[no-untyped-def]
    off.ad.users = [acct(userAccountControl=514, dn=f"CN=Phạm Thị Bình,{BAN}")]
    out = await ms.ad_move_ban(off_ctx())
    assert out.status == "waiting" and [e for e in rec.effects if e.assumption] == []


async def test_move_ban_target_ou_missing_fails(off, rec) -> None:  # type: ignore[no-untyped-def]
    off.ad.missing.add(BAN)
    out = await ms.ad_move_ban(off_ctx())
    assert out.status == "failed" and out.message == f"Không tìm thấy OU {BAN} trên AD."
    assert off.ad.calls == [] and rec.effects == []


async def test_ad_account_target_ou_missing_fails(env, rec) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    _ous_exist(env.ad)
    c = await pinned(env)
    env.ad.missing.add(c.outputs["account_plan"]["ou"])
    out = await ms.ad_account(c)
    assert (
        out.status == "failed"
        and out.message.startswith("Không tìm thấy OU ")
        and out.message.endswith(" trên AD.")
    )
    assert not any(k == "add" for k, *_ in env.ad.calls)


async def test_biostar_enroll_missing_user_fails_like_real(monkeypatch, rec) -> None:  # type: ignore[no-untyped-def]
    class NoUser:
        async def __aenter__(self):  # type: ignore[no-untyped-def]
            return self

        async def __aexit__(self, *_a):  # type: ignore[no-untyped-def]
            return None

        async def get_user(self, _emp):  # type: ignore[no-untyped-def]
            return None

    async def fake(*_a, **_k):  # type: ignore[no-untyped-def]
        return NoUser()

    monkeypatch.setattr(workflows, "_biostar", fake)
    c = SimpleNamespace(params={"employee": {"id": "003551"}}, input={})
    with pytest.raises(workflows.AppError, match="Chưa có user BioStar"):
        await workflows.biostar_enroll(c)
    NoUser.get_user = lambda *_a: _present()  # type: ignore[assignment,method-assign]
    done = await workflows.biostar_enroll(c)
    assert done.status == "done" and done.message.startswith("Giả định: đã đăng ký")
    assert assumed(rec, "biostar", "enroll").target == "003551"


async def _present():  # type: ignore[no-untyped-def]
    return {"user_id": "003551"}


async def test_rehire_existing_sdp_user_is_not_duplicated_and_warned(rec) -> None:  # type: ignore[no-untyped-def]
    rec.assume(
        "sdp",
        "POST /api/v3/users",
        "/api/v3/users",
        {"user": {"id": "9", "employee_id": "003551"}},
        "Giả định: x",
    )
    with respx.mock(assert_all_called=False) as r:
        r.get(f"{SDP}/api/v3/users").mock(
            return_value=httpx.Response(
                200,
                json={
                    **OK,
                    "users": [{"id": "1", "employee_id": "003551"}],
                    "list_info": {"has_more_rows": False},
                },
            )
        )
        async with SdpClient(sdp_ctx()) as sdp:
            users = await sdp.find_users("employee_id", "003551")
    assert [u["id"] for u in users] == ["1"]
    assert [e.note for e in rec.effects if e.op == "warning"] == [
        "SDP đã có user cùng Mã NV – khi chạy thật kiểm tra AD import có gộp không."
    ]


def test_assumed_sdp_user_has_title_and_department_and_warns_on_hidden_field() -> None:
    rec = DryRunRecorder(uuid.uuid4())
    p = {"employee_id": "003551", "upn": "a@corp.vn", "display_name": "A", "title": "Dev", "department": "IT"}
    ms._assume_synced_user(rec, cfg(), p)
    u = next(e for e in rec.effects if e.system == "sdp").payload["user"]
    assert u["job_title"] == "Dev" and u["department"] == {"name": "IT"}
    assert normalize.sdp_user(u, "employee_id")["department"] == "IT"
    rec2 = DryRunRecorder(uuid.uuid4())
    ms._assume_synced_user(rec2, cfg(sdp_user_employee_id_field="udf_fields.txt_token_id"), p)
    assert any(e.op == "warning" and "bị ẩn" in e.note for e in rec2.effects)


# ---- (4) offboard: move to Ban_Users -> Entra deletes the user ----
async def test_move_ban_assumes_entra_deletion_and_graph_returns_it(off, rec) -> None:  # type: ignore[no-untyped-def]
    off.ad.users = [acct(userAccountControl=514)]
    out = await ms.ad_move_ban(off_ctx())
    assert out.status == "done" and off.ad.calls == [("move", DN, BAN)]
    fx = assumed(rec, "msgraph", "deleted_user")
    assert fx.target == GUID and "Ban_Users" in fx.note
    with graph_router() as r:
        r.get(url__regex=rf"{G}/directory/deletedItems/[0-9a-f-]+$").mock(
            return_value=httpx.Response(404, json={})
        )
        async with GraphClient(graph_ctx()) as g:
            gone = await g.deleted_user(GUID)
            other = await g.deleted_user("22222222-2222-2222-2222-222222222222")
    assert gone and gone["id"] == GUID and gone["deletedDateTime"] and other is None


# ---- L1: keep the mailbox -> no child Job, an assumed schedule_job ----
async def test_keep_mailbox_schedules_no_child_job(off, rec) -> None:  # type: ignore[no-untyped-def]
    out = await ms.ad_move_ban(
        off_ctx({"mailbox_handover": True})
    )  # session=None: a real create_job would crash
    assert out.status == "done" and off.ad.calls == [("move", DN, RETAINED)]
    fx = assumed(rec, "lifecycle", "schedule_job")
    when = f"{today_vn() + timedelta(days=90):%d/%m/%Y}"
    assert fx.payload == {"workflow": "lifecycle.mailbox_release", "run_on": when}
    assert fx.note == f"Khi chạy thật: tạo Job Thu hồi mailbox, chạy ngày {when}."
    assert out.output["release_date"] == (today_vn() + timedelta(days=90)).isoformat()


# ---- Graph overlay: generic PATCH merge, licenseAssignmentStates ----
async def test_graph_overlay_merges_patch_and_license_states(rec) -> None:  # type: ignore[no-untyped-def]
    sku2 = "33333333-3333-3333-3333-333333333333"
    with graph_router() as r:
        r.get(f"{G}/users/{GUID}").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": GUID,
                    "accountEnabled": True,
                    "assignedLicenses": [{"skuId": SKU_E3}],
                    "licenseAssignmentStates": [{"skuId": SKU_E3, "state": "Active"}],
                },
            )
        )
        async with GraphClient(graph_ctx()) as g:
            rec.assume(
                "msgraph", f"PATCH /users/{GUID}", f"/users/{GUID}", {"accountEnabled": False}, "Giả định: x"
            )
            await g.swap_licenses(GUID, [sku2], [SKU_E3])
            u = await g.get_user(GUID)
    assert u and u["accountEnabled"] is False
    assert [a["skuId"] for a in u["assignedLicenses"]] == [sku2]
    assert [s["skuId"] for s in u["licenseAssignmentStates"]] == [sku2]
    assert "provisionedPlans" not in u  # the plan only appears through an assumed provision_plan


# ---- L6: AD matching like LDAP; L7: write to a vacated AD_DN is ignored with a warning ----
async def test_ad_employee_id_match_is_loose(directory, rec) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async with client() as c:
        await c.modify(AD_DN, {"employeeID": " 002100 "})
        assert [u["dn"] for u in await c.find_users("002100")] == [AD_DN]
        fake = await c.add_user(OU, "Moi", {"employeeID": "003551 ", "sAMAccountName": "moi"})
        assert [u["dn"] for u in await c.find_users("003551")] == [fake]
        assert await c.exists_any(" MOI ", None, None) == [fake]


async def test_ad_write_to_old_dn_after_move_is_ignored_and_warned(directory, rec) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async with client() as c:
        await c.move(AD_DN, OU2, None)
        new = f"CN=An Binh,{OU2}"
        await c.modify(AD_DN, {"title": "Stale"})
        assert (await c.get(new))["title"] == "Sales" and await c.get(AD_DN) is None
        assert [u["dn"] for u in await c.find_users("002100")] == [new]
    warns = [e for e in rec.effects if e.op == "warning" and e.system == "active_directory"]
    assert len(warns) == 1 and AD_DN in warns[0].note
