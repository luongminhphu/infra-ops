"""Dry-run read-your-writes overlay of the SDP and BioStar clients (write method -> read method table in the code)."""

from __future__ import annotations

import uuid

import httpx
import pytest
import respx

from app.core.connectors import dryrun
from app.core.connectors.biostar import BioStarClient
from app.core.connectors.dryrun import DryRunRecorder
from app.core.connectors.sdp import SdpClient
from tests.test_dryrun_guards_http import BIO, SDP, bio_ctx, sdp_ctx

OK = {"response_status": {"status_code": 2000, "status": "success"}}


@pytest.fixture
def rec():  # type: ignore[no-untyped-def]
    with dryrun.use(DryRunRecorder(uuid.uuid4())) as r:
        yield r


def sdp_router() -> respx.MockRouter:
    router = respx.mock(assert_all_called=False)
    router.get(f"{SDP}/api/v3/assets/7").mock(
        return_value=httpx.Response(
            200,
            json={
                **OK,
                "asset": {"id": "7", "state": {"name": "In Store"}, "user": {"id": "1", "name": "A"}},
            },
        )
    )
    router.get(f"{SDP}/api/v3/assets/8").mock(
        return_value=httpx.Response(200, json={**OK, "asset": {"id": "8", "state": {"name": "In Store"}}})
    )
    router.get(f"{SDP}/api/v3/assets").mock(
        return_value=httpx.Response(
            200,
            json={
                **OK,
                "assets": [{"id": "7", "serial_number": "S7", "user": {"id": "1"}}],
                "list_info": {"has_more_rows": False},
            },
        )
    )
    router.get(f"{SDP}/api/v3/requests/5").mock(
        return_value=httpx.Response(
            200, json={**OK, "request": {"id": "5", "status": {"name": "Open"}, "subject": "x"}}
        )
    )
    router.get(f"{SDP}/api/v3/requests/5/notes").mock(
        return_value=httpx.Response(200, json={**OK, "notes": [{"id": "1", "description": "old"}]})
    )
    router.get(f"{SDP}/api/v3/requests/5/attachments").mock(
        return_value=httpx.Response(200, json={**OK, "attachments": [{"id": "2", "name": "a.pdf"}]})
    )
    return router


def writes(router: respx.MockRouter) -> list[str]:
    return [str(c.request.method) for c in router.calls if c.request.method != "GET"]


async def test_sdp_update_asset_reflected(rec: DryRunRecorder) -> None:
    with sdp_router() as router:
        async with SdpClient(sdp_ctx()) as c:
            assert (await c.get_asset("7"))["user"]["id"] == "1"
            await c.update_asset("7", "In Use", "3")
            a = await c.get_asset("7")
            assert a["state"] == {"name": "In Use"} and a["user"] == {"id": "3"}
            assert await c.assets_of_user("1") == []  # moved away
            assert [x["id"] for x in await c.assets_of_user("3")] == ["7"]  # moved to
            await c.update_asset("7", "In Store", None)
            assert (await c.get_asset("7"))["user"] is None
            await c.update_asset("8", "In Use", "3")  # not in the real list for user 3
            assert sorted(x["id"] for x in await c.assets_of_user("3")) == ["8"]
        assert writes(router) == []


async def test_sdp_set_asset_state_keeps_user(rec: DryRunRecorder) -> None:
    with sdp_router() as router:
        async with SdpClient(sdp_ctx()) as c:
            await c.set_asset_state("7", "Disposed")
            a = await c.get_asset("7")
            assert a["state"] == {"name": "Disposed"} and a["user"]["id"] == "1"
            assert [x["id"] for x in await c.assets_of_user("1")] == ["7"]
            assert [x["state"] for x in await c.find_assets("serial_number", "S7")] == [{"name": "Disposed"}]
            assert await c.find_assets("state.name", "In Store") == []  # patched field no longer matches
        assert writes(router) == []


async def test_sdp_create_asset_visible_without_network(rec: DryRunRecorder) -> None:
    with sdp_router() as router:
        async with SdpClient(sdp_ctx()) as c:
            fake = await c.create_asset({"name": "PC9", "serial_number": "ZZ", "user": {"id": "3"}})
            fid = fake["id"]
            n = router.calls.call_count
            assert (await c.get_asset(fid))["name"] == "PC9"
            assert router.calls.call_count == n  # no GET for a fake id
            # the mocked search returns asset 7 for any criteria; the fake one is added when the field matches
            assert [a["id"] for a in await c.find_assets("serial_number", "zz")] == ["7", fid]
            assert fid not in [a["id"] for a in await c.find_assets("serial_number", "nope")]
            assert [a["id"] for a in await c.find_assets("serial_number", "S7")] == ["7"]
            assert fid in [a["id"] for a in await c.assets_of_user("3")]
            await c.update_asset(fid, "In Use", "4")
            assert (await c.get_asset(fid))["user"] == {"id": "4"}
            assert fid not in [a["id"] for a in await c.assets_of_user("3")]
        assert writes(router) == []


async def test_sdp_request_overlay(rec: DryRunRecorder) -> None:
    with sdp_router() as router:
        async with SdpClient(sdp_ctx()) as c:
            await c.add_note("5", "<p>hi</p>")
            await c.add_note("6", "<p>other request</p>")
            notes = await c.request_notes("5")
            assert [n["description"] for n in notes] == ["old", "<p>hi</p>"]
            await c.post_file("/api/v3/requests/5/upload", "f", "x.pdf", b"%PDF", "application/pdf")
            await c.post_file("/api/v3/requests/6/upload", "f", "y.pdf", b"%PDF", "application/pdf")
            assert [a["name"] for a in await c.request_attachments("5")] == ["a.pdf", "x.pdf"]
            await c.set_request_status("5", "Closed")
            await c.set_request_technician("5", 12)
            r = await c.get_request("5")
            assert r["status"] == {"name": "Closed"} and r["technician"] == {"id": 12} and r["subject"] == "x"
        assert writes(router) == []


async def test_sdp_other_recorder_and_live_see_nothing(rec: DryRunRecorder) -> None:
    with sdp_router() as router:
        async with SdpClient(sdp_ctx()) as c:
            await c.update_asset("7", "In Use", "3")
            await c.add_note("5", "n")
        with dryrun.use(DryRunRecorder(uuid.uuid4())):  # another Job
            async with SdpClient(sdp_ctx()) as c:
                assert (await c.get_asset("7"))["user"]["id"] == "1"
                assert len(await c.request_notes("5")) == 1
        async with SdpClient(sdp_ctx(dry=False)) as c:  # not a dry run: no overlay even with a recorder set
            assert (await c.get_asset("7"))["user"]["id"] == "1"
        assert writes(router) == []


def bio_router() -> respx.MockRouter:
    router = respx.mock(assert_all_called=False)
    router.post(f"{BIO}/api/login").mock(
        return_value=httpx.Response(200, json={"User": {}}, headers={"bs-session-id": "s"})
    )
    router.post(f"{BIO}/api/logout").mock(return_value=httpx.Response(200))
    router.get(f"{BIO}/api/users/003551").mock(
        return_value=httpx.Response(
            200,
            json={
                "User": {
                    "user_id": "003551",
                    "name": "Real",
                    "disabled": "false",
                    "access_groups": [{"id": "1"}],
                }
            },
        )
    )
    router.get(f"{BIO}/api/users/404").mock(return_value=httpx.Response(404, json={}))
    router.get(f"{BIO}/api/users").mock(
        return_value=httpx.Response(
            200,
            json={
                "UserCollection": {
                    "total": 2,
                    "rows": [
                        {"user_id": "003551", "name": "Real", "disabled": "false"},
                        {"user_id": "000001", "name": "Other"},
                    ],
                }
            },
        )
    )
    return router


def bio_writes(router: respx.MockRouter) -> list[str]:
    return [
        f"{c.request.method} {c.request.url.path}"
        for c in router.calls
        if c.request.method != "GET" and not c.request.url.path.endswith(("/login", "/logout"))
    ]


async def test_biostar_create_update_delete(rec: DryRunRecorder) -> None:
    with bio_router() as router:
        async with BioStarClient(bio_ctx()) as c:
            await c.create_user({"user_id": "009999", "name": "New", "disabled": "false"})
            n = router.calls.call_count
            assert (await c.get_user("009999"))["name"] == "New"
            assert router.calls.call_count == n  # fake user: no GET
            assert sorted(u["user_id"] for u in await c.list_users()) == ["000001", "003551", "009999"]
            await c.update_user("009999", {"disabled": "true", "access_groups": []})
            assert (await c.get_user("009999"))["disabled"] == "true"
            await c.update_user("003551", {"disabled": "true", "access_groups": []})
            u = await c.get_user("003551")
            assert u["disabled"] == "true" and u["access_groups"] == [] and u["name"] == "Real"
            by_id = {r["user_id"]: r for r in await c.list_users()}
            assert by_id["003551"]["disabled"] == "true"
            await c.delete_user("003551")
            assert await c.get_user("003551") is None
            await c.delete_user("009999")
            assert await c.get_user("009999") is None
            assert [r["user_id"] for r in await c.list_users()] == ["000001"]
            await c.create_user({"user_id": "003551", "name": "Again"})  # delete then create the same id
            assert (await c.get_user("003551"))["name"] == "Again"
            assert {r["user_id"]: r["name"] for r in await c.list_users()} == {
                "000001": "Other",
                "003551": "Again",
            }
        assert bio_writes(router) == []


async def test_biostar_other_recorder_sees_nothing(rec: DryRunRecorder) -> None:
    with bio_router() as router:
        async with BioStarClient(bio_ctx()) as c:
            await c.delete_user("003551")
            assert await c.get_user("003551") is None
        with dryrun.use(DryRunRecorder(uuid.uuid4())):
            async with BioStarClient(bio_ctx()) as c:
                assert (await c.get_user("003551"))["name"] == "Real"
                assert len(await c.list_users()) == 2
        assert bio_writes(router) == []
