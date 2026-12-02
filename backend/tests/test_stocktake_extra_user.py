"""An asset found on site can name its SDP user (looked up server-side) and people find users safely."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from app.core.audit.models import AuditLog
from app.core.db import get_sessionmaker
from app.modules.lifecycle.fa_register import reconcile_registers
from app.modules.lifecycle.models import Snapshot, Stocktake, StocktakeZone, SyncRun
from tests.test_workload import _user

USER = {
    "name": "Nguyễn Văn An",
    "email": "an.nguyen@corp.test",
    "employee_id": "003551",
    "department": "Kế Toán",
}


async def _run(age: int, systems: dict[str, list[dict]], status: str = "success") -> None:  # type: ignore[type-arg]
    async with get_sessionmaker()() as s:
        t = datetime.now(UTC) - timedelta(days=age)
        run = SyncRun(trigger="manual", started_at=t, finished_at=t, status=status)
        s.add(run)
        await s.flush()
        for system, rows in systems.items():
            for r in rows:
                s.add(Snapshot(run_id=run.id, system=system, external_id=r["id"], data=r))
        await s.commit()


async def _stocktake() -> tuple[str, str]:
    async with get_sessionmaker()() as s:
        st = Stocktake(
            name="Kỳ user", cutoff=date(2026, 12, 31), status="counting", created_by="t@test.local"
        )
        s.add(st)
        await s.flush()
        z = StocktakeZone(stocktake_id=st.id, name="Tầng 9", position=0)
        s.add(z)
        await s.commit()
        return str(st.id), str(z.id)


async def test_extra_stores_the_looked_up_user_and_search_hides_email(admin, client) -> None:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:  # earlier tests' runs must not leak in
        for r in await s.scalars(select(SyncRun)):
            await s.delete(r)
        await s.commit()
    sid, zone = await _stocktake()
    base = f"/api/lifecycle/stocktakes/{sid}"
    # No run with users yet: partial run with assets only.
    await _run(3, {"sdp_user": [{"id": "u1", **USER}]})
    await _run(
        1, {"sdp_asset": [{"id": "a1"}]}, status="partial"
    )  # newest, but no users: the older run is used
    bad = await admin.post(f"{base}/extras", json={"name": "L", "serial": "S0", "sdp_user_id": "nope"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "extra_bad_user"
    ok = await admin.post(
        f"{base}/extras", json={"name": "Laptop lạ", "serial": "S1", "sdp_user_id": "u1", "zone_id": zone}
    )
    assert ok.status_code == 201, ok.text
    out = ok.json()
    assert (out["user_name"], out["employee_id"], out["department"]) == ("Nguyễn Văn An", "003551", "Kế Toán")
    blank = await admin.post(f"{base}/extras", json={"name": "Máy", "serial": "S2", "sdp_user_id": ""})
    assert (
        blank.status_code == 201 and blank.json()["user_name"] is None and blank.json()["employee_id"] is None
    )
    async with get_sessionmaker()() as s:
        log = await s.scalar(
            select(AuditLog).where(
                AuditLog.action == "lifecycle.stocktake_extra_added",
                AuditLog.target_id == sid,
                AuditLog.target_label.endswith(
                    "Laptop lạ"
                ),  # several extras: pick this one, not the first row
            )
        )
    assert log.after["employee_id"] == "003551" and log.after["user_name"] == "Nguyễn Văn An"
    spaces = await admin.post(f"{base}/extras", json={"name": "Máy", "serial": "S9", "sdp_user_id": " "})
    assert spaces.status_code == 201 and spaces.json()["user_name"] is None

    # Search: operator with a zone; matches name / employee id / department, never e-mail.
    await _user(admin, "operator", "xu-op@test.local")
    await _user(admin, "operator", "xu-op2@test.local")
    await _user(admin, "viewer", "xu-view@test.local")
    counters = {c["upn"]: c["id"] for c in (await admin.get("/api/lifecycle/stocktake-counters")).json()}
    assert (
        await admin.put(f"{base}/zones/{zone}", json={"user_id": counters["xu-op@test.local"]})
    ).status_code == 200
    await client.login("xu-op@test.local")
    r = await client.get(f"{base}/sdp-users", params={"q": "nguyen van"})
    assert r.status_code == 200 and r.json()["available"] is True and r.json()["as_of"]
    assert r.json()["items"] == [
        {"id": "u1", "name": "Nguyễn Văn An", "employee_id": "003551", "department": "Kế Toán"}
    ]
    assert len((await client.get(f"{base}/sdp-users", params={"q": "003551"})).json()["items"]) == 1
    assert len((await client.get(f"{base}/sdp-users", params={"q": "ke toan"})).json()["items"]) == 1
    assert (await client.get(f"{base}/sdp-users", params={"q": "corp.test"})).json()["items"] == []
    assert (await client.get(f"{base}/sdp-users", params={"q": "a"})).status_code == 422

    await client.login("xu-op2@test.local")  # counts, but holds no zone
    assert (await client.get(f"{base}/sdp-users", params={"q": "nguyen"})).status_code == 403
    await client.login("xu-view@test.local")  # cannot count at all
    assert (await client.get(f"{base}/sdp-users", params={"q": "nguyen"})).status_code == 403

    async with get_sessionmaker()() as s:
        st = await s.get(Stocktake, UUID(sid))
        st.status = "closed"
        await s.commit()
    r = await admin.get(f"{base}/sdp-users", params={"q": "nguyen"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stocktake_closed"


async def test_no_user_data_means_unavailable(admin) -> None:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:
        for r in await s.scalars(select(SyncRun)):
            await s.delete(r)
        await s.commit()
    await _run(1, {"sdp_asset": [{"id": "a1"}]}, status="partial")
    sid, _ = await _stocktake()
    base = f"/api/lifecycle/stocktakes/{sid}"
    r = await admin.post(f"{base}/extras", json={"name": "L", "serial": "S9", "sdp_user_id": "u1"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "sdp_users_unavailable"
    s = await admin.get(f"{base}/sdp-users", params={"q": "nguyen"})
    assert s.json() == {"items": [], "available": False, "as_of": None}


def test_an_extra_sits_in_its_zone_not_its_users_department() -> None:
    items = [
        {"count": "extra", "name": "L", "serial": "S1", "department": "Kế Toán", "zone": "Tầng 9"},
        {"count": "found", "name": "M", "serial": "S2", "department": "IT", "zone": "Tầng 1"},
    ]
    rows = [
        {"kind": k, "row_no": 1, "code": f"{k}X", "code_norm": f"{k}x", "name": "n"} for k in ("tscd", "ccdc")
    ]
    out = reconcile_registers(rows, items)["off_register"]
    assert {o["serial"]: o["place"] for o in out} == {"S1": "Tầng 9", "S2": "IT"}
