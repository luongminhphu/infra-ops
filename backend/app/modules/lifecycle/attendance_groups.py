"""Attendance groups: app-defined sets of BioStar user groups, with their mail settings and members."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from typing import Any, Self

from jinja2 import StrictUndefined, TemplateError
from jinja2.sandbox import SandboxedEnvironment
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings.service import load_settings
from app.core.text import fold
from app.modules.lifecycle.attendance import MAX_EMPLOYEES, excluded_groups
from app.modules.lifecycle.biostar_tree import NodeKey, Tree, assign, build, descendants, path_label
from app.modules.lifecycle.id_suggest import failed_sources
from app.modules.lifecycle.models import Snapshot, SyncRun
from app.modules.lifecycle.normalize import id_key
from app.modules.lifecycle.settings import MODULE_ID
from app.modules.lifecycle.settings import load as load_lifecycle_settings

SETTINGS_KEY = "attendance"
NO_RUN = "Chưa có dữ liệu đồng bộ BioStar đầy đủ"
TREE_WARNING = "Không đọc được cây nhóm BioStar – nhóm cha chỉ gồm người nằm trực tiếp trong nhóm."
# ASCII only (plain SMTP has no SMTPUTF8), no CR/LF, comma, semicolon or angle brackets: header safe.
EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
GROUP_ID = r"^[0-9a-f]{32}$"  # server generated (uuid4 hex)
MAX_RENDERED = 20_000
DEFAULT_SUBJECT = "[Chấm công] {{ nhom }} – kỳ {{ ky }}"
DEFAULT_BODY = (
    "Kính gửi anh/chị,\n\n"
    "IT gửi báo cáo chấm công của nhóm {{ nhom }} từ {{ tu_ngay }} đến {{ den_ngay }} "
    "({{ so_nguoi }} nhân sự, nhóm BioStar: {{ nhom_biostar }}).\n"
    "{% if thieu_du_lieu %}Lưu ý: có {{ thieu_du_lieu }} Mã NV chưa có dữ liệu chấm công (xem sheet Ghi chú).\n"
    "{% endif %}\nTrân trọng,\nIT"
)
# Sample values: a template is rendered once on save so a bad one (or a sandbox violation) is refused early.
SAMPLE = {"nhom": "Nhóm A", "ky": "11/2026", "tu_ngay": "26/10/2026", "den_ngay": "25/11/2026",
          "so_nguoi": 10, "nhom_biostar": "A, B", "thieu_du_lieu": 0}  # fmt: skip
_env = SandboxedEnvironment(autoescape=False, keep_trailing_newline=True, undefined=StrictUndefined)


def render(template: str, ctx: dict[str, Any]) -> str:
    out = _env.from_string(template).render(ctx)
    if len(out) > MAX_RENDERED:
        raise TemplateError(f"Nội dung sau khi áp mẫu dài quá {MAX_RENDERED} ký tự.")
    return out


def _emails(values: list[str]) -> list[str]:
    for v in values:
        if not EMAIL.match(v) or len(v) > 254:
            raise ValueError(f"Địa chỉ email không hợp lệ: {v[:60]!r}")
    return values


class AttendanceGroup(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=GROUP_ID)
    name: str = Field(min_length=1, max_length=100)
    biostar_groups: list[str] = Field(min_length=1, max_length=40)
    to: list[str] = Field(default_factory=list, max_length=20)
    cc: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("id", mode="before")
    @classmethod
    def _id(cls, v: Any) -> Any:
        return v or uuid.uuid4().hex

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v or "\n" in v or "\r" in v:
            raise ValueError("Tên nhóm phải là một dòng, không để trống.")
        return v

    @field_validator("biostar_groups")
    @classmethod
    def _bs(cls, v: list[str]) -> list[str]:
        out = [g.strip() for g in v]
        if any(not g or len(g) > 200 or "\n" in g for g in out):
            raise ValueError("Tên nhóm BioStar không hợp lệ.")
        return out

    _to = field_validator("to", "cc")(_emails)


class AttendanceSettings(BaseModel):
    groups: list[AttendanceGroup] = Field(default_factory=list, max_length=30)
    smtp_profile_id: uuid.UUID | None = (
        None  # deprecated (Phase 83): ignored, kept so stored settings still load
    )
    mail_subject: str = Field(DEFAULT_SUBJECT, min_length=3, max_length=300)
    mail_body: str = Field(DEFAULT_BODY, min_length=10, max_length=10000)
    auto_draft: bool = False

    @field_validator("mail_subject", "mail_body")
    @classmethod
    def _template(cls, v: str) -> str:
        try:
            render(v, SAMPLE)
        except TemplateError as exc:  # syntax errors and sandbox violations (SecurityError)
            raise ValueError(f"Mẫu email không hợp lệ: {exc}") from exc
        return v

    @model_validator(mode="after")
    def _unique(self) -> Self:
        ids = Counter(g.id for g in self.groups)
        names = Counter(fold(g.name) for g in self.groups)
        if dup := [i for i, n in ids.items() if n > 1]:
            raise ValueError(f"Trùng mã nhóm: {dup[0]}")
        if any(n > 1 for n in names.values()):
            raise ValueError("Tên nhóm chấm công bị trùng.")
        owner: dict[str, str] = {}
        for g in self.groups:
            for b in g.biostar_groups:
                if (prev := owner.setdefault(fold(b), g.name)) != g.name or (
                    sum(fold(x) == fold(b) for x in g.biostar_groups) > 1
                ):
                    raise ValueError(
                        f"Nhóm BioStar “{b}” thuộc nhiều nhóm chấm công (“{prev}” và “{g.name}”)."
                    )
        return self


async def load(session: AsyncSession) -> AttendanceSettings:
    return await load_settings(session, MODULE_ID, SETTINGS_KEY, AttendanceSettings)


async def latest_full_biostar_run(session: AsyncSession) -> SyncRun | None:
    """Newest finished run whose BioStar reads all succeeded (a partial BioStar read hides group members).

    A run that also saved the group tree wins over a newer one whose tree read failed (K1: members must not
    silently drop out of a parent group); with no such run the newest full run is returned (tree missing).
    """
    has_tree = (
        select(Snapshot.id).where(Snapshot.run_id == SyncRun.id, Snapshot.system == "biostar_group").exists()
    )
    rows = (
        await session.execute(
            select(SyncRun, has_tree)
            .where(
                SyncRun.finished_at.is_not(None),
                SyncRun.status.in_(["success", "partial"]),
                # retention deletes old snapshots: a run without BioStar users cannot tell who is in a group
                select(Snapshot.id)
                .where(Snapshot.run_id == SyncRun.id, Snapshot.system == "biostar_user")
                .exists(),
            )
            .order_by(SyncRun.started_at.desc())
            .limit(20)
        )
    ).all()
    full = [(r, t) for r, t in rows if not failed_sources(r.errors)[1]]
    good = next(
        (r for r, t in full if t and not any(str(k).startswith("groups:") for k in r.errors or {})), None
    )
    return good or (full[0][0] if full else None)


async def snapshot_tree(session: AsyncSession, run: SyncRun) -> tuple[list[dict[str, Any]], Tree | None]:
    """Users and the group tree of ONE run (``None`` tree: that run saved no groups, i.e. an older sync)."""

    async def read(system: str) -> list[dict[str, Any]]:
        stmt = select(Snapshot.data).where(Snapshot.run_id == run.id, Snapshot.system == system)
        return list((await session.scalars(stmt)).all())

    groups = await read("biostar_group")
    return await read("biostar_user"), (build(groups) if groups else None)


def place_users(
    tree: Tree, users: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], NodeKey | None]], int]:
    """Node of each user: by (source, group_id); else the node named like the leaf group when that name is unique
    in the user's source. Returns the placement and how many users with a group stayed unplaced."""
    by_name: dict[tuple[str, str], list[NodeKey]] = {}
    for k, n in tree.nodes.items():
        by_name.setdefault((k[0], fold(n.name)), []).append(k)
    out: list[tuple[dict[str, Any], NodeKey | None]] = []
    unmatched = 0
    for u in users:
        src = str(u.get("source") or "")
        key = (src, str(u["group_id"])) if u.get("group_id") not in (None, "") else None
        name = fold(u.get("group") or "")
        if key not in tree.nodes:
            same = by_name.get((src, name), []) if name else []
            key = same[0] if len(same) == 1 else None
            if key is None and (u.get("group_id") not in (None, "") or name):
                unmatched += 1  # a user with no group at all is neither matched nor unmatched
        out.append((u, key))
    return out, unmatched


def _member(u: dict[str, Any]) -> dict[str, Any]:
    return {
        "employee_id": str(u.get("employee_id") or u.get("user_id") or ""),
        "user_id": str(u.get("user_id") or ""),
        "name": u.get("name") or "",
        "group": u.get("group") or "",
        "active": bool(u.get("active")),
        "source": u.get("source"),
    }


async def group_members(session: AsyncSession, settings: AttendanceSettings) -> dict[str, Any]:
    run = await latest_full_biostar_run(session)
    if run is None:
        return {"synced_at": None, "error": NO_RUN, "groups": [], "tree_missing": False, "tree_error": None, "overlaps": [],
                "unassigned": {"count": 0, "groups": {}, "excluded": 0}}  # fmt: skip
    users, tree = await snapshot_tree(session, run)
    excluded = excluded_groups(await load_lifecycle_settings(session))
    owned: dict[str, list[dict[str, Any]]] = {g.id: [] for g in settings.groups}
    left: Counter[str] = Counter()
    left_excluded = 0
    overlaps: list[dict[str, Any]] = []
    missing: dict[str, list[str]] = {}
    unmatched = 0

    def leftover(u: dict[str, Any], label: str) -> None:
        nonlocal left_excluded
        if label:
            left[label] += 1
            left_excluded += fold(u.get("group") or "") in excluded

    if tree is None:  # run saved no group tree: match by leaf group name like before
        by_name = {fold(b): g.id for g in settings.groups for b in g.biostar_groups}
        for u in users:
            if gid := by_name.get(fold(u.get("group") or "")):
                if fold(u.get("group") or "") not in excluded:
                    owned[gid].append(u)
            else:
                leftover(u, u.get("group") or "")
    else:
        owner, ov, missing = assign(tree, [(g.id, g.biostar_groups) for g in settings.groups])
        names = {g.id: g.name for g in settings.groups}
        overlaps = [
            {"kind": o.kind, "node_path": path_label(tree.nodes[o.node]), "group": names[o.group_id],
             "other_group": names[o.other_group_id]}
            for o in ov
        ]  # fmt: skip
        placed, unmatched = place_users(tree, users)
        for u, key in placed:
            if key is None:
                leftover(u, u.get("group") or "")
            elif gid := owner.get(key):
                if fold(u.get("group") or "") not in excluded:
                    owned[gid].append(u)
            else:
                node = tree.nodes[key]
                leftover(u, path_label(node) or node.name)
    out = []
    for g in settings.groups:
        members = [m for m in map(_member, owned[g.id]) if m["employee_id"]]
        members.sort(key=lambda m: (m["employee_id"], m["source"] or ""))
        by_key: dict[str, list[dict[str, Any]]] = {}
        for m in members:
            by_key.setdefault(id_key(m["employee_id"]), []).append(m)
        out.append({
            "id": g.id, "name": g.name, "members": members, "too_large": len(members) > MAX_EMPLOYEES,
            "collisions": [{"id_key": k, "members": v} for k, v in by_key.items() if len(v) > 1],
            "missing": missing.get(g.id, []),
        })  # fmt: skip
    return {
        "synced_at": run.finished_at,
        "error": None,
        "groups": out,
        "tree_missing": tree is None,
        # source keys only: the raw read errors stay in the sync run
        "tree_error": ", ".join(
            str(k).removeprefix("groups:") for k in run.errors or {} if str(k).startswith("groups:")
        )
        or None,
        "unmatched_users": unmatched,
        "overlaps": overlaps,
        "unassigned": {"count": sum(left.values()), "groups": dict(left), "excluded": left_excluded},
    }


def tree_nodes(tree: Tree, users: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Picker rows: every node with its direct user count and the count including all descendants."""
    direct: Counter[NodeKey] = Counter(k for _, k in place_users(tree, users)[0] if k is not None)
    return [
        {
            "key": "|".join(k), "source": k[0], "id": k[1], "name": n.name, "path": n.path,
            "path_label": path_label(n), "depth": n.depth,
            "parent_key": "|".join(n.parent) if n.parent else None,
            "users_direct": direct[k], "users_total": sum(direct[d] for d in descendants(tree, {k})),
            "is_root": n.is_root,
        }
        for k, n in tree.nodes.items()
    ]  # fmt: skip
