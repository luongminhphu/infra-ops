"""Grant situations (Phase 86): classify, device group, migration 0014 SQL."""

from __future__ import annotations

import importlib.util
import pathlib

import pytest
from sqlalchemy import delete, text

from app.core.db import get_sessionmaker
from app.core.workflow import models as _workflow_models  # noqa: F401  (core_job for the movement FK)
from app.modules.lifecycle import grants
from app.modules.lifecycle.models import AssetMovement
from app.modules.lifecycle.settings import MatrixDevice

P = grants.default_policy()


@pytest.mark.parametrize(
    ("answers", "key"),
    [
        ({"new_hire": True, "in_stock": True}, "a1_stock"),
        ({"new_hire": True, "in_stock": False}, "a2_purchase"),
        ({"new_hire": False, "within_standard": True, "valuable": True}, "b1_adhoc_value"),
        ({"new_hire": False, "within_standard": True, "valuable": False}, "b2_adhoc_standard"),
        ({"new_hire": False, "within_standard": False, "laptop_unqualified": True}, "c3_reuse_laptop"),
        (
            {"new_hire": False, "within_standard": False, "laptop_unqualified": False, "valuable": True},
            "c1_exception_value",
        ),
        (
            {"new_hire": False, "within_standard": False, "laptop_unqualified": False, "valuable": False},
            "c2_exception_standard",
        ),
        ({"new_hire": False, "within_standard": True}, None),  # valuable unanswered
        ({}, None),
    ],
)
def test_classify_default_branches(answers: dict[str, bool], key: str | None) -> None:
    assert grants.classify(P, answers) == key


def test_classify_first_match_wins_and_empty_when_never_matches() -> None:
    pol = grants.GrantPolicy.model_validate(
        {
            **P.model_dump(),
            "types": [
                {**P.types[0].model_dump(), "key": "manual", "code": "M", "when": []},
                {
                    **P.types[0].model_dump(),
                    "key": "first",
                    "code": "F",
                    "when": [{"question": "new_hire", "answer": True}],
                },
                P.types[0].model_dump(),
            ],
        }
    )
    assert grants.classify(pol, {"new_hire": True, "in_stock": True}) == "first"


PC = MatrixDevice(label="PC", product_types=["Desktop", "Workstation"])
LAPTOP = MatrixDevice(label="Laptop", product_types=["Laptop"])
MOUSE = MatrixDevice(label="Chuột", product_types=["Mouse"])


def test_device_for() -> None:
    d = [PC, LAPTOP, MOUSE]
    assert grants.device_for("workstation", None, d, ["PC", "Laptop"]) == {
        "key": "PC",
        "name": "PC",
        "valuable": True,
    }
    assert grants.device_for(" Mouse".strip(), None, d, ["PC", "Laptop"])["valuable"] is False  # type: ignore[index]
    assert grants.device_for("Printer", None, d, ["PC"]) is None
    assert grants.device_for(None, None, d, ["PC"]) is None


def test_device_for_product_contains_tells_columns_apart() -> None:
    wired = MatrixDevice(label="Chuột có dây", product_types=["Mouse"], product_contains="Wired")
    wireless = MatrixDevice(label="Chuột không dây", product_types=["Mouse"], product_contains="Wireless")
    d = [wired, wireless]
    assert grants.device_for("Mouse", "Logitech WIRELESS M185", d, [])["name"] == "Chuột không dây"  # type: ignore[index]
    assert grants.device_for("Mouse", "Dell wired", d, [])["name"] == "Chuột có dây"  # type: ignore[index]
    assert grants.device_for("Mouse", "Generic", d, []) is None
    assert grants.device_for("Mouse", None, d, []) is None


def test_policy_text_rules() -> None:
    base = grants.default_policy().model_dump(mode="json")
    p = grants.GrantPolicy(**{**base, "value_devices": ["  PC  "]})
    assert p.value_devices == ["PC"]
    with pytest.raises(ValueError):
        grants.GrantPolicy(**{**base, "value_devices": ["PC", " pc"]})
    t = base["types"]
    for patch in ({"name": "   "}, {"code": "A1"}, {"key": "k" * 33}):
        with pytest.raises(ValueError):
            grants.GrantPolicy(**{**base, "types": [t[0], {**t[1], **patch}]})
    ok = grants.GrantPolicy(**{**base, "types": [{**t[0], "key": "k" * 32, "name": " x "}]})
    assert ok.types[0].name == "x"


def test_device_mismatch() -> None:
    laptop = {"key": "Laptop", "name": "Laptop", "valuable": True}
    mouse = {"key": "Chuột", "name": "Chuột", "valuable": False}
    assert grants.device_mismatch(P, "b2_adhoc_standard", laptop) is True
    assert grants.device_mismatch(P, "b1_adhoc_value", laptop) is False
    assert grants.device_mismatch(P, "c1_exception_value", mouse) is True
    assert grants.device_mismatch(P, "a1_stock", mouse) is False  # no valuable condition
    assert grants.device_mismatch(P, "b2_adhoc_standard", None) is False  # unknown device
    assert grants.device_mismatch(P, "gone", laptop) is False


def test_is_classified() -> None:
    assert grants.is_classified(P, "a1_stock")
    assert not grants.is_classified(P, "onboarding") and not grants.is_classified(P, None)


def _migration():  # type: ignore[no-untyped-def]
    path = (
        pathlib.Path(__file__).parent.parent
        / "migrations/lifecycle/versions/0014_lifecycle_grant_situations.py"
    )
    spec = importlib.util.spec_from_file_location("m0014", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_migration_0014_sql() -> None:
    from datetime import UTC, datetime

    mig = _migration()
    now = datetime(2032, 1, 1, tzinfo=UTC)
    rows = {  # asset -> (type_key, reconciled)
        "mgx_on": ("onboarding", False), "mgx_on_rec": ("onboarding", True), "mgx_ad": ("adhoc", False),
        "mgx_tr": ("transfer", False), "mgx_ut": ("utilization", False), "mgx_none": (None, False),
        "mgx_ex_rec": ("exception", True),
    }  # fmt: skip
    chk = {"approval:x": {"by": "a"}}
    async with get_sessionmaker()() as s:
        await s.execute(delete(AssetMovement).where(AssetMovement.asset_id.like("mgx%")))
        for asset, (key, rec) in rows.items():
            s.add(AssetMovement(
                at=now, at_source="detected", direction="handover", asset_id=asset, source="sync",
                type_key=key, type_auto=key is not None, checks=chk,
                reconciled_at=now if rec else None, reconciled_by="x" if rec else None,
            ))  # fmt: skip
        await s.commit()

        async def state() -> dict[str, tuple]:  # type: ignore[type-arg]
            got = await s.execute(
                text(
                    "select asset_id, type_key, type_auto, checks from lifecycle_asset_movement where asset_id like 'mgx%'"
                )
            )
            return {a: (k, auto, c) for a, k, auto, c in got}

        for sql in mig.UPGRADE_SQL:
            await s.execute(text(sql))
        up = await state()
        assert up["mgx_on"] == ("a1_stock", True, chk)  # kept checks + auto flag
        assert up["mgx_on_rec"] == ("onboarding", True, chk) and up["mgx_ex_rec"][0] == "exception"
        for a in ("mgx_ad", "mgx_tr", "mgx_ut"):
            assert up[a] == (None, False, {})
        assert up["mgx_none"][0] is None
        # downgrade: every a1..c3 key maps back; a user-made key becomes unclassified
        s.add(AssetMovement(at=now, at_source="detected", direction="handover", asset_id="mgx_c3", source="sync",
                            type_key="c3_reuse_laptop", checks=chk))  # fmt: skip
        s.add(AssetMovement(at=now, at_source="detected", direction="handover", asset_id="mgx_cu", source="sync",
                            type_key="z9_custom", checks=chk))  # fmt: skip
        await s.flush()
        for sql in mig.DOWNGRADE_SQL:
            await s.execute(text(sql))
        down = await state()
        assert down["mgx_on"][0] == "onboarding" and down["mgx_c3"][0] == "utilization"
        assert down["mgx_cu"] == (None, False, {})
        await s.rollback()
