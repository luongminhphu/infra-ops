"""Deleting a stocktake opened by mistake: Administrator only, not closed, no record, name retyped."""

from __future__ import annotations

import unicodedata
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from app.core.audit.models import AuditLog
from app.core.db import get_sessionmaker
from app.modules.lifecycle.models import FaRegisterRow, Stocktake, StocktakeItem, StocktakeZone
from tests.test_workload import _user

NAME = "Kiểm kê nhầm 2026"


async def _make(status: str = "counting", record: bool = False) -> str:
    async with get_sessionmaker()() as s:
        st = Stocktake(
            name=NAME,
            cutoff=date(2026, 12, 31),
            status=status,
            created_by="t@test.local",
            record_document_id=uuid.uuid4() if record else None,
            fa_registers={"tscd": {"filename": "so.xlsx"}},
        )
        s.add(st)
        await s.flush()
        zone = StocktakeZone(stocktake_id=st.id, name="Tầng 1", position=0)
        s.add(zone)
        await s.flush()
        s.add(
            StocktakeItem(stocktake_id=st.id, name="LT", count="found", zone_id=zone.id)
        )  # SET NULL + CASCADE
        s.add(StocktakeItem(stocktake_id=st.id, name="Lạ", count="extra"))
        s.add(FaRegisterRow(stocktake_id=st.id, kind="tscd", row_no=1, code="TS1", cost=Decimal(1)))
        await s.commit()
        return str(st.id)


async def _count(model, sid: str) -> int:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:
        return await s.scalar(select(func.count()).select_from(model).where(model.stocktake_id == sid))


async def test_admin_deletes_an_open_stocktake_with_everything_under_it(admin) -> None:  # type: ignore[no-untyped-def]
    sid = await _make("reviewing")
    url = f"/api/lifecycle/stocktakes/{sid}"
    assert (await admin.get(url)).json()["deletable"] is True
    # NFD spelling of the name still matches.
    r = await admin.delete(url, params={"confirm_name": unicodedata.normalize("NFD", f"  {NAME} ")})
    assert r.status_code == 204, r.text
    for m in (StocktakeZone, StocktakeItem, FaRegisterRow):
        assert await _count(m, sid) == 0
    async with get_sessionmaker()() as s:
        assert await s.get(Stocktake, uuid.UUID(sid)) is None
        log = await s.scalar(select(AuditLog).where(AuditLog.target_id == sid))
    assert log.action == "lifecycle.stocktake_deleted" and log.target_label == NAME
    b = log.before
    assert (b["name"], b["cutoff"], b["status"], b["created_by"]) == (
        NAME,
        "2026-12-31",
        "reviewing",
        "t@test.local",
    )
    assert (b["items"], b["extras"], b["counted"], b["registers"]) == (
        2,
        1,
        {"found": 1, "extra": 1},
        ["tscd"],
    )


async def test_wrong_name_closed_record_missing_and_roles(admin, client) -> None:  # type: ignore[no-untyped-def]
    sid = await _make()
    url = f"/api/lifecycle/stocktakes/{sid}"
    r = await admin.delete(url, params={"confirm_name": "sai"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "stocktake_confirm_mismatch"
    assert await _count(StocktakeItem, sid) == 2

    for role in ("manager", "supervisor"):
        await _user(admin, role, f"del-{role}@test.local")
        await client.login(f"del-{role}@test.local")
        assert (await client.delete(url, params={"confirm_name": NAME})).status_code == 403
    assert await _count(StocktakeItem, sid) == 2

    for sid2 in (await _make("closed"), await _make(record=True)):
        u = f"/api/lifecycle/stocktakes/{sid2}"
        assert (await admin.get(u)).json()["deletable"] is False
        r = await admin.delete(u, params={"confirm_name": NAME})
        assert r.status_code == 409 and r.json()["error"]["code"] == "stocktake_not_deletable"
        assert await _count(StocktakeItem, sid2) == 2

    missing = f"/api/lifecycle/stocktakes/{uuid.uuid4()}"
    assert (await admin.delete(missing, params={"confirm_name": NAME})).status_code == 404
