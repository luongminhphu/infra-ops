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
from app.modules.lifecycle.attendance import MAX_EMPLOYEES
from app.modules.lifecycle.id_suggest import failed_sources
from app.modules.lifecycle.models import Snapshot, SyncRun
from app.modules.lifecycle.normalize import id_key
from app.modules.lifecycle.settings import MODULE_ID

SETTINGS_KEY = "attendance"
NO_RUN = "Chưa có dữ liệu đồng bộ BioStar đầy đủ"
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
    smtp_profile_id: uuid.UUID | None = None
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
    """Newest finished run whose BioStar reads all succeeded (a partial BioStar read hides group members)."""
    runs = await session.scalars(
        select(SyncRun)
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
    return next((r for r in runs if not failed_sources(r.errors)[1]), None)


async def group_members(session: AsyncSession, settings: AttendanceSettings) -> dict[str, Any]:
    run = await latest_full_biostar_run(session)
    if run is None:
        return {"synced_at": None, "error": NO_RUN, "groups": [],
                "unassigned": {"count": 0, "groups": {}}}  # fmt: skip
    users = [
        s.data
        for s in (
            await session.scalars(
                select(Snapshot).where(Snapshot.run_id == run.id, Snapshot.system == "biostar_user")
            )
        ).all()
    ]
    by_group: dict[str, list[dict[str, Any]]] = {}
    for u in users:
        by_group.setdefault(fold(u.get("group") or ""), []).append(u)
    assigned: set[str] = set()
    out = []
    for g in settings.groups:
        keys = {fold(b) for b in g.biostar_groups}
        assigned |= keys
        members = [
            {
                "employee_id": str(u.get("employee_id") or u.get("user_id") or ""),
                "user_id": str(u.get("user_id") or ""),
                "name": u.get("name") or "",
                "group": u.get("group") or "",
                "active": bool(u.get("active")),
                "source": u.get("source"),
            }
            for k in keys
            for u in by_group.get(k, [])
        ]
        members = [m for m in members if m["employee_id"]]
        members.sort(key=lambda m: (m["employee_id"], m["source"] or ""))
        by_key: dict[str, list[dict[str, Any]]] = {}
        for m in members:
            by_key.setdefault(id_key(m["employee_id"]), []).append(m)
        out.append({
            "id": g.id, "name": g.name, "members": members, "too_large": len(members) > MAX_EMPLOYEES,
            "collisions": [{"id_key": k, "members": v} for k, v in by_key.items() if len(v) > 1],
        })  # fmt: skip
    left: Counter[str] = Counter()
    for k, us in by_group.items():
        if k and k not in assigned:
            left[us[0].get("group") or k] += len(us)
    return {
        "synced_at": run.finished_at,
        "error": None,
        "groups": out,
        "unassigned": {"count": sum(left.values()), "groups": dict(left)},
    }
