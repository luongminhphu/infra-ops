from app.modules.lifecycle.biostar_tree import (
    assign,
    build,
    descendants,
    is_root_selector,
    new_overlaps,
    path_label,
    resolve,
)


def _rows(source="A"):
    spec = [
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
    return [{"id": i, "name": n, "parent_id": p, "source": source} for i, n, p in spec]


def test_build_depth_path_root():
    t = build(_rows())
    root = t.nodes[("A", "1")]
    assert root.is_root and root.depth == 0 and root.path == []
    n = t.nodes[("A", "10")]
    assert n.depth == 2 and path_label(n) == "FL-05 / MAN"
    assert t.nodes[("A", "11")].depth == 1 and t.nodes[("A", "11")].path == ["0.NGHIVIEC"]
    assert t.orphans == []


def test_two_sources_same_id_different_trees():
    rows = [
        *_rows("A"),
        {"id": "1", "name": "Root", "parent_id": None, "source": "B"},
        {"id": "2", "name": "Other", "parent_id": "1", "source": "B"},
    ]
    t = build(rows)
    assert t.nodes[("A", "2")].path == ["FL-02"]
    assert t.nodes[("B", "2")].path == ["Other"]
    assert resolve(t, "Other") == {("B", "2")}


def test_orphan_and_cycle():
    rows = [
        {"id": "1", "name": "Root", "parent_id": None, "source": "A"},
        {"id": "2", "name": "Lost", "parent_id": "99", "source": "A"},
        {"id": "3", "name": "Child", "parent_id": "2", "source": "A"},
        {"id": "4", "name": "X", "parent_id": "5", "source": "A"},
        {"id": "5", "name": "Y", "parent_id": "4", "source": "A"},
        {"id": "6", "name": "Self", "parent_id": "6", "source": "A"},
    ]
    t = build(rows)
    assert set(t.orphans) == {("A", "2"), ("A", "4"), ("A", "5"), ("A", "6")}
    assert t.nodes[("A", "2")].depth == 1 and not t.nodes[("A", "2")].is_root
    assert t.nodes[("A", "3")].path == ["Lost", "Child"]
    assert t.nodes[("A", "4")].path == ["X"]


def test_resolve_bare_vs_path():
    t = build(_rows())
    assert resolve(t, "MAN") == {("A", "5"), ("A", "10")}
    assert resolve(t, "fl-05 / man") == {("A", "10")}
    assert resolve(t, "FL-02 / nope") == set()
    assert resolve(t, "nope") == set()


def test_descendants_include_self():
    t = build(_rows())
    assert descendants(t, {("A", "6")}) == {("A", i) for i in ("6", "7", "8", "9", "10")}


def test_is_root_selector():
    t = build(_rows())
    assert is_root_selector(t, "All Users")
    assert not is_root_selector(t, "FL-05")


def test_assign_deepest_wins_and_parent_child_overlap():
    t = build(_rows())
    owner, overlaps, missing = assign(t, [("g1", ["FL-05"]), ("g2", ["FL-05 / IT"])])
    assert owner[("A", "6")] == "g1" and owner[("A", "7")] == "g1" and owner[("A", "10")] == "g1"
    assert owner[("A", "9")] == "g2"
    assert ("A", "3") not in owner
    assert [(o.kind, o.node, o.group_id, o.other_group_id) for o in overlaps] == [
        ("parent_child", ("A", "9"), "g2", "g1")
    ]
    assert missing == {}


def test_assign_same_node_first_group_wins_and_missing():
    t = build(_rows())
    owner, overlaps, missing = assign(t, [("g1", ["HR", "ghost"]), ("g2", ["HR"])])
    assert owner[("A", "8")] == "g1"
    assert [(o.kind, o.group_id, o.other_group_id) for o in overlaps] == [("same_node", "g1", "g2")]
    assert missing == {"g1": ["ghost"]}


def test_same_group_parent_and_child_no_overlap():
    t = build(_rows())
    owner, overlaps, _ = assign(t, [("g1", ["FL-05", "FL-05 / IT"])])
    assert overlaps == []
    assert owner[("A", "9")] == "g1" and owner[("A", "7")] == "g1"
    assert sum(1 for v in owner.values() if v == "g1") == 5  # each node once


def test_bare_name_man_hits_both_parents():
    t = build(_rows())
    owner, _, _ = assign(t, [("g1", ["MAN"])])
    assert owner[("A", "5")] == "g1" and owner[("A", "10")] == "g1"


def test_new_overlaps_only_new():
    t = build(_rows())
    old = [("g1", ["FL-05"]), ("g2", ["FL-05 / IT"])]
    assert new_overlaps(old, old, t) == []
    new = [*old, ("g3", ["FL-05 / HR"])]
    got = new_overlaps(old, new, t)
    assert [(o.kind, o.node, o.group_id) for o in got] == [("parent_child", ("A", "8"), "g3")]


def test_level1_prefix_selector_and_nested_same_name():
    rows = [*_rows(), {"id": "20", "name": "IT", "parent_id": "1", "source": "A"}]
    t = build(rows)
    assert resolve(t, "/ IT") == {("A", "20")}  # level 1 only
    assert resolve(t, "/ FL-05 / IT") == {("A", "9")}
    assert resolve(t, "IT") == {("A", "9"), ("A", "20")}  # legacy bare name: every node
    assert resolve(t, "/ it") == {("A", "20")} and resolve(t, "/ All Users") == set()
    assert resolve(t, "FL-05 / IT") == {("A", "9")}  # unprefixed path (unreleased build) = absolute


def test_new_overlaps_ignores_group_order():
    t = build(_rows())
    old = [("g1", ["HR"]), ("g2", ["HR"])]
    assert new_overlaps(old, [old[1], old[0]], t) == []
