"""Handover ledger writer (Phase 85): the single place that inserts `lifecycle_asset_movement` rows."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.lifecycle.models import AssetMovement


async def record_movement(
    session: AsyncSession,
    *,
    direction: str,
    asset: dict[str, Any],
    sdp_user_id: str | None,
    employee_id: str | None,
    person_name: str | None,
    at: datetime,
    at_source: str,
    source: str,
    job_id: uuid.UUID | None = None,
    request_ref: str | None = None,
    type_key: str | None = None,
    sync_run_id: uuid.UUID | None = None,
) -> AssetMovement | None:
    """Insert a movement unless the asset's latest row already says the same (same direction and SDP user).

    A Job write arriving after the sync saw the same change upgrades that row instead (source "job"). Does not
    commit: the caller's transaction owns it, so a retried step that rolled back leaves no row and one that
    committed finds its own row and inserts nothing. Select-then-insert; the caller holds the Job row lock.
    """
    last = await session.scalar(
        select(AssetMovement)
        .where(AssetMovement.asset_id == str(asset["id"]))
        .order_by(AssetMovement.created_at.desc(), AssetMovement.id.desc())
        .limit(1)
    )
    if last is not None and last.direction == direction and last.sdp_user_id == sdp_user_id:
        if last.source == "sync" and source == "job":
            last.source, last.job_id, last.request_ref = "job", job_id, request_ref
            if type_key and last.type_key is None and last.reconciled_at is None:
                last.type_key, last.type_auto = type_key, True
            await session.flush()
            return last
        return None
    row = AssetMovement(
        at=at,
        at_source=at_source,
        direction=direction,
        asset_id=str(asset["id"]),
        asset_name=asset.get("name"),
        asset_tag=asset.get("tag"),
        product_type=asset.get("product_type"),
        fa_code=asset.get("fa_code"),
        sdp_user_id=sdp_user_id,
        employee_id=employee_id,
        person_name=person_name,
        source=source,
        job_id=job_id,
        sync_run_id=sync_run_id,
        request_ref=request_ref,
        type_key=type_key,
        type_auto=type_key is not None,
        checks={},
    )
    session.add(row)
    await session.flush()
    return row


def diff_holders(
    prev: dict[str, dict[str, Any]], cur: list[dict[str, Any]]
) -> list[tuple[str, dict[str, Any], str | None, str | None]]:
    """(direction, asset, sdp_user_id, user_name) for every holder change of an asset present in BOTH reads.

    A->B gives return(A) then handover(B); None->B handover; A->None return. Assets only one side has are
    skipped (new / vanished assets are not a handover we can judge).
    """
    out: list[tuple[str, dict[str, Any], str | None, str | None]] = []
    for a in cur:
        before = prev.get(str(a["id"]))
        if before is None:
            continue
        old, new = before.get("user_id") or None, a.get("user_id") or None
        if old == new:
            continue
        if old:
            out.append(("return", a, old, before.get("user_name")))
        if new:
            out.append(("handover", a, new, a.get("user_name")))
    return out
