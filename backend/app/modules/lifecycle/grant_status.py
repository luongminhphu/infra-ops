"""Grant ledger status (Phase 85, pure): what a movement row still needs and whether the app already knows it."""

from __future__ import annotations

from typing import Any

from app.modules.lifecycle.grants import RETURN_REQUIREMENTS, GrantPolicy

# evidence `auto` value (policy) -> fact name; the fixed return evidence maps by its key.
_AUTO_FACT = {"request": "request", "handover_signed": "handover_signed"}


def requirements(policy: GrantPolicy, row: dict[str, Any]) -> list[dict[str, Any]]:
    """Items a row needs: approvals + evidence of its type (handover), or the fixed return evidence.
    `auto` is the fact that satisfies it by itself (None = IT must tick it)."""
    if row["direction"] == "return":
        return [
            {"key": f"evidence:{e['key']}", "label": e["label"], "auto": "return_signed"}
            for e in RETURN_REQUIREMENTS["evidence"]
        ]
    t = next((t for t in policy.types if t.key == row.get("type_key")), None)
    if t is None:
        return []
    out: list[dict[str, Any]] = [
        {"key": f"approval:{a.key}", "label": a.label, "auto": None} for a in t.approvals
    ]
    out += [
        {"key": f"evidence:{e.key}", "label": e.label, "auto": _AUTO_FACT.get(e.auto)} for e in t.evidence
    ]
    return out


def evaluate(
    reqs: list[dict[str, Any]],
    checks: dict[str, Any],
    facts: dict[str, Any],
    *,
    classified: bool = True,
) -> dict[str, Any]:
    """Per-item state. An auto item is done when its fact holds OR IT ticked it by hand; checks whose key is no
    longer required (orphans, e.g. the policy changed) are ignored. An unclassified handover is never complete."""
    items = []
    for r in reqs:
        c = checks.get(r["key"]) or {}
        auto = bool(r["auto"] and facts.get(r["auto"]))
        via = "auto" if auto else "manual" if c else "none"
        items.append(
            {
                "key": r["key"],
                "label": r["label"],
                "auto": r["auto"],
                "done": via != "none",
                "via": via,
                "by": c.get("by") if via == "manual" else None,
                "at": c.get("at") if via == "manual" else None,
                "note": c.get("note", "") if via == "manual" else "",
            }
        )
    missing = sum(not i["done"] for i in items) + (0 if classified else 1)
    return {"items": items, "complete": missing == 0, "missing": missing}
