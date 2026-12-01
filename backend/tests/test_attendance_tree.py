"""Attendance groups over the BioStar group tree: members, overlaps, PUT checks, picker tree."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import respx
from sqlalchemy import delete

from app.core.db import get_sessionmaker
from app.modules.lifecycle.attendance_groups import TREE_WARNING
from app.modules.lifecycle.models import AttendanceDraft, Snapshot, SyncRun
from tests.test_attendance import ev
from tests.test_attendance_group_export import _mock_bs
from tests.test_lifecycle_api import configured  # noqa: F401  (fixture)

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


async def seed(
    users: list[dict],  # type: ignore[type-arg]
    groups: list[dict] | None,  # type: ignore[type-arg]
    day: int = 1,
    errors: dict | None = None,  # type: ignore[type-arg]
) -> None:
    at = datetime(2100, 1, day, tzinfo=UTC)
    async with get_sessionmaker()() as s:
        run = SyncRun(
            trigger="manual", status="success", started_at=at, finished_at=at, stats={}, errors=errors or {}
        )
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
        await s.execute(delete(AttendanceDraft))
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
    assert (
        ids(d["groups"][0]) == ["101", "102"] and d["unmatched_users"] == 0
    )  # both found by their leaf name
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


async def test_level1_selector_vs_nested_same_name(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    # K2: "/ IT" is the level-1 group IT, never FL-05 / IT; a bare name keeps matching every node
    spec = [*tree_rows(), {"ref": "20@BS1", "id": "20", "name": "IT", "parent_id": "1", "source": "BS1"}]
    await seed([user("104", "9"), user("900", "20", group="IT")], spec)
    await put(admin, [grp("A", ["/ IT"])])
    assert ids((await members(admin))["groups"][0]) == ["900"]
    await put(admin, [grp("A", ["/ FL-05 / IT"])])
    assert ids((await members(admin))["groups"][0]) == ["104"]
    await put(admin, [grp("A", ["IT"])])
    assert ids((await members(admin))["groups"][0]) == ["104", "900"]
    r = await put(
        admin, [{"id": "a" * 32, **grp("A", ["/ FL-05"])}, {"id": "b" * 32, **grp("B", ["/ FL-05 / IT"])}]
    )
    assert r.json()["error"]["details"][0]["msg"] == "“FL-05 / IT” đã nằm trong “/ FL-05” của nhóm “A”."
    await admin.put(f"{URL}/settings", json={})


async def test_duplicate_leaf_name_without_group_id_is_unassigned(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    # K3: "MAN" exists twice in BS1 and the user has no group_id: unknown, not a silent guess
    await seed([user("101", None, group="MAN"), user("102", None, group="HR")], tree_rows())
    await put(admin, [grp("A", ["FL-05 / MAN", "FL-05 / HR"])])
    d = await members(admin)
    assert ids(d["groups"][0]) == ["102"] and d["unmatched_users"] == 1
    assert d["unassigned"]["groups"] == {"MAN": 1}  # listed under the name it has, no path to show
    await admin.put(f"{URL}/settings", json={})


async def test_saved_root_selector_stays_editable_new_one_refused(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    # K4: a root saved before the tree existed does not block unrelated edits; adding a root does
    a = "a" * 32
    await put(admin, [{"id": a, **grp("A", ["All Users"])}])  # no tree yet
    await seed(USERS, tree_rows())
    r = await put(admin, [{"id": a, **grp("A renamed", ["All Users"])}])
    assert r.status_code == 200, r.text
    r = await put(admin, [{"id": a, **grp("A renamed", ["All Users", "FL-05"])}])
    assert r.status_code == 200, r.text  # FL-05 is fine, the root is not new
    r = await put(admin, [{"id": a, **grp("A", ["FL-05"])}, grp("B", ["All Users"])])
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_settings"
    await admin.put(f"{URL}/settings", json={})


async def test_run_with_failed_tree_read_is_skipped_for_members(admin, clean_runs) -> None:  # type: ignore[no-untyped-def]
    # K1: the newest run lost its tree read; the older run that has the tree is used, nobody drops out of FL-05
    await seed(USERS, tree_rows(), day=1)
    await seed(USERS, None, day=2, errors={"groups:biostar": "HTTP 500"})
    await put(admin, [grp("A", ["FL-05"])])
    d = await members(admin)
    assert d["tree_missing"] is False and d["tree_error"] is None
    assert ids(d["groups"][0]) == ["101", "102", "103", "104", "105"]
    await admin.put(f"{URL}/settings", json={})


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_only_failed_tree_runs_report_error_and_warn_in_draft(
    admin,
    configured,  # noqa: F811
    clean_runs,
    respx_mock,
) -> None:  # type: ignore[no-untyped-def]
    await seed(
        [user("1003551", "6"), user("004000", "9")], None, day=2, errors={"groups:biostar": "HTTP 500"}
    )
    await put(admin, [grp("A", ["FL-05"], to=["a@x.vn"])])
    d = await members(admin)
    assert d["tree_missing"] is True and d["tree_error"] == "biostar"
    assert ids(d["groups"][0]) == ["1003551"]  # only the people directly in FL-05
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    r = await admin.post(f"{URL}/drafts/compose", json={"period": "11/2026"})
    assert r.status_code == 200, r.text
    assert TREE_WARNING in r.json()[0]["warnings"]
    await admin.put(f"{URL}/settings", json={})
