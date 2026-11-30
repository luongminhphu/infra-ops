"""Double click on "Đề xuất mua" for the same onboard line: the second request waits, then gets 409."""

from __future__ import annotations

import asyncio

from sqlalchemy import text

from app.core.db import get_sessionmaker

REF = "RTR-LOCK-1"


async def test_concurrent_onboard_proposals_one_wins(admin) -> None:  # type: ignore[no-untyped-def]
    body = {"kind": "new", "item": "Laptop Dell 5450", "quantity": 1, "source": "onboard", "source_ref": REF,
            "reason": "kho hết"}  # fmt: skip
    async with get_sessionmaker()() as holder:  # someone else is inside the critical section for this line
        await holder.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('workload.purchase.onboard'), hashtext(:ref))"),
            {"ref": REF},
        )
        tasks = [asyncio.create_task(admin.post("/api/workload/purchases", json=body)) for _ in range(2)]
        done, _ = await asyncio.wait(tasks, timeout=0.7)
        assert not done, "both requests must wait for the lock"
        await holder.rollback()
    results = await asyncio.gather(*tasks)
    codes = sorted(r.status_code for r in results)
    assert codes == [201, 409], [r.text for r in results]
    dup = next(r for r in results if r.status_code == 409)
    assert dup.json()["error"]["code"] == "purchase_duplicate"
