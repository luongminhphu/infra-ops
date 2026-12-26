"""Offboard door access on every BioStar system (main + the extra ones).

All systems are read first, then written: a dry-run overlay is not per system. One system failing never
stops the others. Extra systems are only ever disabled, never deleted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.connections.service import open_connection, select_profile
from app.core.connectors.base import Purpose
from app.core.connectors.biostar import BioStarClient
from app.core.connectors.http import ConnectorHttpError
from app.core.workflow.definitions import StepContext, StepOutcome
from app.modules.lifecycle import normalize
from app.modules.lifecycle.offboard_lock import lock_gate, lock_line, transient
from app.modules.lifecycle.parsing import name_key
from app.modules.lifecycle.settings import load as load_module_settings
from app.modules.lifecycle.settings import offboard_biostars


@dataclass
class _Found:
    name: str
    which: dict[str, Any]
    main: bool
    user: dict[str, Any] | None = None
    note: str = ""
    problem: str = ""  # why this system could not be handled
    retry: bool = False  # the problem is temporary


def _err(exc: Exception) -> str:
    if isinstance(exc, ConnectorHttpError):
        return f"{exc.message} {exc.hint}".strip()
    return getattr(exc, "message", None) or type(exc).__name__


def _locked(user: dict[str, Any]) -> bool:
    return str(user.get("disabled")).lower() == "true" and not user.get("access_groups")


async def _match(c: BioStarClient, found: _Found, emp: dict[str, Any]) -> None:
    """The exact employee ID, else the single user with the same last 5 digits AND the same name."""
    eid = str(emp["id"])
    name = name_key(str(emp.get("full_name") or ""))
    if user := await c.get_user(eid):
        if found.main or (name and name_key(str(user.get("name") or "")) == name):
            found.user = user
        else:  # extra systems number their users themselves: the same ID may be someone else
            found.note = (
                f"{found.name}: user mã {eid} mang tên khác ({user.get('name')}) – không đụng, hãy kiểm tra."
            )
        return
    same_digits = [
        u
        for u in await c.list_users()
        if normalize.id_key(str(u.get("user_id") or "")) == normalize.id_key(eid)
    ]
    matches = [u for u in same_digits if name and name_key(str(u.get("name") or "")) == name]
    listed = ", ".join(f"{u.get('user_id')} – {u.get('name')}" for u in matches or same_digits)
    if len(matches) > 1:
        found.problem = (
            f"{found.name}: nhiều user cùng khớp ({listed}) – khoá tay user đúng trên hệ thống đó."
        )
    elif matches:
        found.user = await c.get_user(str(matches[0]["user_id"]))
    elif same_digits:
        found.note = (
            f"{found.name}: có user cùng 5 số cuối nhưng khác tên ({listed}) – không đụng, hãy kiểm tra."
        )


async def _read_all(ctx: StepContext) -> list[_Found]:
    s = await load_module_settings(ctx.session)
    out: list[_Found] = []
    for i, which in enumerate(offboard_biostars(s)):
        profile = await select_profile(ctx.session, "biostar", **which)
        f = _Found(profile.name if profile else "BioStar", which, main=i == 0)
        try:
            _, conn = await open_connection(ctx.session, "biostar", Purpose.READ, **which)
            async with BioStarClient(conn) as c:
                await _match(c, f, ctx.params.get("employee") or {})
        except Exception as exc:
            f.problem, f.retry = f"{f.name}: không đọc được – {_err(exc)}", transient(exc)
        out.append(f)
    return out


async def biostar_offboard(ctx: StepContext) -> StepOutcome:
    s = await load_module_settings(ctx.session)
    if gate := await lock_gate(ctx, s):
        return gate
    previous = {r["name"]: r for r in (getattr(ctx.step, "output", None) or {}).get("systems", [])}
    results: list[dict[str, Any]] = []
    before: dict[str, Any] = {}
    found = await _read_all(ctx)
    for f in found:
        uid = str(f.user["user_id"]) if f.user else None
        result = "error" if f.problem else "not_found"
        delete = f.main and s.biostar_offboard_action == "delete"
        if f.user and _locked(f.user) and not delete:
            result = "already"
        elif f.user:
            try:
                _, conn = await open_connection(ctx.session, "biostar", Purpose.WRITE, **f.which)
                async with BioStarClient(conn) as c:
                    if delete:
                        await c.delete_user(uid or "")
                    else:
                        await c.update_user(uid or "", {"disabled": "true", "access_groups": []})
                result = "deleted" if delete else "disabled"
                before.setdefault("systems", {})[f.name] = f.user
                if f.main:
                    before["user"] = f.user
            except Exception as exc:
                result, f.retry = "error", transient(exc)
                f.problem = (
                    f"{f.name}: không khoá được user {uid} – {_err(exc)}. "
                    "Vô hiệu hoá tay trên hệ thống đó rồi bấm Chạy lại."
                )
        # An earlier run of this step already locked it: keep saying so.
        was = previous.get(f.name) or {}
        if result in ("not_found", "already") and was.get("result") in ("disabled", "deleted"):
            uid, result = was.get("user_id"), was["result"]
        results.append({"name": f.name, "user_id": uid, "result": result})

    done = [r for r in results if r["result"] in ("disabled", "deleted", "already")]
    action = "none"
    if done:
        action = "delete" if any(r["result"] == "deleted" for r in done) else "disable"
    output = {"action": action, "systems": results}
    text = {"disabled": "đã vô hiệu hoá", "deleted": "đã xoá", "already": "đã khoá sẵn"}
    parts = [f"{r['name']}: {text[r['result']]} user {r['user_id']}." for r in done]
    problems = [f for f in found if f.problem]
    parts += [f.problem for f in problems] + [f.note for f in found if f.note]
    if not done and not problems:
        parts.insert(
            0,
            f"Không tìm thấy user BioStar mã {(ctx.params.get('employee') or {}).get('id')} trên hệ thống nào – "
            "kiểm tra tay trên từng BioStar trước khi xác nhận.",
        )
    message = " ".join(parts)
    kept = before or None
    if any(not f.retry for f in problems):
        return StepOutcome("failed", message, output, kept)
    if problems:
        return StepOutcome("waiting", f"{message} Thử lại sau 2 phút.", output, kept, retry_in_seconds=120)
    return StepOutcome("done", message, output, kept)


async def preview_biostar_offboard(ctx: StepContext) -> list[str]:
    s = await load_module_settings(ctx.session)
    lines = []
    for f in await _read_all(ctx):
        if f.problem:
            lines.append(f.problem)
        elif f.user is None:
            lines.append(f.note or f"{f.name}: không có user mang mã / tên này.")
        else:
            n = normalize.biostar_user(f.user)
            verb = (
                "Xoá"
                if f.main and s.biostar_offboard_action == "delete"
                else "Vô hiệu hoá và gỡ mọi nhóm quyền"
            )
            lines.append(
                f"{f.name}: {verb} user {n['user_id']} – {n['name']} (hiện "
                f"{'đang hoạt động' if n['active'] else 'không hoạt động'}, "
                f"nhóm quyền: {', '.join(n['access_groups']) or 'không có'})."
            )
    return [*lines, lock_line(ctx.params), "Cần nhập lại Mã NV để xác nhận trước khi chạy."]
