"""BioStar user-group tree: pure functions (no I/O) used to resolve attendance groups to BioStar subtrees.

A node is identified by ``(source, id)``. Selectors are either a bare group name (legacy: every node with that
name) or the path below the root with a ``/ `` prefix, joined by `` / `` (``/ FL-05 / MAN``, ``/ IT`` = the level-1
group IT only). Matching is accent/case-insensitive.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.text import fold

NodeKey = tuple[str, str]
SEP = " / "
PREFIX = "/ "


@dataclass
class Node:
    key: NodeKey
    name: str
    parent: NodeKey | None = None
    depth: int = 0
    path: list[str] = field(default_factory=list)  # names from below the root down to this node
    is_root: bool = False
    children: list[NodeKey] = field(default_factory=list)


@dataclass
class Tree:
    nodes: dict[NodeKey, Node] = field(default_factory=dict)
    orphans: list[NodeKey] = field(
        default_factory=list
    )  # missing parent or part of a cycle (hung at depth 1)


@dataclass(frozen=True)
class Overlap:
    kind: str  # "same_node" | "parent_child"
    node: NodeKey  # the (deeper) node selected twice / the child
    group_id: str  # group that owns the node
    other_group_id: (
        str  # the other group (same_node: the later one; parent_child: the group holding the ancestor)
    )
    selector: str = ""  # selector (as written in ``group_id``) that picked ``node``


def path_label(node: Node) -> str:
    return SEP.join(node.path)


def build(rows: list[dict[str, Any]]) -> Tree:
    raw: dict[NodeKey, tuple[str, NodeKey | None]] = {}
    for r in rows:
        if r.get("id") in (None, ""):
            continue
        source = str(r.get("source") or "")
        pid = r.get("parent_id")
        raw[(source, str(r["id"]))] = (
            str(r.get("name") or ""),
            (source, str(pid)) if pid not in (None, "") else None,
        )

    # Effective parent: a missing parent or any member of a cycle makes the node an orphan.
    in_cycle: set[NodeKey] = set()
    for start in raw:
        walk: list[NodeKey] = []
        cur: NodeKey | None = start
        while cur is not None and cur in raw and cur not in walk and cur not in in_cycle:
            walk.append(cur)
            cur = raw[cur][1]
        if cur is not None and cur in walk:
            in_cycle.update(walk[walk.index(cur) :])

    tree = Tree()
    for key, (name, pid) in raw.items():
        orphan = (pid is not None and pid not in raw) or key in in_cycle
        tree.nodes[key] = Node(key, name, None if orphan else pid)
        if orphan:
            tree.orphans.append(key)
    for node in tree.nodes.values():
        if node.parent is not None:
            tree.nodes[node.parent].children.append(node.key)

    for key, node in tree.nodes.items():
        if node.parent is None:
            node.is_root = key not in tree.orphans
            node.depth = 0 if node.is_root else 1
            node.path = [] if node.is_root else [node.name]
    pending = [n for n in tree.nodes.values() if n.parent is None]
    while pending:  # top-down so each parent is finished before its children
        nxt: list[Node] = []
        for p in pending:
            for ck in p.children:
                c = tree.nodes[ck]
                c.depth = p.depth + 1
                c.path = [*p.path, c.name]
                nxt.append(c)
        pending = nxt
    return tree


def resolve(tree: Tree, selector: str) -> set[NodeKey]:
    absolute = selector.startswith(PREFIX)  # "/ FL-05 / MAN": the path from level 1, never a bare name
    if absolute or SEP in selector:  # a path without prefix: written by an unreleased build, same meaning
        want = [fold(s) for s in (selector[len(PREFIX) :] if absolute else selector).split(SEP)]
        return {k for k, n in tree.nodes.items() if [fold(s) for s in n.path] == want}
    want_name = fold(selector)
    return {k for k, n in tree.nodes.items() if fold(n.name) == want_name}


def is_root_selector(tree: Tree, selector: str) -> bool:
    return any(tree.nodes[k].is_root for k in resolve(tree, selector))


def descendants(tree: Tree, keys: set[NodeKey]) -> set[NodeKey]:
    out: set[NodeKey] = set()
    stack = [k for k in keys if k in tree.nodes]
    while stack:
        k = stack.pop()
        if k not in out:
            out.add(k)
            stack.extend(tree.nodes[k].children)
    return out


def _ancestors(tree: Tree, key: NodeKey) -> list[NodeKey]:
    """Strict ancestors, nearest first."""
    out: list[NodeKey] = []
    p = tree.nodes[key].parent
    while p is not None:
        out.append(p)
        p = tree.nodes[p].parent
    return out


ancestors = _ancestors  # public alias for callers outside this module


def assign(
    tree: Tree, groups: list[tuple[str, list[str]]]
) -> tuple[dict[NodeKey, str], list[Overlap], dict[str, list[str]]]:
    """Give every tree node to the group whose selected node is its deepest ancestor-or-self.

    Returns (owner by node, overlaps, missing selectors by group). Two groups selecting the same node: the earlier
    group wins. A group holding a child of a node another group selected: the child's group wins (deepest).
    """
    selected: dict[NodeKey, tuple[str, str]] = {}  # node -> (first group, selector)
    overlaps: list[Overlap] = []
    missing: dict[str, list[str]] = {}
    for gid, selectors in groups:
        for sel in selectors:
            keys = resolve(tree, sel)
            if not keys:
                missing.setdefault(gid, []).append(sel)
            for k in sorted(keys):
                first = selected.setdefault(k, (gid, sel))
                if first[0] != gid:
                    overlaps.append(Overlap("same_node", k, first[0], gid, sel))
    for k, (gid, sel) in selected.items():
        for anc in _ancestors(tree, k):
            if anc in selected and selected[anc][0] != gid:
                overlaps.append(Overlap("parent_child", k, gid, selected[anc][0], sel))
                break
    owner: dict[NodeKey, str] = {}
    for k in tree.nodes:
        for cand in [k, *_ancestors(tree, k)]:
            if cand in selected:
                owner[k] = selected[cand][0]
                break
    return owner, overlaps, missing


def new_overlaps(
    old_groups: list[tuple[str, list[str]]], new_groups: list[tuple[str, list[str]]], tree: Tree
) -> list[Overlap]:
    """Overlaps present with ``new_groups`` that were not already present with ``old_groups``."""

    def sig(o: Overlap) -> tuple[str, NodeKey, frozenset[str]] | tuple[str, NodeKey, str, str]:
        # same_node: which group is "first" depends on list order, so compare the pair as a set
        if o.kind == "same_node":
            return (o.kind, o.node, frozenset((o.group_id, o.other_group_id)))
        return (o.kind, o.node, o.group_id, o.other_group_id)

    had = {sig(o) for o in assign(tree, old_groups)[1]}
    return [o for o in assign(tree, new_groups)[1] if sig(o) not in had]
