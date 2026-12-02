"""Grant-type matrix API (Phase 85)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.deps import CurrentUser, require
from app.core.auth.models import User
from app.core.db import get_session
from app.core.settings.models import ModuleSetting
from app.core.settings.service import save_settings
from app.modules.lifecycle import grants
from app.modules.lifecycle.settings import MODULE_ID

router = APIRouter(prefix="/grants", tags=["lifecycle"])
view_perm = require("lifecycle.grant.view")
manage_perm = require("lifecycle.grant.manage")


async def _out(session: AsyncSession) -> dict[str, Any]:
    row = await session.get(ModuleSetting, (MODULE_ID, grants.SETTINGS_KEY))
    policy = await grants.load(session)
    u = await session.get(User, row.updated_by) if row and row.updated_by else None
    return {
        "policy": policy.model_dump(mode="json"),
        "is_default": row is None,
        "updated_at": row.updated_at if row else None,
        "updated_by": (u.display_name or u.upn) if u else None,
        "return_requirements": grants.RETURN_REQUIREMENTS,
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
    await save_settings(session, user.actor, MODULE_ID, grants.SETTINGS_KEY, grants.GrantPolicy, body)
    await session.commit()
    return await _out(session)
