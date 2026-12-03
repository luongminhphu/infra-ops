"""Grant-type matrix API (Phase 85)."""

from __future__ import annotations

import io
import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from openpyxl import Workbook
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import record
from app.core.auth.deps import CurrentUser, current_user, require
from app.core.auth.models import User
from app.core.db import get_session
from app.core.documents.models import Document
from app.core.errors import AppError, Conflict, NotFound, PermissionDenied
from app.core.settings.models import ModuleSetting
from app.core.settings.service import save_settings
from app.core.text import fold
from app.core.timeutil import TZ, fmt_date
from app.core.xlsx import header, safe
from app.modules.lifecycle import grants
from app.modules.lifecycle.grant_status import evaluate, requirements
from app.modules.lifecycle.models import AssetMovement, SyncRun
from app.modules.lifecycle.settings import MODULE_ID, LifecycleSettings, MatrixDevice, matrix_from_standard
from app.modules.lifecycle.settings import load as load_lifecycle

router = APIRouter(prefix="/grants", tags=["lifecycle"])
view_perm = require("lifecycle.grant.view")
manage_perm = require("lifecycle.grant.manage")
classify_perm = require("lifecycle.grant.classify")
reconcile_perm = require("lifecycle.grant.reconcile")


async def ledger_perm(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    """The ledger lists employee rows: whoever classifies or reconciles (`require` demands all codes)."""
    if not (user.has("lifecycle.grant.classify") or user.has("lifecycle.grant.reconcile")):
        raise PermissionDenied("Bạn không có quyền thực hiện thao tác này.")
    return user


LIST_LIMIT = 2000
EXPORT_LIMIT = 5000
KIND = {"handover": "lifecycle.handover", "return": "lifecycle.return"}


def _level_matrix(settings: LifecycleSettings) -> dict[str, Any]:
    """Read-only Ma trận phân cấp nhân viên for the grants page; license / software fields stay out."""
    m = settings.allocation_matrix or matrix_from_standard(settings.allocation_standard)
    return {
        "devices": [{"label": d.label, "note": d.note} for d in m.devices],
        "levels": [
            {
                "name": lv.name,
                "group": lv.group,
                "titles": lv.titles,
                "bands": lv.bands,
                "departments": lv.departments,
            }
            for lv in m.levels
        ],
        "cells": [
            [c.model_dump(mode="json", include={"on", "quantity", "tier", "reuse_only"}) for c in r]
            for r in m.cells
        ],
        "saved": settings.allocation_matrix is not None,
    }


async def _out(session: AsyncSession) -> dict[str, Any]:
    row = await session.get(ModuleSetting, (MODULE_ID, grants.SETTINGS_KEY))
    policy = await grants.load(session)
    settings = await load_lifecycle(session)
    matrix = grants.matrix_devices(settings)
    u = await session.get(User, row.updated_by) if row and row.updated_by else None
    default = row is None or policy == grants.default_policy()
    known = {fold(d.label) for d in matrix}
    return {
        "policy": policy.model_dump(mode="json"),
        # What is in use is the default: nothing saved, or a stored payload that no longer validates.
        "is_default": default,
        "devices": [{"label": d.label, "product_types": d.product_types} for d in matrix],
        # value_devices labels that match no matrix column (renamed / removed there): they mark nothing
        "unknown_value_devices": [v for v in policy.value_devices if fold(v) not in known],
        # the defaults are not "saved by" anyone
        "updated_at": None if default else (row.updated_at if row else None),
        "updated_by": None if default else ((u.display_name or u.upn) if u else None),
        "return_requirements": grants.RETURN_REQUIREMENTS,
        "level_matrix": _level_matrix(settings),
    }


@router.get("/policy")
async def get_policy(
    _: CurrentUser = Depends(view_perm), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    return await _out(session)


@router.put("/policy")
async def put_policy(
    body: dict[str, Any],
    user: CurrentUser = Depends(manage_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    old = {t.key for t in (await grants.load(session)).types}
    await save_settings(session, user.actor, MODULE_ID, grants.SETTINGS_KEY, grants.GrantPolicy, body)
    removed = old - {t.key for t in (await grants.load(session)).types}
    # unreconciled rows left on a situation this save removed (they become unclassified; nothing is blocked)
    orphaned = (
        {
            k: n
            for k, n in (
                await session.execute(
                    select(AssetMovement.type_key, func.count())
                    .where(AssetMovement.reconciled_at.is_(None), AssetMovement.type_key.in_(removed))
                    .group_by(AssetMovement.type_key)
                )
            ).all()
        }
        if removed
        else {}
    )
    await session.commit()
    return await _out(session) | {"orphaned": orphaned}


# ---------------------------------------------------------------- ledger (đối soát)


def _month_range(month: str | None) -> tuple[datetime, datetime]:
    """[start, end) of a calendar month in Vietnam time (default: this month)."""
    if month is None:
        now = datetime.now(TZ)
        y, m = now.year, now.month
    else:
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise AppError("Tháng không hợp lệ (định dạng YYYY-MM).", code="grant_bad_month")
        y, m = int(month[:4]), int(month[5:])
    return datetime(y, m, 1, tzinfo=TZ), datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=TZ)


async def _documents(session: AsyncSession, rows: list[AssetMovement]) -> dict[int, str | None]:
    """Signed biên bản per row id: one query for every employee on the page, matched in Python by asset.

    A document only counts when signed at/after the asset's previous opposite-direction row (a re-issue in
    June must not reuse January's biên bản)."""
    emp = {r.employee_id for r in rows if r.employee_id}
    docs = (
        (
            await session.execute(
                select(Document)
                .where(
                    Document.kind.in_(KIND.values()),
                    Document.status == "signed",
                    Document.subject_key.in_(emp),
                )
                .order_by(Document.signed_at, Document.created_at)
            )
        ).scalars()
        if emp
        else []
    )
    index: dict[tuple[str, str, str], list[tuple[datetime, str | None]]] = {}
    for d in docs:
        when = d.signed_at or d.finalized_at or d.created_at
        for a in (d.data or {}).get("assets") or []:
            if isinstance(a, dict) and a.get("sdp_asset_id"):
                index.setdefault((d.kind, d.subject_key or "", str(a["sdp_asset_id"])), []).append(
                    (when, d.number)
                )
    history: dict[str, list[tuple[datetime, int, str]]] = {}
    if index:
        for aid, at, mid, direction in await session.execute(
            select(AssetMovement.asset_id, AssetMovement.at, AssetMovement.id, AssetMovement.direction).where(
                AssetMovement.asset_id.in_({r.asset_id for r in rows})
            )
        ):
            history.setdefault(aid, []).append((at, mid, direction))
    out: dict[int, str | None] = {}
    for r in rows:
        cands = index.get((KIND[r.direction], r.employee_id or "", r.asset_id), [])
        prior = [
            at for at, mid, d in history.get(r.asset_id, []) if d != r.direction and (at, mid) < (r.at, r.id)
        ]
        floor = max(prior, default=None)
        ok = [n for when, n in cands if floor is None or when >= floor]
        out[r.id] = ok[-1] if ok else None
    return out


def _classified(r: AssetMovement, policy: grants.GrantPolicy) -> bool:
    """A reconciled row keeps the type it was closed with, even when the matrix no longer has that key."""
    return r.type_key is not None if r.reconciled_at else grants.is_classified(policy, r.type_key)


def _row_dict(r: AssetMovement) -> dict[str, Any]:
    return {"direction": r.direction, "type_key": r.type_key}


def _status(
    r: AssetMovement, policy: grants.GrantPolicy, doc: str | None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    reqs = requirements(policy, _row_dict(r))
    facts = {
        "request": bool(r.request_ref),
        "handover_signed": doc if r.direction == "handover" else None,
        "return_signed": doc if r.direction == "return" else None,
    }
    classified = r.direction == "return" or grants.is_classified(policy, r.type_key)
    return reqs, evaluate(reqs, r.checks or {}, facts, classified=classified)


def _view(
    r: AssetMovement, policy: grants.GrantPolicy, doc: str | None, devices: list[MatrixDevice]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(status, info: type name / code, Sổ TSCĐ text, device group). A reconciled row shows its frozen snapshot:
    later policy edits or new evidence never change a closed period."""
    snap = r.reconcile_snapshot if r.reconciled_at else None
    if snap and "complete" in snap:
        ev = {k: snap[k] for k in ("items", "complete", "missing")} | {"frozen": True}
        if "device_mismatch" in snap:
            ev["device_mismatch"] = snap["device_mismatch"]
        info = {k: snap.get(k) for k in ("type_name", "type_code", "fa_impact", "device")}
        return ev, info
    device = grants.device_for(r.product_type, r.asset_name, devices, policy.value_devices)
    ev = _status(r, policy, doc)[1] | {
        "frozen": False,
        "device_mismatch": grants.device_mismatch(policy, r.type_key, device),
    }
    t = next((t for t in policy.types if t.key == r.type_key), None)
    info = {
        "type_name": t.name if t else None,
        "type_code": t.code if t else None,
        "fa_impact": t.fa_impact if t else None,
        "device": device,
    }
    return ev, info


def _movement_out(
    r: AssetMovement, ev: dict[str, Any], doc: str | None, user: CurrentUser, info: dict[str, Any]
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": r.id,
        "at": r.at.isoformat(),
        "at_source": r.at_source,
        "direction": r.direction,
        "asset": {
            "id": r.asset_id,
            "name": r.asset_name,
            "tag": r.asset_tag,
            "product_type": r.product_type,
            "fa_code": r.fa_code,
        },
        "employee_id": r.employee_id,
        "person_name": r.person_name,
        "source": r.source,
        "request_ref": r.request_ref,
        "type_key": r.type_key,
        "type_name": info["type_name"],
        "type_code": info["type_code"],
        "device": info["device"],
        "type_auto": r.type_auto,
        "status": ev,
        "reconciled_by": r.reconciled_by,
        "reconciled_at": r.reconciled_at.isoformat() if r.reconciled_at else None,
        "reconcile_note": r.reconcile_note,
    }
    if user.has("lifecycle.job.view_all"):  # job / biên bản details only for those who may see Jobs
        out["job_id"] = str(r.job_id) if r.job_id else None
        out["document_number"] = doc
    return out


async def _month_rows(
    session: AsyncSession, month: str | None, direction: str | None, limit: int
) -> list[AssetMovement]:
    start, end = _month_range(month)
    q = select(AssetMovement).where(AssetMovement.at >= start, AssetMovement.at < end)
    if direction:
        q = q.where(AssetMovement.direction == direction)
    return list(
        (await session.execute(q.order_by(AssetMovement.at, AssetMovement.id).limit(limit))).scalars()
    )


@router.get("/movements")
async def list_movements(
    month: str | None = None,
    status: str = Query("all", pattern="^(all|unclassified|missing|unreconciled)$"),
    direction: str | None = Query(None, pattern="^(handover|return)$"),
    user: CurrentUser = Depends(ledger_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    rows = await _month_rows(session, month, direction, LIST_LIMIT + 1)
    truncated = len(rows) > LIST_LIMIT
    rows = rows[:LIST_LIMIT]
    policy = await grants.load(session)
    devices = grants.matrix_devices(await load_lifecycle(session))
    docs = await _documents(session, rows)
    items: list[dict[str, Any]] = []
    summary = {"total": 0, "complete": 0, "missing": 0, "unclassified": 0, "unreconciled": 0}
    for r in rows:
        ev, info = _view(r, policy, docs[r.id], devices)
        doc = (
            ((r.reconcile_snapshot or {}).get("documents") or {}).get(r.direction)
            if ev["frozen"]
            else docs[r.id]
        )
        out = _movement_out(r, ev, doc, user, info)
        unclassified = r.direction == "handover" and not _classified(r, policy)
        summary["total"] += 1
        summary["complete" if ev["complete"] else "missing"] += 1
        summary["unclassified"] += unclassified
        summary["unreconciled"] += r.reconciled_at is None
        if (
            status == "all"
            or (status == "unclassified" and unclassified)
            or (status == "missing" and not ev["complete"])
            or (status == "unreconciled" and r.reconciled_at is None)
        ):
            items.append(out)
    last_rec = max((r.reconciled_at for r in rows if r.reconciled_at), default=None)
    summary["new_after_reconcile"] = (
        sum(1 for r in rows if r.reconciled_at is None and r.created_at > last_rec) if last_rec else 0
    )
    last_run = await session.scalar(
        select(SyncRun).where(SyncRun.finished_at.is_not(None)).order_by(SyncRun.started_at.desc()).limit(1)
    )
    ledger_warning = ((last_run.errors or {}).get("movements") if last_run else None) or None
    return {
        "month": month,
        "items": items,
        "summary": summary,
        "truncated": truncated,
        "ledger_warning": ledger_warning,
    }


async def _locked(session: AsyncSession, ids: list[int]) -> list[AssetMovement]:
    rows = list(
        (
            await session.execute(
                select(AssetMovement)
                .where(AssetMovement.id.in_(ids))
                .order_by(AssetMovement.id)
                .with_for_update()
            )
        ).scalars()
    )
    if len(rows) != len(set(ids)):
        raise NotFound("Không tìm thấy dòng cấp phát.")
    return rows


def _not_reconciled(r: AssetMovement) -> None:
    if r.reconciled_at:
        raise Conflict("Dòng đã đối soát, hãy bỏ đối soát trước khi sửa.", code="grant_reconciled")


class TypeBody(BaseModel):
    type_key: str | None = None


@router.put("/movements/{movement_id}/type")
async def set_type(
    movement_id: int,
    body: TypeBody,
    user: CurrentUser = Depends(classify_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    (r,) = await _locked(session, [movement_id])
    if r.direction != "handover":
        raise AppError("Chỉ phân loại được lần bàn giao.", code="grant_not_handover")
    if body.type_key is not None and not grants.is_classified(await grants.load(session), body.type_key):
        raise AppError("Loại cấp phát không hợp lệ.", code="grant_bad_type")
    _not_reconciled(r)
    changed = body.type_key != r.type_key
    if changed or r.type_auto:
        dropped = len(r.checks or {}) if changed else 0
        before = {"type_key": r.type_key, "type_auto": r.type_auto, "checks": r.checks or {}}
        r.type_key, r.type_auto = body.type_key, False
        if changed:
            r.checks = {}
        await record(
            session,
            actor=user.actor,
            module_id=MODULE_ID,
            action="lifecycle.grant_classified",
            target_type="asset_movement",
            target_id=str(r.id),
            target_label=r.asset_tag or r.asset_name,
            before=before,
            after={"type_key": r.type_key, "type_auto": False, "checks_removed": dropped},
        )
        await session.commit()
    return {"id": r.id, "type_key": r.type_key, "type_auto": r.type_auto}


class CheckBody(BaseModel):
    done: bool
    note: str = Field("", max_length=500)


@router.put("/movements/{movement_id}/checks/{key}")
async def set_check(
    movement_id: int,
    key: str,
    body: CheckBody,
    user: CurrentUser = Depends(classify_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    (r,) = await _locked(session, [movement_id])
    reqs = {q["key"]: q for q in requirements(await grants.load(session), _row_dict(r))}
    if key not in reqs:
        raise AppError("Mục này không thuộc yêu cầu của dòng cấp phát.", code="grant_bad_check")
    _not_reconciled(r)
    note = body.note.strip()
    if body.done and reqs[key]["auto"] and not note:
        raise AppError("Xác nhận tay mục tự động cần ghi chú (ví dụ số ticket).", code="grant_note_required")
    checks = dict(r.checks or {})
    before = checks.get(key)
    if body.done:
        checks[key] = {
            "label": reqs[key]["label"],
            "by": user.upn,
            "at": datetime.now(TZ).isoformat(),
            "note": note,
            "manual": True,
        }
    else:
        checks.pop(key, None)
    r.checks = checks
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.grant_check_set",
        target_type="asset_movement",
        target_id=str(r.id),
        target_label=r.asset_tag or r.asset_name,
        before={"key": key, "check": before},
        after={"key": key, "check": checks.get(key)},
    )
    await session.commit()
    return {"id": r.id, "checks": r.checks}


class ReconcileBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    note: str = Field("", max_length=1000)


@router.post("/reconcile")
async def reconcile(
    body: ReconcileBody,
    user: CurrentUser = Depends(reconcile_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    note = body.note.strip()
    rows = [r for r in await _locked(session, body.ids) if not r.reconciled_at]
    if not rows:  # everything was already reconciled: nothing changes, nothing to audit
        return {"reconciled": 0, "missing_rows": 0}
    policy = await grants.load(session)
    devices = grants.matrix_devices(await load_lifecycle(session))
    cleared = [r.id for r in rows if r.type_key is not None and not grants.is_classified(policy, r.type_key)]
    for r in rows:
        if r.id in cleared:  # the matrix dropped this situation: its old ticks no longer apply
            r.type_key, r.type_auto, r.checks = None, False, {}
    docs = await _documents(session, rows)
    evals = {r.id: _status(r, policy, docs[r.id])[1] for r in rows}
    gaps = [r.id for r in rows if not evals[r.id]["complete"]]
    if gaps and not note:
        raise AppError(
            "Có dòng chưa đủ phê duyệt / bằng chứng: cần ghi chú để đối soát. Dòng: "
            + ", ".join(map(str, gaps)),
            code="grant_note_required",
            details={"ids": gaps},
        )
    now = datetime.now(TZ)
    months = {r.at.astimezone(TZ).strftime("%Y-%m") for r in rows}
    for r in rows:
        r.reconciled_by, r.reconciled_at, r.reconcile_note = user.upn, now, note
        t = next((t for t in policy.types if t.key == r.type_key), None)
        device = grants.device_for(r.product_type, r.asset_name, devices, policy.value_devices)
        r.reconcile_snapshot = {
            "type_key": r.type_key,
            "type_name": t.name if t else None,
            "type_code": t.code if t else None,
            "fa_impact": t.fa_impact if t else None,
            "device": device,
            "device_mismatch": grants.device_mismatch(policy, r.type_key, device),
            "request_ref": r.request_ref,
            "complete": evals[r.id]["complete"],
            "missing": evals[r.id]["missing"],
            "items": evals[r.id]["items"],
            "documents": {r.direction: docs[r.id]},
        }
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.grant_reconciled",
        target_type="asset_movement",
        target_id=months.pop()
        if len(months) == 1
        else None,  # ids can exceed the column: they are in `after`
        target_label=f"{len(rows)} dòng",
        after={
            "ids": [r.id for r in rows],
            "missing_rows": len(gaps),
            "type_cleared": cleared,
            "note": note,
            "snapshots": {
                str(r.id): {k: r.reconcile_snapshot[k] for k in ("type_key", "complete", "missing")}
                | {"document": docs[r.id]}
                for r in rows
                if r.reconcile_snapshot
            },
        },
    )
    await session.commit()
    return {"reconciled": len(rows), "missing_rows": len(gaps)}


class UnreconcileBody(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


@router.post("/movements/{movement_id}/unreconcile")
async def unreconcile(
    movement_id: int,
    body: UnreconcileBody,
    user: CurrentUser = Depends(reconcile_perm),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    if not body.note.strip():
        raise AppError("Cần ghi lý do bỏ đối soát.", code="grant_note_required")
    (r,) = await _locked(session, [movement_id])
    if not r.reconciled_at:
        raise Conflict("Dòng chưa được đối soát.", code="grant_not_reconciled")
    before = {
        "reconciled_by": r.reconciled_by,
        "reconciled_at": r.reconciled_at.isoformat(),
        "reconcile_note": r.reconcile_note,
        "reconcile_snapshot": r.reconcile_snapshot,
    }
    r.reconciled_by = r.reconciled_at = r.reconcile_snapshot = None
    r.reconcile_note = ""
    policy = await grants.load(session)
    cleared = r.type_key is not None and not grants.is_classified(policy, r.type_key)
    # a Phase 85 "onboarding" row keeps its ticks under A1 when the matrix still has it
    remap = cleared and r.type_key == "onboarding" and grants.is_classified(policy, "a1_stock")
    if remap:
        before["type_key"] = r.type_key
        r.type_key, cleared = "a1_stock", False
    if cleared:  # the matrix dropped this situation: back to unclassified, old ticks no longer apply
        before["type_key"], before["checks"] = r.type_key, r.checks or {}
        r.type_key, r.type_auto, r.checks = None, False, {}
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.grant_unreconciled",
        target_type="asset_movement",
        target_id=str(r.id),
        target_label=r.asset_tag or r.asset_name,
        before=before,
        after={"reason": body.note.strip(), "type_cleared": cleared, "type_remapped": remap},
    )
    await session.commit()
    return {"id": r.id}


@router.get("/movements/export")
async def export_movements(
    month: str | None = None,
    user: CurrentUser = Depends(ledger_perm),
    session: AsyncSession = Depends(get_session),
) -> Response:
    rows = await _month_rows(session, month, None, EXPORT_LIMIT + 1)
    if len(rows) > EXPORT_LIMIT:
        raise AppError(f"Quá {EXPORT_LIMIT} dòng, không xuất được tháng này.", code="grant_export_too_large")
    policy = await grants.load(session)
    devices = grants.matrix_devices(await load_lifecycle(session))
    docs = await _documents(session, rows)
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Cấp phát"
    header(
        ws,
        ["Ngày", "Hướng", "Loại", "Nhóm thiết bị", "Lệch nhóm", "Tài sản", "Asset tag", "Mã TSCĐ", "Mã NV", "Người", "Nguồn", "Request",
         "Phê duyệt + bằng chứng", "Sổ TSCĐ", "Đã đối soát", "Ghi chú"],
        [12, 10, 30, 16, 12, 28, 14, 14, 10, 24, 14, 12, 44, 40, 28, 40],
    )  # fmt: skip
    for r in rows:
        ev, info = _view(r, policy, docs[r.id], devices)
        if r.direction == "handover" and not _classified(r, policy):
            state = "Chưa phân loại"
        elif ev["complete"]:
            state = "Đủ"
        else:
            state = "Thiếu: " + ", ".join(i["label"] for i in ev["items"] if not i["done"])
        ws.append(
            [safe(v) for v in (
                fmt_date(r.at), "Bàn giao" if r.direction == "handover" else "Thu hồi",
                grants.type_label(info["type_code"], info["type_name"]),
                (info["device"] or {}).get("name", ""), "Lệch" if ev.get("device_mismatch") else "",
                r.asset_name or "", r.asset_tag or "", r.fa_code or "",
                r.employee_id or "", r.person_name or "", "Job" if r.source == "job" else "Đồng bộ SDP",
                r.request_ref or "", state, info["fa_impact"] or "",
                f"{r.reconciled_by}, {fmt_date(r.reconciled_at)}" if r.reconciled_at else "",
                r.reconcile_note,
            )]
        )  # fmt: skip
    buf = io.BytesIO()
    wb.save(buf)
    y_m = (month or datetime.now(TZ).strftime("%Y-%m")).replace("-", "")
    await record(
        session,
        actor=user.actor,
        module_id=MODULE_ID,
        action="lifecycle.grant_exported",
        target_type="grant_ledger",
        target_id=y_m,
        target_label=f"Cấp phát {y_m}",
        after={"rows": len(rows)},
    )
    await session.commit()
    return Response(
        buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="cap-phat-{y_m}.xlsx"'},
    )


async def next_action(session: AsyncSession, user: Any) -> list[dict[str, Any]]:
    """One item while handovers of this or last month are still unclassified."""
    now = datetime.now(TZ)
    start = datetime(now.year - (now.month == 1), (now.month - 2) % 12 + 1, 1, tzinfo=TZ)
    keys = [t.key for t in (await grants.load(session)).types]
    n, oldest = (
        await session.execute(
            select(func.count(), func.min(AssetMovement.at)).where(
                AssetMovement.direction == "handover",
                # same rule as `_classified`: a reconciled row keeps its closed type
                or_(
                    AssetMovement.type_key.is_(None),
                    (AssetMovement.reconciled_at.is_(None)) & AssetMovement.type_key.not_in(keys),
                ),
                AssetMovement.at >= start,
            )
        )
    ).one()
    if not n:
        return []
    return [
        {
            "key": "lifecycle.grants.unclassified",
            "kind": "grants",
            "priority": 2,
            "title": f"{n} lần cấp phát chưa phân loại",
            "detail": "Tháng này và tháng trước",
            "due": None,
            "href": f"/lifecycle/grants?tab=reconcile&status=unclassified&month={oldest.astimezone(TZ):%Y-%m}",
            "action": "Phân loại",
        }
    ]
