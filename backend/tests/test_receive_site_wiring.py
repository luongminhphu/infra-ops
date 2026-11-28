"""Phase 77 wiring: receive (workload) -> SDP asset with a site -> lifecycle sync -> stock filter sees it."""

from __future__ import annotations

import httpx
import respx

from app.core.db import get_sessionmaker
from app.core.workflow.engine import pump
from tests.lifecycle_fixtures import sdp_ok
from tests.test_lifecycle_api import _sync, configured, mock_systems  # noqa: F401 (fixture)
from tests.test_stock_sites import _filter_off_after, _set_sites  # noqa: F401 (fixture)
from tests.test_workload import PNG, close_body, sdp  # noqa: F401 (fixture)


@respx.mock(assert_all_mocked=False, assert_all_called=False)
async def test_received_asset_is_visible_to_the_site_filter(
    client, admin, sdp, configured, respx_mock
) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await client.login("wl-mgr@test.local")
    cat = (
        await client.post(
            "/api/workload/catalog",
            json={"name": "Laptop site", "unit_price": 1_000_000, "sdp_product": "Dell Latitude 5440"},
        )
    ).json()
    p = (
        await client.post(
            "/api/workload/purchases",
            json={"kind": "new", "item": "Laptop", "quantity": 1, "catalog_item_id": cat["id"]},
        )
    ).json()
    await client.post(
        f"/api/workload/purchases/{p['id']}/evidence", files={"file": ("ok.png", PNG, "image/png")}
    )
    await client.patch(f"/api/workload/purchases/{p['id']}", json={"status": "approved"})
    po = next(
        o
        for o in (await client.get("/api/workload/pos")).json()["open"]
        if any(i["id"] == p["id"] for i in o["items"])
    )
    await client.post(f"/api/workload/pos/{po['id']}/close", json=close_body(po))
    r = await client.post(
        f"/api/workload/purchases/{p['id']}/receive", json={"units": [{"serial": "SN-SITE"}]}
    )
    assert r.status_code == 200, r.text
    async with get_sessionmaker()() as s:
        await pump(s)
    [created] = sdp.assets[-1:]
    assert created["site"] == {"name": "HO SITE"} and created["state"] == {"name": "In Store"}

    # The lifecycle sync reads that SDP asset back; with the filter on the stock still sees it.
    routes = mock_systems(respx_mock)
    # SDP fills in the product type of the product when it stores the asset.
    stored = {**created, "product": {**created["product"], "product_type": {"name": "Laptop"}}}
    routes["assets"].mock(return_value=httpx.Response(200, json=sdp_ok("assets", [stored])))
    await _sync()
    await _set_sites(admin, ["HO SITE"])
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    ids = {i["id"] for s in plan["stock"] for i in s["items"]}
    assert created["id"] in ids and plan["out_of_scope"]["count"] == 0
