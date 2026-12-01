"""Sync stores the BioStar group tree per source; a failing tree read never disables reconciliation (F1)."""

from __future__ import annotations

from uuid import UUID

import httpx
import respx
from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.modules.lifecycle.models import Snapshot, SyncRun
from tests import test_lifecycle_api
from tests.test_lifecycle_api import BS, BS_OFFICE, _sync, mock_systems

configured = test_lifecycle_api.configured  # re-exported fixture


def _groups(rows: list, total: int | None = None) -> httpx.Response:  # type: ignore[type-arg]
    coll: dict = {"rows": rows}  # type: ignore[type-arg]
    if total is not None:
        coll["total"] = str(total)
    return httpx.Response(200, json={"UserGroupCollection": coll})


async def _snap(run_id: str, system: str) -> list[Snapshot]:
    async with get_sessionmaker()() as s:
        return list(
            (
                await s.scalars(
                    select(Snapshot).where(Snapshot.run_id == UUID(run_id), Snapshot.system == system)
                )
            ).all()
        )


async def _run_errors(run_id: str) -> dict:  # type: ignore[type-arg]
    async with get_sessionmaker()() as s:
        return (await s.get(SyncRun, UUID(run_id))).errors or {}


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_groups_stored_per_source_and_same_id_does_not_collide(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    mock_systems(respx_mock)
    respx_mock.get(f"{BS}/api/user_groups").mock(
        return_value=_groups(
            [
                {"id": "1", "name": "All Users", "parent_id": {"id": "1", "name": "All Users"}},
                {"id": 1002, "name": "FL-05", "parent_id": {"id": "1", "name": "All Users"}},
                {"id": "1003", "name": "IT", "parent_id": "1002"},
            ],
            total=3,
        )
    )
    rid = (await _sync())["run_id"]
    snaps = {s.external_id: s.data for s in await _snap(rid, "biostar_group")}
    assert set(snaps) == {"1@BS E2E", "1002@BS E2E", "1003@BS E2E"}
    assert snaps["1003@BS E2E"] == {
        "ref": "1003@BS E2E",
        "id": "1003",
        "name": "IT",
        "parent_id": "1002",
        "source": "BS E2E",
    }
    assert snaps["1002@BS E2E"]["parent_id"] == "1"


async def _add_office(admin, respx_mock, groups) -> None:  # type: ignore[no-untyped-def]
    respx_mock.post(f"{BS_OFFICE}/api/login").mock(
        return_value=httpx.Response(200, headers={"bs-session-id": "o"}, json={"User": {}})
    )
    respx_mock.get(f"{BS_OFFICE}/api/users").mock(
        return_value=httpx.Response(
            200, json={"UserCollection": {"total": "1", "rows": [{"user_id": "1003551", "name": "O"}]}}
        )
    )
    respx_mock.get(f"{BS_OFFICE}/api/user_groups").mock(return_value=groups)
    respx_mock.post(f"{BS_OFFICE}/api/logout").mock(return_value=httpx.Response(200, json={}))
    prof = (
        await admin.post(
            "/api/core/connections",
            json={
                "system_type": "biostar",
                "name": "BS Tree B",
                "base_url": BS_OFFICE,
                "config": {"verify_tls": False},
            },
        )
    ).json()
    await admin.put(
        f"/api/core/connections/{prof['id']}/credentials/read",
        json={"auth_type": "username_password", "public": {"username": "r"}, "secrets": {"password": "p"}},
    )
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    values["biostar_sources"] = [{"profile_id": prof["id"]}]
    assert (await admin.put("/api/lifecycle/settings", json=values)).status_code == 200


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_two_sources_same_group_id_keep_separate_trees(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    mock_systems(respx_mock)
    respx_mock.get(f"{BS}/api/user_groups").mock(
        return_value=_groups([{"id": "1002", "name": "FL-05", "parent_id": {"id": "1"}}])
    )
    await _add_office(admin, respx_mock, _groups([{"id": "1002", "name": "HR", "parent_id": "7"}]))
    rid = (await _sync())["run_id"]
    snaps = {s.external_id: s.data for s in await _snap(rid, "biostar_group")}
    assert set(snaps) == {"1002@BS E2E", "1002@BS Tree B"}
    assert (snaps["1002@BS E2E"]["name"], snaps["1002@BS E2E"]["parent_id"]) == ("FL-05", "1")
    assert (snaps["1002@BS Tree B"]["name"], snaps["1002@BS Tree B"]["parent_id"]) == ("HR", "7")
    assert snaps["1002@BS Tree B"]["source"] == "BS Tree B"
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]  # settings outlive the test
    values["biostar_sources"] = []
    assert (await admin.put("/api/lifecycle/settings", json=values)).status_code == 200


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_group_read_failure_keeps_biostar_users_and_source(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    mock_systems(respx_mock)
    respx_mock.get(f"{BS}/api/user_groups").mock(return_value=httpx.Response(500, json={}))
    rid = (await _sync())["run_id"]
    errors = await _run_errors(rid)
    assert any(k.startswith("groups:") and not k.startswith("biostar") for k in errors), errors
    assert not any(k.startswith("biostar") for k in errors), errors
    assert len(await _snap(rid, "biostar_user")) > 0
    assert await _snap(rid, "biostar_group") == []


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_total_mismatch_is_a_group_error(admin, configured, respx_mock) -> None:  # type: ignore[no-untyped-def]
    mock_systems(respx_mock)
    respx_mock.get(f"{BS}/api/user_groups").mock(
        return_value=_groups([{"id": "1", "name": "All Users"}], total=5)
    )
    rid = (await _sync())["run_id"]
    errors = await _run_errors(rid)
    assert "groups:biostar" in errors and "biostar" not in errors, errors
    assert await _snap(rid, "biostar_group") == []
    assert len(await _snap(rid, "biostar_user")) > 0


def test_user_carries_group_id() -> None:
    from app.modules.lifecycle.normalize import biostar_user

    assert biostar_user({"user_id": "1", "user_group_id": {"id": 1003, "name": "IT"}})["group_id"] == "1003"
    assert biostar_user({"user_id": "1", "user_group_id": {"name": "IT"}})["group_id"] is None
    assert biostar_user({"user_id": "1"})["group_id"] is None


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_rows_without_id_are_dropped_and_failed_read_saves_no_partial_tree(
    admin, configured, respx_mock
) -> None:  # type: ignore[no-untyped-def]
    mock_systems(respx_mock)
    respx_mock.get(f"{BS}/api/user_groups").mock(
        return_value=_groups([{"name": "No id"}, {"id": "1", "name": "All Users"}], total=2)
    )
    rid = (await _sync())["run_id"]
    assert [s.external_id for s in await _snap(rid, "biostar_group")] == ["1@BS E2E"]
    # a malformed row (list instead of dict) fails the whole read: nothing of that source is saved
    respx_mock.get(f"{BS}/api/user_groups").mock(
        return_value=_groups([{"id": "1", "name": "All Users"}, "garbage"], total=2)
    )
    rid = (await _sync())["run_id"]
    assert await _snap(rid, "biostar_group") == []
    assert "groups:biostar" in await _run_errors(rid)
