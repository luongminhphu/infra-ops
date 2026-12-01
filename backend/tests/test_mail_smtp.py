"""Shared SMTP configuration API (Phase 83): fake smtplib, never a socket."""

from __future__ import annotations

import smtplib
from typing import Any, ClassVar

import httpx
import pytest
from sqlalchemy import delete, select, update

from app.core.audit.models import AuditLog
from app.core.connections.models import ConnectionProfile
from app.core.connections.service import build_context
from app.core.connectors import smtp
from app.core.connectors.base import Purpose
from app.core.db import get_sessionmaker
from tests.conftest import ApiClient

PW = "S3cret-pw-Zq91"
URL = "/api/core/mail/smtp"
BODY: dict[str, Any] = {
    "host": "smtp.corp.test",
    "port": 587,
    "security": "starttls",
    "verify_tls": True,
    "username": "relay",
    "password": PW,
    "from_address": "ops@corp.test",
    "from_name": "Phòng Hạ tầng",
}


class Fake:
    calls: ClassVar[list[str]] = []
    logins: ClassVar[list[tuple[str, str]]] = []
    sent: ClassVar[list[Any]] = []
    fail_login: ClassVar[bool] = False

    def __init__(self, host: str, port: int, timeout: float = 0, context: Any = None) -> None:
        Fake.calls.append("connect")

    def ehlo(self) -> None: ...
    def noop(self) -> None: ...
    def quit(self) -> None: ...
    def close(self) -> None: ...
    def starttls(self, context: Any = None) -> None: ...

    def login(self, user: str, password: str) -> None:
        Fake.logins.append((user, password))
        if Fake.fail_login or password != PW:
            raise smtplib.SMTPAuthenticationError(535, b"nope")

    def send_message(self, msg: Any) -> dict[str, Any]:
        Fake.sent.append(msg)
        return {}


@pytest.fixture(autouse=True)
async def fake(monkeypatch):  # type: ignore[no-untyped-def]
    Fake.calls, Fake.logins, Fake.sent, Fake.fail_login = [], [], [], False
    monkeypatch.setattr(smtp, "smtp_factory", Fake)
    monkeypatch.setattr(smtp, "smtp_ssl_factory", Fake)
    async with get_sessionmaker()() as s:  # the shared profile is global: start from none
        await s.execute(delete(ConnectionProfile).where(ConnectionProfile.system_type == "smtp"))
        await s.commit()


async def _profile() -> ConnectionProfile:
    async with get_sessionmaker()() as s:
        return (
            await s.scalars(select(ConnectionProfile).where(ConnectionProfile.system_type == "smtp"))
        ).one()


async def _put(admin: ApiClient, **kw: Any) -> httpx.Response:
    return await admin.put(URL, json={**BODY, **kw})


async def test_get_empty_then_put_creates(admin) -> None:  # type: ignore[no-untyped-def]
    g = (await admin.get(URL)).json()
    assert g["configured"] is False and g["port"] == 587 and g["security"] == "starttls"
    assert g["verify_tls"] is True and g["has_password"] is False

    r = await _put(admin)
    assert r.status_code == 200, r.text
    assert PW not in r.text
    out = r.json()
    assert out["configured"] and out["has_password"] and out["username"] == "relay"
    assert (
        out["from_name"] == "Phòng Hạ tầng" and out["profile_name"] == "SMTP" and out["environment"] == "prod"
    )
    assert PW not in (await admin.get(URL)).text
    p = await _profile()
    assert p.base_url == "https://smtp.corp.test" and p.enabled
    ctx = build_context(p, Purpose.WRITE, 5)
    assert ctx.credential("password") == PW
    async with get_sessionmaker()() as s:
        actions = set(await s.scalars(select(AuditLog.action)))
        assert "connection.created" in actions
        assert PW not in str((await s.scalars(select(AuditLog.after))).all())


async def test_blank_password_keeps_and_move_clears(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    r = await _put(admin, password="", from_name="Khác")
    assert r.json()["has_password"] and r.json()["credentials_cleared"] is False
    assert (await _profile()).version == 2

    r = await _put(admin, password="", host="other.corp.test")
    assert r.json()["has_password"] is False and r.json()["credentials_cleared"] is True
    assert r.json()["username"] == "relay"  # username survives, password does not
    assert (await _profile()).base_url == "https://other.corp.test"

    await _put(admin, host="other.corp.test")  # new password again
    r = await _put(admin, host="other.corp.test", password="", username="someone")
    assert r.json()["credentials_cleared"] is True and r.json()["has_password"] is False
    async with get_sessionmaker()() as s:
        assert "connection.credentials_cleared" in set(await s.scalars(select(AuditLog.action)))


async def test_clear_password(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    r = await _put(admin, password="", clear_password=True)
    assert r.status_code == 200
    assert r.json()["has_password"] is False and r.json()["username"] == "relay"


@pytest.mark.parametrize(
    "bad",
    [
        {"host": "bad host!"},
        {"port": 0},
        {"from_address": "nope"},
        {"from_name": "a\nBcc: x@y.z"},
        {"username": "a\nb"},
    ],
)
async def test_validation(admin, bad) -> None:  # type: ignore[no-untyped-def]
    r = await _put(admin, **bad)
    assert 400 <= r.status_code < 500 and PW not in r.text


async def test_none_with_username_rejected(admin) -> None:  # type: ignore[no-untyped-def]
    r = await _put(admin, security="none")
    assert r.status_code == 400 and r.json()["error"]["code"] == "smtp_insecure_auth"
    assert (await _put(admin, security="none", username="", password="")).status_code == 200


async def test_check_uses_saved_password_only_for_same_target(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    r = await admin.post(f"{URL}/check", json={**BODY, "password": ""})
    assert r.json()["ok"] is True and Fake.logins == [("relay", PW)]
    assert PW not in r.text

    Fake.calls.clear()
    r = await admin.post(f"{URL}/check", json={**BODY, "password": "", "host": "evil.test"})
    assert r.json()["ok"] is False and Fake.calls == []  # no network
    assert r.json()["steps"][0]["key"] == "auth"

    r = await admin.post(f"{URL}/check", json={**BODY, "password": "", "verify_tls": False})
    assert r.json()["ok"] is False and Fake.calls == []

    r = await admin.post(f"{URL}/check", json={**BODY, "password": "", "HOST": "x", "host": "SMTP.corp.test"})
    assert r.json()["ok"] is True  # host compared case-insensitively

    Fake.calls.clear()
    r = await admin.post(f"{URL}/check", json={**BODY, "password": "", "clear_password": True})
    assert r.json()["ok"] is False and Fake.calls == []

    async with get_sessionmaker()() as s:
        rows = (await s.scalars(select(AuditLog).where(AuditLog.action == "mail.smtp_checked"))).all()
        assert len(rows) == 5 and {r.result for r in rows} == {"success", "failure"}
        assert PW not in str([(r.message, r.target_label, r.before, r.after) for r in rows])


async def test_check_unsaved_leaves_profile_untouched(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    v = (await _profile()).version
    r = await admin.post(f"{URL}/check", json={**BODY, "host": "new.corp.test"})  # explicit password
    assert r.json()["ok"] is True and Fake.logins[-1] == ("relay", PW)
    assert (await _profile()).version == v


async def test_send_test_mail(admin) -> None:  # type: ignore[no-untyped-def]
    r = await admin.post(f"{URL}/test", json={"to": "me@corp.test"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "smtp_not_configured"
    await _put(admin)
    r = await admin.post(f"{URL}/test", json={"to": "me@corp.test"})
    assert r.status_code == 200, r.text
    assert Fake.sent[0]["Auto-Submitted"] == "auto-generated" and Fake.sent[0]["To"] == "me@corp.test"
    Fake.fail_login = True
    r = await admin.post(f"{URL}/test", json={"to": "me@corp.test"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "smtp_auth"
    async with get_sessionmaker()() as s:
        rows = (await s.scalars(select(AuditLog.result).where(AuditLog.action == "mail.smtp_test"))).all()
        assert sorted(rows) == ["failure", "success"]


async def test_requires_connections_manage(admin, app) -> None:  # type: ignore[no-untyped-def]
    roles = {x["code"]: x["id"] for x in (await admin.get("/api/core/roles")).json()}
    upn = "smtp-viewer@test.local"
    if upn not in {u["upn"] for u in (await admin.get("/api/core/users")).json()}:
        r = await admin.post(
            "/api/core/users", json={"upn": upn, "display_name": upn, "role_ids": [roles["viewer"]]}
        )
        assert r.status_code == 201, r.text
    async with ApiClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        await c.login(upn)
        assert (await c.get(URL)).status_code == 403
        assert (await c.put(URL, json=BODY)).status_code == 403
        assert (await c.post(f"{URL}/check", json=BODY)).status_code == 403
        assert (await c.post(f"{URL}/test", json={"to": "a@b.c"})).status_code == 403


async def test_patch_legacy_profile_without_verify_tls_keeps_credential(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    p = await _profile()
    legacy = {k: v for k, v in p.config.items() if k not in ("verify_tls", "from_name")}
    async with get_sessionmaker()() as s:
        await s.execute(update(ConnectionProfile).where(ConnectionProfile.id == p.id).values(config=legacy))
        await s.commit()
    r = await admin.patch(
        f"/api/core/connections/{p.id}", json={"version": p.version, "notes": "x", "config": legacy}
    )
    assert r.status_code == 200, r.text
    assert r.json()["credentials_cleared"] is False and r.json()["credentials"]["write"] is not None
    # Really moving the host still drops the credential.
    r = await admin.patch(
        f"/api/core/connections/{p.id}",
        json={"version": r.json()["version"], "config": {**legacy, "host": "elsewhere.test"}},
    )
    assert r.json()["credentials_cleared"] is True and r.json()["credentials"]["write"] is None


async def test_moved_host_drops_read_credential_even_with_new_password(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    pid = str((await _profile()).id)
    r = await admin.put(
        f"/api/core/connections/{pid}/credentials/read",
        json={
            "auth_type": "smtp_login",
            "public": {"username": "ro"},
            "secrets": {"password": "old-read-pw"},
        },
    )
    assert r.status_code == 200, r.text
    r = await _put(admin, host="new.corp.test", password="Brand-new-pw-77")
    assert r.status_code == 200 and r.json()["credentials_cleared"] is False and r.json()["has_password"]
    p = await _profile()
    assert [c.purpose for c in p.credentials] == ["write"]
    assert build_context(p, Purpose.WRITE, 5).credential("password") == "Brand-new-pw-77"


async def test_password_change_audited_once_without_secret(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    v = (await _profile()).version
    cred_rows = select(AuditLog).where(AuditLog.action.like("connection.credential%"))
    async with get_sessionmaker()() as s:
        n = len((await s.scalars(cred_rows)).all())
    await _put(admin, password="Another-pw-4242")
    async with get_sessionmaker()() as s:
        rows = (await s.scalars(cred_rows.order_by(AuditLog.id))).all()[n:]
        assert [r.action for r in rows] == ["connection.credential_rotated"]
        assert "Another-pw-4242" not in str([(r.before, r.after, r.message) for r in rows])
    assert (await _profile()).version == v + 1


async def test_undecryptable_password(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    p = await _profile()
    async with get_sessionmaker()() as s:
        from app.core.connections.models import Credential

        await s.execute(
            update(Credential)
            .where(Credential.profile_id == p.id)
            .values(ciphertext=bytes(b ^ 1 for b in p.credentials[0].ciphertext))
        )
        await s.commit()
    g = await admin.get(URL)
    assert g.status_code == 200 and g.json()["username"] == "relay" and g.json()["has_password"] is False
    r = await _put(admin, password="")
    assert r.status_code == 400 and r.json()["error"]["code"] == "decrypt_failed"
    r = await admin.post(f"{URL}/check", json={**BODY, "password": ""})
    assert r.status_code == 200 and r.json()["ok"] is False
    # Sending goes through build_context: a clean AppError, never a 500.
    r = await admin.post(f"{URL}/test", json={"to": "a@corp.test"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "decrypt_failed"
    r = await _put(admin)
    assert r.status_code == 200 and r.json()["has_password"] is True


async def _corrupt() -> None:
    from app.core.connections.models import Credential

    p = await _profile()
    async with get_sessionmaker()() as s:
        await s.execute(
            update(Credential)
            .where(Credential.profile_id == p.id)
            .values(ciphertext=bytes(b ^ 1 for b in p.credentials[0].ciphertext))
        )
        await s.commit()


async def test_undecryptable_anonymous_relay_can_be_saved(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin, username="", password="")
    await _corrupt()
    r = await _put(admin, username="", password="", from_name="Mới")
    assert r.status_code == 200, r.text
    r = await admin.post(f"{URL}/test", json={"to": "a@corp.test"})
    assert r.status_code == 200 and len(Fake.sent) == 1 and Fake.logins == []


async def test_legacy_upper_case_host_keeps_password(admin) -> None:  # type: ignore[no-untyped-def]
    await _put(admin)
    p = await _profile()
    async with get_sessionmaker()() as s:
        await s.execute(
            update(ConnectionProfile)
            .where(ConnectionProfile.id == p.id)
            .values(config={**p.config, "host": "SMTP.Corp.Test"})
        )
        await s.commit()
    r = await _put(admin, password="", version=None)
    assert (
        r.status_code == 200 and r.json()["credentials_cleared"] is False and r.json()["has_password"] is True
    )


async def test_version_host_case_and_conflicts(admin) -> None:  # type: ignore[no-untyped-def]
    assert (await admin.get(URL)).json()["version"] is None
    r = await _put(admin, host="SMTP.Corp.Test")
    assert r.json()["host"] == "smtp.corp.test" and r.json()["version"] == 1
    r = await _put(admin, version=99)
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_version"
    assert (await _put(admin, version=1, from_name="x")).status_code == 200
    r = await _put(admin, clear_password=True)
    assert r.status_code == 400 and r.json()["error"]["code"] == "smtp_password_conflict"
    assert 400 <= (await _put(admin, host="smtp.x\n")).status_code < 500
