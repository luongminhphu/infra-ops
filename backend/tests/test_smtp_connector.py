from __future__ import annotations

import email
import ssl
from email.policy import default
from typing import Any, ClassVar

import pytest
from pydantic import ValidationError

from app.core.connectors import smtp
from app.core.connectors.base import ConnectionContext, Purpose


class Fake:
    contexts: ClassVar[list[ssl.SSLContext]] = []
    sent: ClassVar[list[Any]] = []

    def __init__(self, host: str, port: int, timeout: float = 0, context: Any = None) -> None:
        if context is not None:
            Fake.contexts.append(context)

    def ehlo(self) -> None: ...
    def noop(self) -> None: ...
    def quit(self) -> None: ...
    def close(self) -> None: ...

    def starttls(self, context: Any = None) -> None:
        Fake.contexts.append(context)

    def send_message(self, msg: Any) -> dict[str, Any]:
        Fake.sent.append(msg)
        return {}


@pytest.fixture(autouse=True)
def fake(monkeypatch):  # type: ignore[no-untyped-def]
    Fake.contexts, Fake.sent = [], []
    monkeypatch.setattr(smtp, "smtp_factory", Fake)
    monkeypatch.setattr(smtp, "smtp_ssl_factory", Fake)


def ctx(mode: str = "starttls", **kw: Any) -> ConnectionContext:
    cfg = smtp.SmtpConfig(host="smtp.test", tls_mode=mode, from_address="ops@corp.test", **kw)  # type: ignore[arg-type]
    return ConnectionContext("https://smtp.test", cfg, Purpose.WRITE, "smtp_login", {}, {})


@pytest.mark.parametrize("mode", ["starttls", "ssl"])
@pytest.mark.parametrize("verify", [True, False])
async def test_verify_tls_context(mode: str, verify: bool) -> None:
    await smtp.send_mail(ctx(mode, verify_tls=verify), to="x@y.z", subject="s", text="t")
    probe_ctx = ctx(mode, verify_tls=verify)
    await smtp.SmtpConnector().test_connection(probe_ctx)
    assert len(Fake.contexts) == 2  # one per send + one per probe
    for c in Fake.contexts:
        assert c.check_hostname is verify
        assert c.verify_mode == (ssl.CERT_REQUIRED if verify else ssl.CERT_NONE)


async def test_headers_and_vietnamese_from_name() -> None:
    await smtp.send_mail(ctx(from_name="Phòng Hạ tầng"), to="x@y.z", subject="s", text="t")
    m = email.message_from_bytes(Fake.sent[0].as_bytes(), policy=default)
    assert m["From"].addresses[0].display_name == "Phòng Hạ tầng"
    assert m["From"].addresses[0].addr_spec == "ops@corp.test"
    assert m["Date"] and m["Message-ID"].endswith("@corp.test>")
    assert m["Auto-Submitted"] is None


async def test_auto_submitted_only_when_auto() -> None:
    await smtp.send_mail(ctx(), to="x@y.z", subject="s", text="t", auto=True)
    assert Fake.sent[0]["Auto-Submitted"] == "auto-generated"
    assert Fake.sent[0]["From"] == "ops@corp.test"


def test_from_name_rejects_line_break() -> None:
    with pytest.raises(ValidationError):
        smtp.SmtpConfig(host="h", from_address="a@b.c", from_name="x\nBcc: evil@y.z")
