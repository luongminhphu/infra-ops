"""Urgent alert mail: fake SMTP transport and a fake alert source, never a real socket."""

from __future__ import annotations

import smtplib
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, update

from app.core.auth.models import User
from app.core.connectors import smtp
from app.core.db import get_sessionmaker
from app.core.modules.manifest import AlertSource
from app.core.modules.registry import get_registry
from app.core.notifications import alerts
from app.core.notifications.models import NotificationSent
from app.core.permissions import AUDIT_VIEW
from tests.conftest import ApiClient
from tests.test_notifications import OP, Crash, FakeSMTP, at, setup_env
from tests.test_workload import _user

MGR, MGR2 = "alert-mgr@test.local", "alert-mgr2@test.local"
NOW = at(10, 0)


def registry(found: list[dict[str, Any]]) -> Any:
    """A registry with a broken alert source and one serving ``found``; permissions stay real."""

    async def load(session: Any, now: Any) -> list[dict[str, Any]]:
        return list(found)

    async def broken(session: Any, now: Any) -> list[dict[str, Any]]:
        raise RuntimeError("source down")

    real = get_registry()
    sources = [
        AlertSource("t.broken", "Hỏng", AUDIT_VIEW, broken),
        AlertSource("t.urgent", "Việc gấp", AUDIT_VIEW, load),
    ]
    fake = SimpleNamespace(
        modules=[SimpleNamespace(alerts=sources)],
        permissions=real.permissions,
        has_permission=real.has_permission,
    )
    return lambda: fake


@pytest.fixture
def mail(monkeypatch):  # type: ignore[no-untyped-def]
    FakeSMTP.sent, FakeSMTP.calls = [], []
    monkeypatch.setattr(smtp, "smtp_factory", FakeSMTP)
    return FakeSMTP


@pytest.fixture
def items(monkeypatch):  # type: ignore[no-untyped-def]
    found: list[dict[str, Any]] = []
    monkeypatch.setattr(alerts, "get_registry", registry(found))
    return found


def alert(key: str, title: str = "Khoá <b>trễ</b>") -> dict[str, Any]:
    return {"key": key, "title": title, "detail": "d", "due": "2026-12-01", "href": "/me/work"}


async def setup(admin: ApiClient, *, managers: tuple[str, ...] = (MGR,), **kw: Any) -> None:
    await setup_env(admin, **kw)  # also leaves OP (operator, no audit.view) with an e-mail
    for upn in managers:
        await _user(admin, "manager", upn)
    async with get_sessionmaker()() as s:
        await s.execute(update(User).where(User.upn != OP).values(email=None))
        for upn in managers:
            await s.execute(update(User).where(User.upn == upn).values(email=upn, is_active=True))
        await s.commit()


async def run_at(minutes: int = 0) -> dict[str, Any]:
    async with get_sessionmaker()() as s:
        out = await alerts.run(s, NOW + timedelta(minutes=minutes))
        await s.commit()
        return out


async def rows() -> list[tuple[str, str | None]]:
    async with get_sessionmaker()() as s:
        found = await s.scalars(select(NotificationSent).where(NotificationSent.channel == "alert"))
        return [(r.status, r.error_code) for r in found.all()]


async def test_once_per_key_to_permission_holders_only(admin, mail, items) -> None:  # type: ignore[no-untyped-def]
    await setup(admin)
    assert await run_at() == {"items": 0, "source_errors": ["t.broken"]} and mail.calls == []
    items.append(alert("a"))
    assert await run_at() == {
        "items": 1, "source_errors": ["t.broken"], "recipients": 1, "sent": 1, "failed": 0,
    }  # fmt: skip
    assert (await run_at(60))["sent"] == 0
    assert [m["To"] for m in mail.sent] == [MGR]  # the operator has an e-mail but not the permission
    msg = mail.sent[0]
    assert msg["Subject"] == "infra-ops – Khẩn: Việc gấp" and msg["Auto-Submitted"] == "auto-generated"
    plain, body = msg.get_body(("plain",)).get_content(), msg.get_body(("html",)).get_content()
    assert "&lt;b&gt;trễ&lt;/b&gt;" in body and "<b>trễ" not in body
    assert "01/12/2026" in plain and "https://ops.test/me/work" in body and alerts.FOOTER in plain
    items.append(alert("b", "Việc mới"))
    assert (await run_at(65))["sent"] == 1
    new = mail.sent[1].get_body(("plain",)).get_content()
    assert "Việc mới" in new and "trễ" not in new


async def test_no_email_inactive_and_switch_off(admin, mail, items) -> None:  # type: ignore[no-untyped-def]
    await setup(admin, enabled=False)
    items.append(alert("a"))
    assert await run_at() == {"enabled": False}
    await setup(admin)
    for values in ({"email": ""}, {"email": MGR, "is_active": False}):
        async with get_sessionmaker()() as s:
            await s.execute(update(User).where(User.upn == MGR).values(**values))
            await s.commit()
        assert (await run_at())["recipients"] == 0
    assert mail.sent == [] and await rows() == []


async def test_no_smtp_claims_nothing(admin, mail, items) -> None:  # type: ignore[no-untyped-def]
    await setup(admin, smtp_on=False)
    items.append(alert("a"))
    assert await run_at() == {"items": 1, "source_errors": ["t.broken"], "error": "no_smtp"}
    assert await rows() == []


async def test_aborted_waits_30_minutes(admin, mail, items, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    await setup(admin, managers=(MGR, MGR2))
    items.append(alert("a"))

    def deny(self: Any, user: str, password: str) -> None:
        raise smtplib.SMTPAuthenticationError(535, b"bad")

    monkeypatch.setattr(FakeSMTP, "login", deny)
    assert (await run_at())["aborted"] == "smtp_auth"
    assert await rows() == [("aborted", "smtp_auth")]  # stopped before the second person
    monkeypatch.undo()
    monkeypatch.setattr(smtp, "smtp_factory", FakeSMTP)
    monkeypatch.setattr(alerts, "get_registry", registry(items))
    assert (await run_at(29))["sent"] == 1  # only the person never tried
    assert (await run_at(30))["sent"] == 1
    assert len({m["To"] for m in mail.sent}) == 2


async def test_pending_is_retried_exactly_once(admin, mail, items, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    await setup(admin)
    items.append(alert("a"))
    calls: list[int] = []

    async def boom(*a: Any, **k: Any) -> None:
        calls.append(1)
        raise Crash

    monkeypatch.setattr(smtp, "send_mail", boom)
    with pytest.raises(Crash):
        await run_at()
    assert (await run_at(29))["sent"] == 0 and len(calls) == 1
    with pytest.raises(Crash):
        await run_at(30)
    assert await rows() == [("pending", "retried")]
    assert (await run_at(120))["sent"] == 0 and len(calls) == 2


async def test_refused_is_final(admin, mail, items, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    await setup(admin)
    items.append(alert("a"))

    def refuse(self: Any, msg: Any) -> None:
        raise smtplib.SMTPRecipientsRefused({MGR: (550, b"no")})

    monkeypatch.setattr(FakeSMTP, "send_message", refuse)
    assert (await run_at())["failed"] == 1
    assert (await run_at(120))["failed"] == 0 and await rows() == [("failed", "smtp_refused")]


async def test_one_mail_per_person_capped_at_20_lines(admin, mail, items) -> None:  # type: ignore[no-untyped-def]
    await setup(admin)
    items.extend(alert(f"k{n}" + "x" * 300, f"Việc {n:02d}") for n in range(23))
    assert (await run_at())["sent"] == 1
    plain = mail.sent[0].get_body(("plain",)).get_content()
    assert plain.count("- Việc ") == 20 and "và 3 việc khác" in plain
    assert len(await rows()) == 23 and (await run_at(60))["sent"] == 0


async def test_broken_source_shows_the_task_as_failed_after_mailing(admin, mail, items) -> None:  # type: ignore[no-untyped-def]
    from app.core.core_manifest import _alerts_run

    await setup(admin)
    items.append(alert("a"))
    async with get_sessionmaker()() as s:
        with pytest.raises(RuntimeError, match=r"t\.broken"):
            await _alerts_run(s)
    assert len(mail.sent) == 1


async def test_task_is_declared() -> None:
    from app.core.core_manifest import CORE_MANIFEST

    task = next(t for t in CORE_MANIFEST.scheduled_tasks if t.key == "core.alerts")
    assert task.interval_seconds == 300
