"""``/api/core/mail/smtp``: the shared SMTP configuration page (administrators). Bodies hold a password: never log them."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.deps import CurrentUser, require
from app.core.db import get_session
from app.core.mail import service
from app.core.permissions import CONNECTIONS_MANAGE

router = APIRouter(prefix="/mail/smtp", tags=["mail"])
manage = require(CONNECTIONS_MANAGE)


@router.get("")
async def get_smtp(
    _: CurrentUser = Depends(manage), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    return await service.view(session, await service.shared_smtp_profile(session))


@router.put("")
async def put_smtp(
    body: service.SmtpIn, user: CurrentUser = Depends(manage), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    return await service.save(session, user.actor, body)


@router.post("/check")
async def check_smtp(
    body: service.SmtpIn, user: CurrentUser = Depends(manage), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    return await service.check(session, user.actor, body)


@router.post("/test")
async def test_smtp(
    body: service.MailTestIn,
    user: CurrentUser = Depends(manage),
    session: AsyncSession = Depends(get_session),
) -> dict[str, bool]:
    await service.send_test(session, user.actor, body.to)
    return {"ok": True}
