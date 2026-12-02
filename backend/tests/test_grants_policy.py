"""Grant policy (Phase 85): defaults, validation, permissions, audit."""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import delete

from app.core.db import get_sessionmaker
from app.core.settings.models import ModuleSetting
from app.modules.lifecycle import grants

P = "/api/lifecycle/grants/policy"


@pytest.fixture(autouse=True)
async def _clean():  # type: ignore[no-untyped-def]
    async def wipe() -> None:
        async with get_sessionmaker()() as s:
            await s.execute(delete(ModuleSetting).where(ModuleSetting.key == grants.SETTINGS_KEY))
            await s.commit()

    await wipe()
    yield
    await wipe()


async def _login(admin, client, upn: str, role: str | None):  # type: ignore[no-untyped-def]
    roles = {x["code"]: x["id"] for x in (await admin.get("/api/core/roles")).json()}
    if upn not in {u["upn"] for u in (await admin.get("/api/core/users")).json()}:
        r = await admin.post(
            "/api/core/users",
            json={"upn": upn, "display_name": upn, "role_ids": [roles[role]] if role else []},
        )
        assert r.status_code == 201, r.text
    await client.login(upn)
    return client


async def test_default_get_and_view_permission(admin, client) -> None:  # type: ignore[no-untyped-def]
    j = (await admin.get(P)).json()
    assert j["is_default"] is True
    assert [t["key"] for t in j["policy"]["types"]] == list(grants.TYPE_KEYS)
    assert j["return_requirements"]["evidence"][0]["key"] == "return_signed"
    await _login(admin, client, "gp-viewer@test.local", "viewer")
    assert (await client.get(P)).status_code == 200


async def test_no_permission_is_403(admin, client) -> None:  # type: ignore[no-untyped-def]
    await _login(admin, client, "gp-none@test.local", None)
    assert (await client.get(P)).status_code == 403


async def test_put_roundtrip_and_audit(admin) -> None:  # type: ignore[no-untyped-def]
    pol = (await admin.get(P)).json()["policy"]
    pol["types"][0]["name"] = "Onboarding mới"
    pol["types"][0]["approvals"].append({"key": "ceo", "label": "Giám đốc"})
    r = await admin.put(P, json=pol)
    assert r.status_code == 200, r.text
    j = (await admin.get(P)).json()
    assert j["is_default"] is False
    assert j["policy"]["types"][0]["name"] == "Onboarding mới"
    assert j["updated_by"] == "admin"  # a name, never the user UUID
    assert j["policy"]["types"][0]["approvals"][-1]["key"] == "ceo"
    audit = (await admin.get("/api/core/audit", params={"action": "settings.updated"})).json()
    assert any(i["target_id"] == f"lifecycle.{grants.SETTINGS_KEY}" for i in audit["items"])


def _mut(pol: dict, fn) -> dict:  # type: ignore[no-untyped-def,type-arg]
    pol = copy.deepcopy(pol)
    fn(pol)
    return pol


async def test_put_invalid(admin) -> None:  # type: ignore[no-untyped-def]
    pol = (await admin.get(P)).json()["policy"]
    bad = [
        _mut(pol, lambda p: p["types"].pop()),  # missing type
        _mut(pol, lambda p: p["types"].reverse()),  # wrong order
        _mut(pol, lambda p: p["types"].append(p["types"][0])),  # duplicate
        _mut(pol, lambda p: p["types"][0]["approvals"].append(p["types"][0]["approvals"][0])),  # dup key
        _mut(pol, lambda p: p["types"][0]["evidence"][0].update(key="Bad Key")),  # slug
        _mut(pol, lambda p: p["types"][0]["evidence"][0].update(auto="magic")),
    ]
    for body in bad:
        r = await admin.put(P, json=body)
        assert r.status_code in (400, 422), r.text
    assert (await admin.get(P)).json()["is_default"] is True


@pytest.mark.parametrize("role", ["operator", "viewer", "supervisor"])
async def test_put_forbidden(admin, client, role) -> None:  # type: ignore[no-untyped-def]
    await _login(admin, client, f"gp-{role}@test.local", role)
    pol = grants.default_policy().model_dump(mode="json")
    assert (await client.put(P, json=pol)).status_code == 403
