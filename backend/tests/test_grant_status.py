"""Grant ledger status: pure rules."""

from __future__ import annotations

import pytest

from app.modules.lifecycle.grant_status import evaluate, requirements
from app.modules.lifecycle.grants import GrantPolicy

P = GrantPolicy()
FACTS = {"request": False, "handover_signed": None, "return_signed": None}


def _by_key(ev):  # type: ignore[no-untyped-def]
    return {i["key"]: i for i in ev["items"]}


def test_unclassified_handover_has_no_requirements_and_is_incomplete() -> None:
    reqs = requirements(P, {"direction": "handover", "type_key": None})
    assert reqs == []
    ev = evaluate(reqs, {}, FACTS, classified=False)
    assert (ev["complete"], ev["missing"]) == (False, 1)


def test_auto_via_fact_and_manual_tick() -> None:
    reqs = requirements(P, {"direction": "handover", "type_key": "a2_purchase"})
    assert [r["key"] for r in reqs][:2] == [
        "approval:head_of_it",
        "evidence:rtr",
    ]  # FAD is a step, not an approval
    ev = evaluate(reqs, {}, {**FACTS, "request": True, "handover_signed": "BB-1"})
    items = _by_key(ev)
    assert items["evidence:rtr"]["via"] == "auto" and items["evidence:handover_signed"]["via"] == "auto"
    assert items["approval:head_of_it"]["via"] == "none" and ev["missing"] == 2  # head_of_it, stock_in
    ticks = {k: {"by": "a@x", "at": "t", "note": "n", "manual": True} for k in items}
    ev = evaluate(reqs, ticks, FACTS)  # no facts: everything done by hand
    assert ev["complete"] and _by_key(ev)["evidence:rtr"]["via"] == "manual"
    assert _by_key(ev)["evidence:rtr"]["by"] == "a@x"


def test_orphan_check_is_ignored() -> None:
    reqs = requirements(P, {"direction": "handover", "type_key": "b1_adhoc_value"})
    ev = evaluate(reqs, {"evidence:gone": {"by": "x"}}, FACTS)
    assert "evidence:gone" not in _by_key(ev) and ev["missing"] == len(reqs)


def test_return_requires_signed_return() -> None:
    reqs = requirements(P, {"direction": "return", "type_key": None})
    assert [(r["key"], r["auto"]) for r in reqs] == [("evidence:return_signed", "return_signed")]
    assert evaluate(reqs, {}, {**FACTS, "return_signed": "TH-1"})["complete"]
    assert not evaluate(reqs, {}, FACTS)["complete"]


def test_type_removed_from_the_matrix_has_no_requirements() -> None:
    assert requirements(P, {"direction": "handover", "type_key": "onboarding"}) == []


def test_at_most_two_approval_levels() -> None:
    from app.modules.lifecycle.grants import GrantPolicy, default_policy

    assert all(len(t.approvals) <= 2 for t in default_policy().types)
    assert all("fad" not in {a.key for a in t.approvals} for t in default_policy().types)
    data = default_policy().model_dump()
    data["types"][0]["approvals"] = [{"key": f"a{i}", "label": f"Cấp {i}"} for i in range(3)]
    with pytest.raises(ValueError):
        GrantPolicy.model_validate(data)


def test_c3_reuse_laptop_needs_function_head_then_head_of_it() -> None:
    from app.modules.lifecycle.grants import default_policy

    c3 = next(t for t in default_policy().types if t.key == "c3_reuse_laptop")
    assert [a.key for a in c3.approvals] == ["function_head", "head_of_it"]
