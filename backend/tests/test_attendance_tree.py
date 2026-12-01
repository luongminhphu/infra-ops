"""Attendance groups over the BioStar group tree: members, overlaps, PUT checks, picker tree."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete

from app.core.db import get_sessionmaker
from app.modules.lifecycle.models import Snapshot, SyncRun

URL = "/api/lifecycle/attendance"
SPEC = [
    ("1", "All Users", None),
    ("2", "FL-02", "1"),
    ("3", "AE-BROKER", "2"),
    ("4", "CS", "2"),
    ("5", "MAN", "2"),
    ("6", "FL-05", "1"),
    ("7", "ACCOUNTING", "6"),
    ("8", "HR", "6"),
    ("9", "IT", "6"),
    ("10", "MAN", "6"),
    ("11", "0.NGHIVIEC", "1"),
]
NAME = {i: n for i, n, _ in SPEC}


def tree_rows(source: str = "BS1") -> list[dict]:  # type: ignore[type-arg]
    return [
        {"ref": f"{i}@{source}", "id": i, "name": n, "parent_id": p, "source": source} for i, n, p in SPEC
    ]


def user(uid: str, gid: str | None, source: str = "BS1", group: str | None = None) -> dict:  # type: ignore[type-arg]
    return {"user_id": uid, "employee_id": uid, "name": f"U{uid}", "active": True, "source": source,
            "group_id": gid, "group": group if group is not None else (NAME[gid] if gid else "")}  # fmt: skip


async def seed(users: list[dict], groups: list[dict] | None) -> None:  # type: ignore[type-arg]
    at = datetime(2100, 1, 1, tzinfo=UTC)
    async with get_sessionmaker()() as s:
        run = SyncRun(trigger="manual", status="success", started_at=at, finished_at=at, stats={}, errors={})
        s.add(run)
        await s.flush()
        for i, u in enumerate(users):
            s.add(Snapshot(run_id=run.id, system="biostar_user", external_id=f"u{i}", data=u))
        for i, g in enumerate(groups or []):
            s.add(Snapshot(run_id=run.id, system="biostar_group", external_id=f"g{i}", data=g))
        await s.commit()


@pytest.fixture
async def clean_runs():  # type: ignore[no-untyped-def]
    yield
    async with get_sessionmaker()() as s:
        await s.execute(delete(SyncRun).where(SyncRun.started_at >= datetime(2100, 1, 1, tzinfo=UTC)))
        await s.commit()


def grp(name: str, bs: list[str], **kw) -> dict:  # type: ignore[no-untyped-def,type-arg]
    return {"name": name, "biostar_groups": bs, **kw}


async def put(admin, groups: list[dict], **kw):  # type: ignore[no-untyped-def,type-arg]
    return await admin.put(f"{URL}/settings", json={"groups": groups, **kw})


async def members(admin) -> dict:  # type: ignore[no-untyped-def,type-arg]
    r = await admin.get(f"{URL}/groups")
    assert r.status_code == 200, r.text
    return r.json()


def ids(g: dict) -> list[str]:  # type: ignore[type-arg]
    return [m["employee_id"] for m in g["members"]]


USERS = [
    user("101", "6"), user("102", "7"), user("103", "8"), user("104", "9"), user("105", "10"),
    user("201", "5"),  # MAN under FL-02
    user("202", "3"), user("301", "11"),
]  # fmt: skip


async def test_parent_selection_includes_subtree_not_same_name_elsewhere(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await seed(USERS, tree_rows())
    await put(admin, [grp("A", ["FL-05"])])
    d = await members(admin)
    assert ids(d["groups"][0]) == ["101", "102", "103", "104", "105"]  # not 201 (MAN under FL-02)
    assert d["tree_missing"] is False and d["overlaps"] == [] and d["groups"][0]["missing"] == []
    assert d["unassigned"]["groups"] == {"FL-02 / MAN": 1, "FL-02 / AE-BROKER": 1, "0.NGHIVIEC": 1}
    assert d["unassigned"]["count"] == 3
    await admin.put(f"{URL}/settings", json={})


async def test_disjoint_subtrees_split_members(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await seed(USERS, tree_rows())
    assert (await put(admin, [grp("A", ["FL-05"]), grp("B", ["FL-02"])])).status_code == 200
    d = await members(admin)
    assert ids({"members": d["groups"][1]["members"]}) == ["201", "202"]
    await admin.put(f"{URL}/settings", json={})


async def test_put_overlap_rules(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await seed(USERS, tree_rows())
    a = "a" * 32
    b = "b" * 32
    r = await put(admin, [{"id": a, **grp("Khối CNTT", ["FL-05"])}, {"id": b, **grp("B", ["FL-02 / MAN"])}])
    assert r.status_code == 200, r.text
    # new parent-child overlap -> 400 pointing at the offending group
    r = await put(admin, [{"id": a, **grp("Khối CNTT", ["FL-05"])}, {"id": b, **grp("B", ["FL-05 / IT"])}])
    e = r.json()["error"]
    assert r.status_code == 400 and e["code"] == "group_overlap"
    assert e["details"] == [{"loc": ["groups", "1", "biostar_groups"],
                             "msg": "“FL-05 / IT” đã nằm trong “FL-05” của nhóm “Khối CNTT”."}]  # fmt: skip
    # same node twice
    r = await put(admin, [{"id": a, **grp("Khối CNTT", ["IT"])}, {"id": b, **grp("B", ["FL-05 / IT"])}])
    assert r.json()["error"]["code"] == "group_overlap"
    # root group
    r = await put(admin, [grp("R", ["All Users"])])
    e = r.json()["error"]
    assert r.status_code == 400 and e["code"] == "invalid_settings"
    assert e["details"] == [
        {"loc": ["groups", "0", "biostar_groups"], "msg": "Không chọn nhóm gốc (gồm mọi người)."}
    ]
    await admin.put(f"{URL}/settings", json={})


async def test_existing_overlap_does_not_block_other_edits(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    # an overlap saved before the tree existed stays editable; only a NEW one is refused
    await put(
        admin, [{"id": "a" * 32, **grp("A", ["FL-05"])}, {"id": "b" * 32, **grp("B", ["IT"])}]
    )  # no tree yet
    await seed(USERS, tree_rows())
    groups = [{"id": "a" * 32, **grp("A", ["FL-05"])}, {"id": "b" * 32, **grp("B", ["IT"])}]
    r = await put(admin, groups, mail_subject="[Chấm công] {{ nhom }}")
    assert r.status_code == 200, r.text
    d = await members(admin)
    assert d["overlaps"][0]["kind"] == "parent_child" and d["overlaps"][0]["node_path"] == "FL-05 / IT"
    assert d["overlaps"][0]["group"] == "B" and d["overlaps"][0]["other_group"] == "A"
    by = {g["name"]: ids(g) for g in d["groups"]}
    assert by["B"] == ["104"] and by["A"] == ["101", "102", "103", "105"]
    await admin.put(f"{URL}/settings", json={})


async def test_parent_and_child_same_group_not_doubled(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await seed(USERS, tree_rows())
    assert (await put(admin, [grp("A", ["FL-05", "FL-05 / IT"])])).status_code == 200
    g = (await members(admin))["groups"][0]
    assert ids(g) == ["101", "102", "103", "104", "105"]
    await admin.put(f"{URL}/settings", json={})


async def test_no_tree_run_falls_back_to_leaf_name(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await seed([user("101", "6"), user("104", "9")], None)
    await put(admin, [grp("A", ["IT"])])
    d = await members(admin)
    assert d["tree_missing"] is True and ids(d["groups"][0]) == ["104"]
    assert d["unassigned"]["groups"] == {"FL-05": 1}
    await admin.put(f"{URL}/settings", json={})


async def test_user_without_group_id_matches_leaf_name(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await seed([user("101", None, group="it"), user("102", "99", group="HR")], tree_rows())
    await put(admin, [grp("A", ["FL-05 / IT", "FL-05 / HR"])])
    d = await members(admin)
    assert ids(d["groups"][0]) == ["101", "102"] and d["unmatched_users"] == 2
    await admin.put(f"{URL}/settings", json={})


async def test_missing_selector_and_excluded(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await seed(USERS, tree_rows())
    r = await admin.get("/api/lifecycle/settings")
    values = r.json()["values"]
    await admin.put("/api/lifecycle/settings", json={**values, "biostar_excluded_groups": ["0.nghiviec"]})
    await put(admin, [grp("A", ["FL-05", "FL-09"])])
    d = await members(admin)
    assert d["groups"][0]["missing"] == ["FL-09"]
    assert d["unassigned"]["excluded"] == 1 and d["unassigned"]["groups"]["0.NGHIVIEC"] == 1
    await admin.put(f"{URL}/settings", json={})
    await admin.put("/api/lifecycle/settings", json=values)


async def test_user_groups_tree_totals(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    await seed(USERS, tree_rows())
    r = await admin.get("/api/lifecycle/biostar/user-groups")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["tree_missing"] is False
    t = {n["key"]: n for n in d["tree"]}
    fl5 = t["BS1|6"]
    assert (fl5["users_direct"], fl5["users_total"], fl5["depth"], fl5["path_label"]) == (1, 5, 1, "FL-05")
    assert fl5["parent_key"] == "BS1|1" and fl5["path"] == ["FL-05"] and fl5["is_root"] is False
    assert t["BS1|1"]["users_total"] == 8 and t["BS1|1"]["is_root"] is True
    assert t["BS1|10"]["path_label"] == "FL-05 / MAN" and t["BS1|5"]["users_total"] == 1
    assert "items" in d and "errors" in d
