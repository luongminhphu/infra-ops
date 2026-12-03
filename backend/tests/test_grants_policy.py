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
    p = j["policy"]
    assert [t["key"] for t in p["types"]] == [
        "a1_stock", "a2_purchase", "b1_adhoc_value", "b2_adhoc_standard",
        "c3_reuse_laptop", "c1_exception_value", "c2_exception_standard",
    ]  # fmt: skip
    assert [c["key"] for c in p["contexts"]] == ["a", "b", "c"] and len(p["questions"]) == 5
    assert p["value_devices"] == ["PC", "Laptop"]
    assert j["return_requirements"]["evidence"][0]["key"] == "return_signed"
    await _login(admin, client, "gp-viewer@test.local", "viewer")
    assert (await client.get(P)).status_code == 200


async def test_level_matrix_for_viewer_without_license_fields(admin, client) -> None:  # type: ignore[no-untyped-def]
    await _login(admin, client, "gp-lm@test.local", "viewer")
    lm = (await client.get(P)).json()["level_matrix"]
    # Other test files may have saved a matrix already: only the shape is checked here.
    assert isinstance(lm["saved"], bool) and lm["devices"] and lm["levels"]
    assert len(lm["cells"]) == len(lm["levels"]) and all(len(r) == len(lm["devices"]) for r in lm["cells"])
    assert set(lm["levels"][0]) == {"name", "group", "titles", "bands", "departments"}
    assert set(lm["cells"][0][0]) == {"on", "quantity", "tier", "reuse_only"}
    assert "license" not in str(lm) and "software" not in str(lm)


async def test_no_permission_is_403(admin, client) -> None:  # type: ignore[no-untyped-def]
    await _login(admin, client, "gp-none@test.local", None)
    assert (await client.get(P)).status_code == 403


async def test_put_roundtrip_and_audit(admin) -> None:  # type: ignore[no-untyped-def]
    pol = (await admin.get(P)).json()["policy"]
    pol["types"][0]["name"] = "Onboarding mới"
    pol["types"].append({**pol["types"][0], "key": "z9_custom", "code": "Z9", "name": "Tự tạo"})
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
    t0 = lambda p: p["types"][0]  # noqa: E731
    bad = [
        _mut(pol, lambda p: p["types"].clear()),  # at least one situation
        _mut(pol, lambda p: p["types"].append(p["types"][0])),  # duplicate key
        _mut(pol, lambda p: t0(p).update(context="zz")),  # unknown context
        _mut(pol, lambda p: t0(p)["when"].append({"question": "zz", "answer": True})),  # unknown question
        _mut(pol, lambda p: t0(p)["when"].append(t0(p)["when"][0])),  # question twice in one type
        _mut(pol, lambda p: p["contexts"].append(p["contexts"][0])),  # dup context
        _mut(pol, lambda p: p["questions"].append(p["questions"][0])),  # dup question
        _mut(pol, lambda p: p["contexts"].extend({"key": f"x{i}", "name": "x"} for i in range(4))),  # > 6
        _mut(pol, lambda p: p["types"].extend({**t0(p), "key": f"x{i}"} for i in range(30))),  # > 30
        _mut(pol, lambda p: t0(p).update(code="123456789")),  # code > 8
        _mut(pol, lambda p: t0(p).update(steps=["x"] * 16)),  # > 15 steps
        _mut(pol, lambda p: p.update(value_devices=["x" * 101])),
        _mut(pol, lambda p: t0(p)["evidence"].append(t0(p)["evidence"][0])),  # dup evidence key
        _mut(pol, lambda p: t0(p)["approvals"].extend({"key": "k", "label": "k"} for _ in range(2))),  # dup
        _mut(pol, lambda p: t0(p)["evidence"][0].update(key="Bad Key")),  # slug
        _mut(pol, lambda p: t0(p)["evidence"][0].update(auto="magic")),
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


async def test_old_shape_payload_falls_back_to_default(admin) -> None:  # type: ignore[no-untyped-def]
    old = {"types": [{"key": "onboarding", "name": "Onboarding", "summary": "", "recipients": "",
                      "requester": "", "scope": "", "basis": "", "approvals": [], "escalation": "",
                      "source": "", "fa_impact": "", "evidence": []}]}  # fmt: skip
    async with get_sessionmaker()() as s:
        s.add(ModuleSetting(module_id="lifecycle", key=grants.SETTINGS_KEY, value=old))
        await s.commit()
    r = await admin.get(P)
    assert r.status_code == 200
    assert r.json()["is_default"] is True and r.json()["policy"]["types"][0]["key"] == "a1_stock"


async def test_is_default_follows_content(admin) -> None:  # type: ignore[no-untyped-def]
    pol = (await admin.get(P)).json()["policy"]
    assert (await admin.put(P, json=pol)).json()["is_default"] is True  # saved but identical
    pol["questions"][0]["text"] = "Khác"
    assert (await admin.put(P, json=pol)).json()["is_default"] is False


async def test_default_has_no_updated_stamp_and_unknown_value_devices(admin) -> None:  # type: ignore[no-untyped-def]
    pol = (await admin.get(P)).json()["policy"]
    assert (await admin.put(P, json=pol)).json()["updated_by"] is None  # saved but identical = default
    j = (await admin.get(P)).json()
    assert j["updated_at"] is None and j["updated_by"] is None
    pol["value_devices"] = ["Laptop", "Hologram"]
    j = (await admin.put(P, json=pol)).json()
    assert "Hologram" in j["unknown_value_devices"] and j["updated_by"] == "admin" and j["updated_at"]


async def test_put_rejects_bad_key_code_and_labels(admin) -> None:  # type: ignore[no-untyped-def]
    pol = (await admin.get(P)).json()["policy"]
    for mut in (
        lambda p: p["types"][0].update(key="k" * 33),
        lambda p: p["types"][0].update(code=p["types"][1]["code"]),
        lambda p: p["types"][0].update(name="   "),
        lambda p: p.update(value_devices=["PC", "pc"]),
        lambda p: p.update(value_devices=["x" * 101]),
    ):
        assert (await admin.put(P, json=_mut(pol, mut))).status_code in (400, 422)


async def test_summary_default_put_and_missing_field(admin) -> None:  # type: ignore[no-untyped-def]
    pol = (await admin.get(P)).json()["policy"]
    assert all(t["summary"] for t in pol["types"])
    pol["types"][0]["summary"] = "  Tự mô tả  "
    assert (await admin.put(P, json=pol)).status_code == 200
    assert (await admin.get(P)).json()["policy"]["types"][0]["summary"] == "Tự mô tả"
    pol["types"][0]["summary"] = "x" * 201
    assert (await admin.put(P, json=pol)).status_code == 400
    # A saved policy without the field stays valid.
    t = grants.default_types()[0]
    del t["summary"]
    assert grants.GrantType(**t).summary == ""
