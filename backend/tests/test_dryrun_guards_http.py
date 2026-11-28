"""Dry-run write guards of the SDP, BioStar and Graph clients: no write request ever leaves the process."""

from __future__ import annotations

import json
import re
import uuid

import httpx
import pytest
import respx

from app.core.connectors import dryrun
from app.core.connectors.base import ConnectionContext, Purpose
from app.core.connectors.biostar import BioStarClient, BioStarConfig
from app.core.connectors.dryrun import DryRunRecorder
from app.core.connectors.http import DryRunBlocked
from app.core.connectors.msgraph import GraphClient, MsGraphConfig
from app.core.connectors.sdp import SdpClient, SdpConfig

SDP = "https://sdp.test"
BIO = "https://bio.test"
G = "https://graph.microsoft.com/v1.0"
L = "https://login.microsoftonline.com"
TENANT = "11111111-2222-3333-4444-555555555555"
UID = "aaaaaaaa-1111-2222-3333-444444444444"
TOKEN_URL = f"{L}/{TENANT}/oauth2/v2.0/token"


def sdp_ctx(dry: bool = True) -> ConnectionContext:
    return ConnectionContext(SDP, SdpConfig(), Purpose.WRITE, "api_key", {}, {"api_key": "k"}, 5, dry)


def bio_ctx(dry: bool = True) -> ConnectionContext:
    return ConnectionContext(
        BIO, BioStarConfig(), Purpose.WRITE, "username_password", {"username": "u"}, {"password": "p"}, 5, dry
    )


def graph_ctx(dry: bool = True) -> ConnectionContext:
    return ConnectionContext(
        G,
        MsGraphConfig(tenant_id=TENANT),
        Purpose.WRITE,
        "oauth2_client_credentials",
        {"client_id": "cid"},
        {"client_secret": "s"},
        5,
        dry,
    )


@pytest.fixture
def rec():  # type: ignore[no-untyped-def]
    with dryrun.use(DryRunRecorder(uuid.uuid4())) as r:
        yield r


def non_get(router: respx.MockRouter) -> list[str]:
    return [
        f"{c.request.method} {c.request.url.path}"
        for c in router.calls
        if c.request.method != "GET" and not c.request.url.path.endswith(("/login", "/logout", "/token"))
    ]


def assert_effects(rec: DryRunRecorder, n: int) -> None:
    assert len(rec.effects) == n
    json.dumps([e.payload for e in rec.effects])
    json.dumps([e.response for e in rec.effects])


async def test_sdp_writes_recorded_not_sent(rec: DryRunRecorder) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.route().mock(return_value=httpx.Response(500))
        async with SdpClient(sdp_ctx()) as c:
            asset = await c.create_asset({"name": "PC1"})
            assert asset["name"] == "PC1" and asset["id"].isdigit()
            assert (await c.update_asset("7", "In Use", "3"))["id"] == "7"
            assert (await c.set_asset_state("7", "In Store"))["state"] == {"name": "In Store"}
            note = await c.add_note("5", "<p>x</p>")
            assert note["note"]["id"].isdigit() and note["response_status"]["status"] == "success"
            assert (await c.set_request_status("5", "Closed"))["request"]["id"] == "5"
            assert (await c.set_request_technician("5", 9))["request"]["technician"] == {"id": 9}
            out = await c.post_file(
                "/api/v3/requests/5/attachments", "file", "a.pdf", b"%PDF", "application/pdf"
            )
            assert out["files"][0]["name"] == "a.pdf"
        assert non_get(router) == [] and not router.calls
    assert_effects(rec, 7)
    assert rec.effects[-1].payload["data"]["bytes"] == 4  # sanitized, no raw bytes


async def test_sdp_backstop_blocks_direct_client_use(rec: DryRunRecorder) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.route().mock(return_value=httpx.Response(200, json={}))
        async with SdpClient(sdp_ctx()) as c:
            with pytest.raises(DryRunBlocked):
                await c._client.post("/api/v3/assets")
            await c._client.get("/api/v3/assets")  # reads pass
        assert [x.request.method for x in router.calls] == ["GET"]


async def test_biostar_writes_recorded_not_sent(rec: DryRunRecorder) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.post("/api/login").mock(
            return_value=httpx.Response(200, headers={"bs-session-id": "s"}, json={})
        )
        router.post("/api/logout").mock(return_value=httpx.Response(200))
        router.route().mock(return_value=httpx.Response(500))
        async with BioStarClient(bio_ctx()) as c:
            created = await c.create_user({"user_id": "003551", "name": "A"})
            assert created["UserCollection"]["rows"][0]["user_id"] == "003551"
            await c.update_user("003551", {"name": "B"})
            await c.delete_user("003551")
            with pytest.raises(DryRunBlocked):
                await c._read("POST", "/api/users", json={})
            with pytest.raises(DryRunBlocked):
                await c._client.post("/api/users")
        assert non_get(router) == []
    assert_effects(rec, 3)
    assert rec.effects[2].target == "/api/users id=003551"


async def test_biostar_read_post_allowed(rec: DryRunRecorder) -> None:
    from datetime import UTC, datetime

    with respx.mock(assert_all_called=False) as router:
        router.post("/api/login").mock(
            return_value=httpx.Response(200, headers={"bs-session-id": "s"}, json={})
        )
        router.post("/api/logout").mock(return_value=httpx.Response(200))
        router.post("/api/events/search").mock(
            return_value=httpx.Response(200, json={"EventCollection": {"rows": [{"id": 1}]}})
        )
        async with BioStarClient(bio_ctx()) as c:
            now = datetime.now(UTC)
            assert await c.search_events(["1"], now, now) == [{"id": 1}]
    assert rec.effects == []


async def test_graph_writes_recorded_not_sent(rec: DryRunRecorder) -> None:
    sku = "bbbbbbbb-1111-2222-3333-444444444444"
    with respx.mock(assert_all_called=False) as router:
        router.route().mock(return_value=httpx.Response(500))
        async with GraphClient(graph_ctx()) as c:
            await c.set_usage_location(UID, "VN")
            await c.assign_licenses(UID, [sku])
            await c.swap_licenses(UID, [sku], [])
            await c.revoke_sessions(UID)
            created = await c._call("POST", "/users", json={"displayName": "A"})
            assert created and uuid.UUID(created["id"]) and created["displayName"] == "A"
            assert c._uid(created["id"])
            with pytest.raises(DryRunBlocked):
                await c._client.patch("/users/x")
        assert not router.calls
    assert_effects(rec, 5)


async def test_graph_token_post_allowed_but_other_auth_post_blocked(rec: DryRunRecorder) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "t"}))
        async with GraphClient(graph_ctx()) as c:
            assert await c.token() == "t"
            with pytest.raises(DryRunBlocked):
                await c._auth.post("/other")


@pytest.mark.parametrize("kind", ["sdp", "bio", "graph"])
async def test_recorder_active_but_live_connection_fails_closed(rec: DryRunRecorder, kind: str) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.route().mock(return_value=httpx.Response(200, json={}))
        with pytest.raises(RuntimeError, match="connection is live"):
            if kind == "sdp":
                async with SdpClient(sdp_ctx(False)) as c:
                    await c.add_note("1", "x")
            elif kind == "bio":
                async with BioStarClient(bio_ctx(False)) as b:
                    await b.delete_user("1")
            else:
                async with GraphClient(graph_ctx(False)) as g:
                    await g.revoke_sessions(UID)
        assert not router.calls


@pytest.mark.parametrize("kind", ["sdp", "bio", "graph"])
async def test_dry_run_without_recorder_fails_closed(kind: str) -> None:
    assert dryrun.active() is None
    with respx.mock(assert_all_called=False) as router:
        with pytest.raises(RuntimeError, match="without recorder"):
            if kind == "sdp":
                async with SdpClient(sdp_ctx()) as c:
                    await c.add_note("1", "x")
            elif kind == "bio":
                async with BioStarClient(bio_ctx()) as b:
                    await b.delete_user("1")
            else:
                async with GraphClient(graph_ctx()) as g:
                    await g.revoke_sessions(UID)
        assert not router.calls


async def test_live_behaviour_unchanged_without_recorder() -> None:
    with respx.mock() as router:
        route = router.post(re.compile(r".*/api/v3/assets")).mock(
            return_value=httpx.Response(
                200, json={"asset": {"id": "1"}, "response_status": {"status": "success"}}
            )
        )
        async with SdpClient(sdp_ctx(False)) as c:
            assert (await c.create_asset({"name": "x"})) == {"id": "1"}
        assert route.called


async def test_biostar_base_url_path_prefix_login_in_dry_run(rec: DryRunRecorder) -> None:
    ctx = bio_ctx()
    ctx = ConnectionContext(
        BIO + "/bs2", ctx.config, ctx.purpose, ctx.auth_type, ctx.public, ctx.secrets, 5, True
    )
    with respx.mock(assert_all_called=False) as router:
        login = router.post(f"{BIO}/bs2/api/login").mock(
            return_value=httpx.Response(200, json={"User": {}}, headers={"bs-session-id": "s"})
        )
        router.post(f"{BIO}/bs2/api/logout").mock(return_value=httpx.Response(200))
        async with BioStarClient(ctx) as c:
            await c.login()
            with pytest.raises(DryRunBlocked):
                await c._client.post("/api/users")
    assert login.called
