"""Attendance drafts: SMTP send (claim, partial refusal, unknown), .eml download, mark as sent."""

from __future__ import annotations

import asyncio
import email
import smtplib
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from email import policy
from typing import Any, ClassVar

import pytest
from sqlalchemy import delete, select, update

from app.core.audit.models import AuditLog
from app.core.auth.models import User
from app.core.connections.models import ConnectionProfile
from app.core.connectors import smtp
from app.core.db import get_sessionmaker
from app.core.storage.service import save_file
from app.modules.lifecycle.models import AttendanceDraft
from tests.test_workload import _user

D = "/api/lifecycle/attendance/drafts"
S = "/api/lifecycle/attendance/settings"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DATA = b"PK\x03\x04fake-xlsx"
G1 = "a" * 32
ME = "admin@test.local"


class Fake:
    sent: ClassVar[list[Any]] = []
    result: ClassVar[Any] = {}
    delay: ClassVar[float] = 0

    def __init__(self, host: str, port: int, timeout: float = 0) -> None: ...
    def ehlo(self) -> None: ...
    def starttls(self, context: Any = None) -> None: ...
    def login(self, user: str, password: str) -> None: ...
    def quit(self) -> None: ...
    def close(self) -> None: ...

    def send_message(self, msg: Any) -> Any:
        time.sleep(Fake.delay)
        if isinstance(Fake.result, Exception):
            raise Fake.result
        Fake.sent.append(msg)
        return Fake.result


@pytest.fixture(autouse=True)
def fake(monkeypatch):  # type: ignore[no-untyped-def]
    Fake.sent, Fake.result, Fake.delay = [], {}, 0
    monkeypatch.setattr(smtp, "smtp_factory", Fake)


async def _reset_smtp() -> None:
    async with get_sessionmaker()() as s:
        await s.execute(delete(ConnectionProfile).where(ConnectionProfile.system_type == "smtp"))
        await s.commit()


@pytest.fixture
async def env(admin):  # type: ignore[no-untyped-def]
    await _reset_smtp()  # the shared SMTP profile is global state: start from one known profile
    prof = (
        await admin.post(
            "/api/core/connections",
            json={
                "system_type": "smtp", "name": "SMTP Att", "base_url": "https://smtp.test",
                "config": {"host": "smtp.test", "port": 25, "tls_mode": "none", "from_address": "ops@test"},
            },
        )
    ).json()  # fmt: skip
    r = await admin.put(
        f"/api/core/connections/{prof['id']}/credentials/write",
        json={"auth_type": "smtp_login", "public": {}, "secrets": {}},
    )
    assert r.status_code == 200, r.text
    async with get_sessionmaker()() as s:
        await s.execute(update(User).where(User.upn == ME).values(email=ME))
        await s.commit()
    yield prof["id"]
    async with get_sessionmaker()() as s:
        await s.execute(delete(AttendanceDraft))
        await s.commit()
    await admin.put(S, json={})


async def _group(
    admin: Any, prof: str | None, to: list[str] | None = None, cc: list[str] | None = None
) -> str:
    body: dict[str, Any] = {
        "groups": [{"id": G1, "name": "Alpha", "biostar_groups": ["Alpha"],
                    "to": ["hr@x.vn"] if to is None else to, "cc": ["cc@x.vn"] if cc is None else cc}]
    }  # fmt: skip
    r = await admin.put(S, json=body)
    assert r.status_code == 200, r.text
    return G1


async def _draft(group_id: str = G1, status: str = "draft", **kw: Any) -> str:
    async with get_sessionmaker()() as s:
        f = await save_file(s, DATA, "ChamCong_alpha_2026-11.xlsx", XLSX, None)
        d = AttendanceDraft(
            period_end=date(2026, 11, 25), group_id=group_id, group_name="Alpha", to=["old@x.vn"], cc=[],
            subject="[Chấm công] Alpha", body="Nội dung\nđây", file_id=f.id, filename="ChamCong_alpha_2026-11.xlsx",
            status=status, **kw,
        )  # fmt: skip
        s.add(d)
        await s.commit()
        return str(d.id)


async def _row(draft_id: str) -> AttendanceDraft:
    async with get_sessionmaker()() as s:
        return await s.get(AttendanceDraft, uuid.UUID(draft_id))  # type: ignore[return-value]


async def test_send_ok_uses_current_group_config(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    r = await admin.post(f"{D}/{did}/send")
    assert r.status_code == 200, r.text
    j = r.json()
    assert (
        j["status"] == "sent" and j["sent_via"] == "smtp" and j["to"] == ["hr@x.vn"]
    )  # not the stale old@x.vn
    assert j["filename"] == "ChamCong_alpha_2026-11.xlsx" and j["sent_by_name"]
    (msg,) = Fake.sent
    assert msg["Auto-Submitted"] is None  # a person's mail, not an automatic one
    assert msg["To"] == "hr@x.vn" and msg["Cc"] == f"cc@x.vn, {ME}" and msg["Reply-To"] == ME
    (att,) = list(msg.iter_attachments())
    assert att.get_filename() == "ChamCong_alpha_2026-11.xlsx" and att.get_payload(decode=True) == DATA
    assert (await admin.post(f"{D}/{did}/send")).status_code == 409  # sent: never twice
    async with get_sessionmaker()() as s:
        acts = set(await s.scalars(select(AuditLog.action).where(AuditLog.target_id == did)))
    assert {"lifecycle.attendance_mail_sending", "lifecycle.attendance_mail_sent"} <= acts


async def test_concurrent_send_once(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    Fake.delay = 0.4
    a, b = await asyncio.gather(admin.post(f"{D}/{did}/send"), admin.post(f"{D}/{did}/send"))
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    assert len(Fake.sent) == 1
    assert "already_sending" in (a.text + b.text) or "draft_not_sendable" in (a.text + b.text)


async def test_partial_refusal(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    Fake.result = {"cc@x.vn": (550, b"no")}
    j = (await admin.post(f"{D}/{did}/send")).json()
    assert j["status"] == "sent" and j["rejected"] == ["cc@x.vn"] and "2/3" in j["status_detail"]


async def test_failed_can_retry_unknown_cannot(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    Fake.result = smtplib.SMTPRecipientsRefused({"hr@x.vn": (550, b"no")})
    j = (await admin.post(f"{D}/{did}/send")).json()
    assert (
        j["status"] == "failed"
        and "smtp_refused" in j["status_detail"]
        and "hr@x.vn" not in j["status_detail"]
    )
    Fake.result = {}
    assert (await admin.post(f"{D}/{did}/send")).json()["status"] == "sent"

    async with get_sessionmaker()() as st:  # period + group is unique: drop the sent one first
        await st.execute(delete(AttendanceDraft))
        await st.commit()
    did = await _draft()
    Fake.result = TimeoutError()
    j = (await admin.post(f"{D}/{did}/send")).json()
    assert (
        j["status"] == "unknown"
        and "Đánh dấu đã gửi" in j["status_detail"]
        and "Hộp thư đến" in j["status_detail"]
    )
    assert (await admin.post(f"{D}/{did}/send")).status_code == 409
    m = await admin.post(f"{D}/{did}/mark-sent")
    assert m.status_code == 200 and m.json()["status"] == "sent" and m.json()["sent_via"] == "manual"
    assert (await admin.post(f"{D}/{did}/mark-sent")).status_code == 409


async def test_send_refusals(admin, env) -> None:  # type: ignore[no-untyped-def]
    did = await _draft()
    await _group(admin, env, to=[])
    r = await admin.post(f"{D}/{did}/send")
    assert r.status_code == 400 and r.json()["error"]["code"] == "no_recipients"
    async with get_sessionmaker()() as st:  # its group is no longer configured
        await st.execute(update(AttendanceDraft).values(group_id="b" * 32))
        await st.commit()
    r = await admin.post(f"{D}/{did}/send")
    assert r.status_code == 409 and r.json()["error"]["code"] == "group_deleted"
    assert (await _row(did)).status == "draft" and Fake.sent == []


async def test_eml_and_mark_sent(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    assert (await admin.post(f"{D}/{did}/mark-sent")).status_code == 409  # not downloaded yet
    r = await admin.post(f"{D}/{did}/eml")
    assert r.status_code == 200 and r.headers["content-type"].startswith("message/rfc822")
    assert "ChamCong_alpha_2026-11.eml" in r.headers["content-disposition"]
    msg = email.message_from_bytes(r.content, policy=policy.default)
    assert msg["X-Unsent"] == "1" and msg["From"] is None
    assert msg["To"] == "hr@x.vn" and msg["Cc"] == "cc@x.vn" and "Nội dung" in msg.get_body().get_content()
    (att,) = list(msg.iter_attachments())
    assert att.get_payload(decode=True) == DATA
    row = await _row(did)
    assert row.downloaded_at and row.downloaded_by == ME and row.status == "draft"
    m = await admin.post(f"{D}/{did}/mark-sent")
    assert m.status_code == 200 and m.json()["sent_via"] == "eml"
    assert (await admin.post(f"{D}/{did}/eml")).status_code == 409  # sent
    async with get_sessionmaker()() as s:
        acts = set(await s.scalars(select(AuditLog.action).where(AuditLog.target_id == did)))
    assert {"lifecycle.attendance_mail_downloaded", "lifecycle.attendance_mail_marked_sent"} <= acts


async def test_no_shared_smtp_profile(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    await _reset_smtp()
    r = await admin.post(f"{D}/{did}/send")
    assert r.status_code == 400 and r.json()["error"]["code"] == "no_smtp_profile"
    assert (await _row(did)).status == "draft" and Fake.sent == []
    assert (await admin.get(S)).json()["smtp_configured"] is False


async def test_smtp_configured_visible_to_manager(admin, client, env) -> None:  # type: ignore[no-untyped-def]
    await _user(admin, "manager", "att-mail-manager@test.local")
    await client.login("att-mail-manager@test.local")
    r = await client.get(S)
    assert r.status_code == 200 and r.json()["smtp_configured"] is True


async def test_viewer_forbidden(admin, client, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    await client.login("att-mail-viewer@test.local")
    for p in ("send", "eml", "mark-sent"):
        assert (await client.post(f"{D}/{did}/{p}")).status_code == 403


async def test_stale_sending_becomes_unknown(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    fresh = await _draft(status="sending")
    r = await admin.get(D, params={"period": "11/2026"})
    assert r.json()[0]["status"] == "sending"  # just claimed: still in flight
    async with get_sessionmaker()() as s:
        await s.execute(update(AttendanceDraft).values(updated_at=datetime.now(UTC) - timedelta(minutes=11)))
        await s.commit()
    j = (await admin.get(D, params={"period": "11/2026"})).json()[0]
    assert j["status"] == "unknown" and "Đánh dấu đã gửi" in j["status_detail"] and j["id"] == fresh
    async with get_sessionmaker()() as s:
        rows = (await s.scalars(select(AuditLog).where(AuditLog.target_id == fresh))).all()
    assert any(a.action == "lifecycle.attendance_mail_sent" and a.result == "failure" for a in rows)
    m = await admin.post(f"{D}/{fresh}/mark-sent")
    assert m.status_code == 200 and m.json()["sent_via"] == "manual"


async def test_unsent_draft_shows_current_recipients(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env, to=["new@x.vn"], cc=[])
    await _draft()  # stored with old@x.vn
    j = (await admin.get(D, params={"period": "11/2026"})).json()[0]
    assert j["to"] == ["new@x.vn"] and j["cc"] == []
    async with get_sessionmaker()() as s:
        await s.execute(update(AttendanceDraft).values(status="sent"))
        await s.commit()
    assert (await admin.get(D, params={"period": "11/2026"})).json()[0]["to"] == ["old@x.vn"]


async def test_sender_without_email_blocked(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    async with get_sessionmaker()() as s:
        await s.execute(update(User).where(User.upn == ME).values(email="bad address"))
        await s.commit()
    try:
        r = await admin.post(f"{D}/{did}/send")
        assert r.status_code == 400 and r.json()["error"]["code"] == "sender_no_email"
        assert (await _row(did)).status == "draft" and Fake.sent == []  # nothing claimed
    finally:
        async with get_sessionmaker()() as s:
            await s.execute(update(User).where(User.upn == ME).values(email=ME))
            await s.commit()


async def test_settings_old_profile_field_ignored_and_eml_no_recipients(admin, env) -> None:  # type: ignore[no-untyped-def]
    r = await admin.put(S, json={"smtp_profile_id": str(uuid.uuid4())})
    assert r.status_code == 200, r.text  # deprecated field: accepted, ignored
    await _group(admin, env, to=[])
    did = await _draft()
    r = await admin.post(f"{D}/{did}/eml")
    assert r.status_code == 400 and r.json()["error"]["code"] == "no_recipients"


async def test_mark_sent_deleted_group_returns_full_item(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft(status="unknown")
    await admin.put(S, json={})  # group removed from the configuration
    j = (await admin.post(f"{D}/{did}/mark-sent")).json()
    assert j["status"] == "sent" and j["group_name"] == "Alpha" and j["sent_via"] == "manual" and j["to"]


async def test_resend_unknown_needs_confirmation(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft(status="unknown")
    assert (await admin.post(f"{D}/{did}/send")).status_code == 409
    assert (await admin.post(f"{D}/{did}/send", json={"confirm_resend": False})).status_code == 409
    r = await admin.post(f"{D}/{did}/send", json={"confirm_resend": True})
    assert r.status_code == 200 and r.json()["status"] == "sent" and len(Fake.sent) == 1
    async with get_sessionmaker()() as s:
        row = await s.scalar(
            select(AuditLog).where(
                AuditLog.target_id == did, AuditLog.action == "lifecycle.attendance_mail_sending"
            )
        )
    assert row is not None and row.after == {"resend": True}


async def test_all_to_rejected_is_failed_and_resendable(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    did = await _draft()
    Fake.result = {"hr@x.vn": (550, b"no")}  # To refused, Cc accepted
    j = (await admin.post(f"{D}/{did}/send")).json()
    assert (
        j["status"] == "failed"
        and j["rejected"] == ["hr@x.vn"]
        and "mọi người nhận chính" in j["status_detail"]
    )
    Fake.result = {}
    assert (await admin.post(f"{D}/{did}/send")).json()["status"] == "sent"


async def test_settings_put_known_group_ids(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    other = {"id": "b" * 32, "name": "Beta", "biostar_groups": ["Beta"], "to": ["b@x.vn"], "cc": []}
    mine = {"id": G1, "name": "Alpha", "biostar_groups": ["Alpha"], "to": ["hr@x.vn"], "cc": []}
    assert (await admin.put(S, json={"groups": [mine, other]})).status_code == 200  # someone else added Beta
    r = await admin.put(S, json={"groups": [mine], "known_group_ids": [G1]})  # stale client
    assert r.status_code == 409 and r.json()["error"]["code"] == "settings_changed"
    ids = {g["id"] for g in (await admin.get(S)).json()["groups"]}
    assert ids == {G1, "b" * 32}
    ok = await admin.put(S, json={"groups": [mine], "known_group_ids": [G1, "b" * 32]})  # deliberate removal
    assert ok.status_code == 200 and [g["id"] for g in ok.json()["groups"]] == [G1]


async def test_export_only_user_sees_counts_not_addresses(admin, client, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env)
    await _draft(rejected=["x@x.vn"])
    roles = {x["code"]: x["id"] for x in (await admin.get("/api/core/roles")).json()}
    upn = "att-mail-op@test.local"
    if upn not in {u["upn"] for u in (await admin.get("/api/core/users")).json()}:
        r = await admin.post(
            "/api/core/users", json={"upn": upn, "display_name": upn, "role_ids": [roles["operator"]]}
        )
        assert r.status_code == 201, r.text
    await client.login(upn)
    r = await client.get(D, params={"period": "11/2026"})
    assert r.status_code == 200, r.text
    j = r.json()[0]
    assert j["to_count"] == 1 and j["cc_count"] == 1 and j["body"] is None
    assert not {"to", "cc", "subject", "rejected"} & j.keys()
    assert {"to", "cc", "subject", "rejected"} <= (await admin.get(D, params={"period": "11/2026"})).json()[
        0
    ].keys()


async def test_unknown_draft_shows_current_recipients(admin, env) -> None:  # type: ignore[no-untyped-def]
    await _group(admin, env, to=["new@x.vn"], cc=[])
    await _draft(status="unknown")
    assert (await admin.get(D, params={"period": "11/2026"})).json()[0]["to"] == ["new@x.vn"]
