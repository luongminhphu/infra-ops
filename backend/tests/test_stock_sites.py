"""Phase 77: the stock (Kho thiết bị) only serves the configured SDP sites; filter off = the old behaviour."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx

from app.core.db import get_sessionmaker
from app.modules.lifecycle import workflows
from app.modules.lifecycle.models import LifecycleRequest
from app.modules.lifecycle.settings import LifecycleSettings
from app.modules.lifecycle.site_scope import employee_site_ok, in_stock_scope, site_in_scope
from tests.lifecycle_fixtures import ASSETS, SDP_USERS, sdp_ok
from tests.test_lifecycle_api import _sync, configured, mock_systems  # noqa: F401 (fixture)

HO, HN = {"name": "HO SITE"}, {"name": "HN SITE"}


# ------------------------------------------------------------------ pure helpers
def test_site_scope_rules() -> None:
    off = LifecycleSettings()
    assert off.stock_sites == [] and in_stock_scope({"site": None}, off) and in_stock_scope({}, off)
    s = LifecycleSettings(stock_sites=["  ho site ", "", "HO SITE", "  "])
    assert s.stock_sites == [
        "ho site",
        "HO SITE",
    ]  # stripped, empties dropped (case variants are the same site)
    assert in_stock_scope({"site": "Hồ Site"}, s)  # accents and case ignored
    assert in_stock_scope({"site": "HO SITE"}, s) and in_stock_scope({"site": " ho site"}, s)
    assert not in_stock_scope({"site": "HO SITE 2"}, s) and not in_stock_scope(
        {"site": "HO"}, s
    )  # equality only
    assert not in_stock_scope({"site": None}, s) and not site_in_scope("", s)
    # Employee at an unknown site is treated as in scope; a known other site is not.
    assert employee_site_ok(None, s) and employee_site_ok("HO SITE", s) and not employee_site_ok("HN SITE", s)


class _Client:
    def __init__(self, asset: dict[str, Any]) -> None:
        self.asset, self.writes = asset, []  # type: ignore[var-annotated]

    async def __aenter__(self) -> _Client:
        return self

    async def __aexit__(self, *a: object) -> None:
        return None

    async def get_asset(self, asset_id: str) -> dict[str, Any]:
        return self.asset

    async def update_asset(self, *a: object) -> dict[str, Any]:
        self.writes.append(a)
        return {}


@pytest.fixture(autouse=True)
def _allocation_today(monkeypatch):  # type: ignore[no-untyped-def]
    """The fixture RTRs start in November 2026: pin "today" of the allocation
    window and of the sync (jobs past their date start) so the tests do not drift with the clock."""
    from datetime import date

    from app.modules.lifecycle import inventory_api, sync

    for mod in (inventory_api, sync):
        monkeypatch.setattr(mod, "today_vn", lambda: date(2026, 12, 2))


async def test_assign_step_reads_the_live_site(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    live = {"id": "a4", "name": "PC-1", "state": {"name": "In Store"}, "site": HN}
    client = _Client(live)
    settings = LifecycleSettings(stock_sites=["HO SITE"])

    async def load(_: object) -> LifecycleSettings:
        return settings

    async def sdp(*_: object) -> _Client:
        return client

    monkeypatch.setattr(workflows, "load_module_settings", load)
    monkeypatch.setattr(workflows, "_sdp", sdp)
    ctx = SimpleNamespace(
        session=None,
        params={"assets": [{"id": "a4", "name": "PC-1"}], "sdp_user_id": "u1"},
        outputs={},
        step=SimpleNamespace(output=None, before_state=None),
    )
    out = await workflows.assign_assets(ctx)  # type: ignore[arg-type]
    assert out.status == "failed" and "HN SITE" in out.message and "Sửa site trên SDP" in out.message
    assert client.writes == []  # nothing written
    live["site"] = None
    assert (await workflows.assign_assets(ctx)).status == "failed"  # type: ignore[arg-type]
    live["site"] = HO
    assert (await workflows.assign_assets(ctx)).status == "done"  # type: ignore[arg-type]
    assert len(client.writes) == 1
    settings.stock_sites = []  # filter off: any site
    live["site"] = HN
    assert (await workflows.assign_assets(ctx)).status == "done"  # type: ignore[arg-type]


# ------------------------------------------------------------------ API
def _assets(extra: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """a2 monitor at HO, a4 PC at HN, a5 monitor without a site, a1 (assigned) at HN."""
    sites = {"a2": HO, "a4": HN, "a1": HN}
    out = [{**a, "site": sites[a["id"]]} if a["id"] in sites else a for a in ASSETS]
    out.append(
        {
            "id": "a5",
            "name": "HSC-MN-0005",
            "asset_tag": "MN0005",
            "product": {"name": "Dell P2422H", "product_type": {"name": "Monitor"}},
            "state": {"name": "In Store"},
        }
    )
    return out + (extra or [])


async def _set_sites(admin, sites: list[str]) -> list[str]:  # type: ignore[no-untyped-def]
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    r = await admin.put("/api/lifecycle/settings", json={**values, "stock_sites": sites})
    assert r.status_code == 200, r.text
    return r.json()["values"]["stock_sites"]


@pytest.fixture(autouse=True)
async def _filter_off_after(admin):  # type: ignore[no-untyped-def]
    """Settings outlive a test: leave the filter off for whatever runs next."""
    yield
    await _set_sites(admin, [])


def _user_site(routes, site: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
    users = [
        {**u, "department": {"name": "Kinh Doanh", "site": site}} if u["id"] == "u1" else u for u in SDP_USERS
    ]
    routes["users"].mock(return_value=httpx.Response(200, json=sdp_ok("users", users)))


def _stock(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["label"]: s for s in data["stock"]}


@respx.mock(assert_all_mocked=False, assert_all_called=False)
async def test_stock_filtered_by_site(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    routes["assets"].mock(return_value=httpx.Response(200, json=sdp_ok("assets", _assets())))
    _user_site(routes, HO)
    await _sync()

    # Filter off (default): everything in stock, as before.
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    assert plan["stock_sites"] == [] and plan["out_of_scope"] == {"count": 0, "held": 0}
    assert _stock(plan)["Màn hình"]["in_store"] == 2 and _stock(plan)["PC"]["in_store"] == 1
    off = (await admin.get("/api/lifecycle/stock")).json()
    assert {i["id"] for i in off["items"]} == {"a2", "a4", "a5"} and off["out_of_scope"]["count"] == 0
    assert {i["id"] for i in (await admin.get("/api/lifecycle/assets/in-store")).json()["items"]} == {
        "a2", "a4", "a5"
    }  # fmt: skip

    # Site summary for the settings page: sites seen among unassigned stock + assets without a site.
    seen = (await admin.get("/api/lifecycle/settings/stock-sites")).json()
    assert seen["sites"] == [{"name": "HN SITE", "count": 1}, {"name": "HO SITE", "count": 1}]
    assert seen["no_site"] == 1  # a1 is assigned (not counted), a5 has no site

    # Filter on (equality after fold, validator strips and drops empties).
    assert await _set_sites(admin, [" ho site ", ""]) == ["ho site"]
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    stock = _stock(plan)
    assert stock["Màn hình"]["in_store"] == 1 and [i["id"] for i in stock["Màn hình"]["items"]] == ["a2"]
    assert "PC" not in stock  # the HN PC is not offered
    assert plan["out_of_scope"] == {"count": 2, "held": 0}
    req = next(r for r in plan["requests"] if r["employee_id"] == "003551")
    assert [a["id"] for a in {ln["label"]: ln for ln in req["lines"]}["Màn hình"]["reuse"]] == ["a2"]

    page = (await admin.get("/api/lifecycle/stock")).json()
    assert [i["id"] for i in page["items"]] == ["a2"] and page["stock_sites"] == ["ho site"]
    assert {i["id"]: i["site"] for i in page["out_of_scope"]["items"]} == {"a4": "HN SITE", "a5": None}
    picker = (await admin.get("/api/lifecycle/assets/in-store")).json()
    assert [a["id"] for a in picker["items"]] == ["a2"] and picker["stock_sites"] == ["ho site"]

    # Bulk state change / mark: out-of-scope and unknown ids are refused before any job exists.
    for bad in ("a4", "a5", "nope"):
        r = await admin.post(
            "/api/lifecycle/stock/state", json={"assets": [{"id": bad, "tag": "X"}], "to": "pending"}
        )
        assert r.json()["error"]["code"] == "asset_out_of_site", (bad, r.text)
    mixed = await admin.post(
        "/api/lifecycle/stock/state", json={"assets": [{"id": "a2"}, {"id": "a4"}], "to": "in_repair"}
    )
    assert mixed.json()["error"]["code"] == "asset_out_of_site"
    mark = await admin.post("/api/lifecycle/stock/returned", json={"asset_ids": ["a4"], "returned": True})
    assert mark.json()["error"]["code"] == "asset_out_of_site"
    ok = await admin.post("/api/lifecycle/stock/returned", json={"asset_ids": ["a2"], "returned": True})
    assert ok.status_code == 200
    await admin.post("/api/lifecycle/stock/returned", json={"asset_ids": ["a2"], "returned": False})
    ok = await admin.post(
        "/api/lifecycle/stock/state", json={"assets": [{"id": "a2", "tag": "MN0001"}], "to": "in_repair"}
    )
    assert ok.status_code == 201

    # Stocktake is untouched by the filter: HN / no-site assets are still in the book.
    st = (
        await admin.post("/api/lifecycle/stocktakes", json={"name": "Kiểm kê site", "cutoff": "2026-12-31"})
    ).json()
    items = (await admin.get(f"/api/lifecycle/stocktakes/{st['id']}")).json()["items"]
    assert {"a1", "a2", "a4", "a5"} <= {i["asset_id"] for i in items}


@respx.mock(assert_all_mocked=False, assert_all_called=False)
async def test_job_draft_assets_and_picked_flag(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    routes["assets"].mock(return_value=httpx.Response(200, json=sdp_ok("assets", _assets())))
    _user_site(routes, HO)
    await _sync()
    await _set_sites(admin, ["HO SITE"])
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    job = next(r for r in plan["requests"] if r["employee_id"] == "003551")["job"]
    url = f"/api/lifecycle/jobs/{job['id']}/params"

    def asset(i: str) -> dict[str, str]:
        return {"id": i, "name": f"asset {i}"}

    refused = await admin.put(url, json={"version": job["version"], "assets": [asset("a4")]})
    assert refused.json()["error"]["code"] == "asset_out_of_site"
    refused = await admin.put(url, json={"version": job["version"], "assets": [asset("a5")]})
    assert refused.json()["error"]["code"] == "asset_out_of_site"
    put = await admin.put(url, json={"version": job["version"], "assets": [asset("a2")]})
    assert put.status_code == 200, put.text
    version = put.json()["version"]

    # The asset's site is changed on SDP later: it stays on the draft (flagged), new out-of-scope ones are refused.
    moved = [{**a, "site": HN} if a["id"] == "a2" else a for a in _assets()]
    routes["assets"].mock(return_value=httpx.Response(200, json=sdp_ok("assets", moved)))
    await _sync()
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    assert plan["out_of_scope"]["held"] == 1
    req = next(r for r in plan["requests"] if r["employee_id"] == "003551")
    [picked] = {ln["label"]: ln for ln in req["lines"]}["Màn hình"]["picked"]
    assert picked["id"] == "a2" and picked["out_of_scope"] is True
    same = await admin.put(url, json={"version": version, "assets": [asset("a2")]})
    assert same.status_code == 200, same.text
    more = await admin.put(
        url, json={"version": same.json()["version"], "assets": [asset("a2"), asset("a5")]}
    )
    assert more.json()["error"]["code"] == "asset_out_of_site"
    cleared = await admin.put(url, json={"version": same.json()["version"], "assets": []})
    assert cleared.status_code == 200, cleared.text


@respx.mock(assert_all_mocked=False, assert_all_called=False)
async def test_request_at_another_site_is_not_allocated(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    await _set_sites(admin, [])
    routes["assets"].mock(return_value=httpx.Response(200, json=sdp_ok("assets", _assets())))
    _user_site(routes, HN)  # the employee sits at HN SITE
    await _sync()
    before = (await admin.get("/api/lifecycle/allocation")).json()
    assert next(r for r in before["requests"] if r["employee_id"] == "003551")["status"] != "other_site"
    await _set_sites(admin, ["HO SITE"])
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    req = next(r for r in plan["requests"] if r["employee_id"] == "003551")
    assert req["status"] == "other_site" and req["other_site"] == "HN SITE" and req["lines"] == []
    assert _stock(plan)["Màn hình"]["to_buy"] == 0 and _stock(plan)["Laptop"]["to_buy"] == 0
    assert _stock(plan)["Màn hình"]["planned"] == 0  # no HO stock is held for them
    # No SDP user site: the free-text work location never excludes the request, it only warns softly.
    _user_site(routes, {"name": ""})
    await _sync()
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    req = next(r for r in plan["requests"] if r["employee_id"] == "003551")
    assert req["status"] != "other_site" and req["other_site"] is None
    assert req["site_warning"] == "Chi nhánh 1"
    assert req["lines"]  # allocated like any other request (an other-site request has no lines)


@respx.mock(assert_all_mocked=False, assert_all_called=False)
async def test_ho_employee_without_sdp_user_is_not_other_site(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    routes["assets"].mock(return_value=httpx.Response(200, json=sdp_ok("assets", _assets())))
    routes["users"].mock(return_value=httpx.Response(200, json=sdp_ok("users", [])))  # no SDP user at all
    await _sync()
    await _set_sites(admin, ["HO SITE"])
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    req = next(r for r in plan["requests"] if r["employee_id"] == "003551")
    assert req["status"] != "other_site" and req["site_warning"] == "Chi nhánh 1"
    # Work location in free text ("Trụ Sở Chính") is not an SDP site, yet the HO employee still counts.
    async with get_sessionmaker()() as s:
        r = await s.get(LifecycleRequest, req["id"])
        r.fields = {**(r.fields or {}), "work_location": "Trụ Sở Chính"}  # type: ignore[union-attr]
        await s.commit()
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    req = next(r for r in plan["requests"] if r["employee_id"] == "003551")
    assert req["status"] != "other_site" and req["site_warning"] == "Trụ Sở Chính"
    assert req["lines"]  # allocated like any other request (an other-site request has no lines)


@respx.mock(assert_all_mocked=False, assert_all_called=False)
async def test_other_site_request_keeps_its_picked_asset(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    routes = mock_systems(respx_mock)
    routes["assets"].mock(return_value=httpx.Response(200, json=sdp_ok("assets", _assets())))
    _user_site(routes, HO)
    await _sync()
    await _set_sites(admin, ["HO SITE"])
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    job = next(r for r in plan["requests"] if r["employee_id"] == "003551")["job"]
    put = await admin.put(
        f"/api/lifecycle/jobs/{job['id']}/params",
        json={"version": job["version"], "assets": [{"id": "a2", "name": "asset a2"}]},
    )
    assert put.status_code == 200, put.text
    _user_site(routes, HN)  # the employee moves to HN SITE after the pick
    await _sync()
    plan = (await admin.get("/api/lifecycle/allocation")).json()
    req = next(r for r in plan["requests"] if r["employee_id"] == "003551")
    assert req["status"] == "other_site"
    [picked] = {ln["label"]: ln for ln in req["lines"]}["Màn hình"]["picked"]
    assert picked["id"] == "a2"
    assert all(ln["buy"] == 0 and ln["wait"] == 0 for ln in req["lines"])
    items = {i["id"]: i for i in _stock(plan)["Màn hình"]["items"]}
    assert items["a2"]["reserved_for"]["chosen"] is True  # still held, not suggested to another request
    assert _stock(plan)["Màn hình"]["to_buy"] == 0
    # An id the sync has never seen is refused while the filter is on.
    unknown = await admin.put(
        f"/api/lifecycle/jobs/{job['id']}/params",
        json={
            "version": put.json()["version"],
            "assets": [{"id": "a2", "name": "x"}, {"id": "zz9", "name": "x"}],
        },
    )
    assert unknown.json()["error"]["code"] == "asset_out_of_site"


@respx.mock(assert_all_mocked=False, assert_all_called=False)
async def test_state_job_rereads_the_site_live(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    from app.core.db import get_sessionmaker
    from app.core.workflow.engine import pump
    from tests.personal_keys import give_personal_keys
    from tests.test_lifecycle_api import SDP

    sdp_profile, _ = configured
    routes = mock_systems(respx_mock)
    routes["assets"].mock(return_value=httpx.Response(200, json=sdp_ok("assets", _assets())))
    await _sync()
    await _set_sites(admin, ["HO SITE"])
    await give_personal_keys(sdp_profile["id"], "admin@test.local")
    puts: list[str] = []

    def asset(request: httpx.Request) -> httpx.Response:
        puts.append(request.method)
        ok = {"response_status": {"status_code": 2000, "status": "success"}}
        # The snapshot said HO SITE, but on SDP the asset has been moved to HN SITE since.
        return httpx.Response(
            200, json={**ok, "asset": {"id": "a2", "state": {"name": "In Store"}, "site": HN}}
        )

    respx_mock.route(url__regex=rf"{SDP}/api/v3/assets/a2$").mock(side_effect=asset)
    job = (
        await admin.post(
            "/api/lifecycle/stock/state", json={"assets": [{"id": "a2", "tag": "MN0001"}], "to": "in_repair"}
        )
    ).json()["job_id"]
    async with get_sessionmaker()() as s:
        await pump(s)
    j = (await admin.get(f"/api/core/jobs/{job}")).json()
    assert j["status"] == "failed" and "HN SITE" in j["steps"][0]["message"], j["steps"][0]["message"]
    assert "PUT" not in puts  # nothing written
