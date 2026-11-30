from __future__ import annotations

import smtplib
from typing import Any, ClassVar

import pytest

from app.core.connectors import smtp
from app.core.connectors.base import ConnectionContext, Purpose

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class Fake:
    sent: ClassVar[list[Any]] = []
    result: ClassVar[Any] = {}

    def __init__(self, host: str, port: int, timeout: float = 0) -> None: ...
    def ehlo(self) -> None: ...
    def starttls(self, context: Any = None) -> None: ...
    def quit(self) -> None: ...
    def close(self) -> None: ...

    def send_message(self, msg: Any) -> Any:
        if isinstance(Fake.result, Exception):
            raise Fake.result
        Fake.sent.append(msg)
        return Fake.result


@pytest.fixture(autouse=True)
def fake(monkeypatch):  # type: ignore[no-untyped-def]
    Fake.sent, Fake.result = [], {}
    monkeypatch.setattr(smtp, "smtp_factory", Fake)


def ctx() -> ConnectionContext:
    cfg = smtp.SmtpConfig(host="smtp.test", port=25, tls_mode="none", from_address="ops@test")
    return ConnectionContext("https://smtp.test", cfg, Purpose.WRITE, "smtp_login", {}, {})


async def test_attachment_cc_reply_to_and_list_to() -> None:
    refused = await smtp.send_mail(
        ctx(),
        to=["a@x", "b@x"],
        subject="s",
        text="t",
        cc=["c@x"],
        reply_to="me@x",
        attachments=[("Chấm công tháng 11.xlsx", b"PK\x03\x04", XLSX)],
    )
    assert refused == []
    msg = Fake.sent[0]
    assert msg["To"] == "a@x, b@x" and msg["Cc"] == "c@x" and msg["Reply-To"] == "me@x"
    (att,) = list(msg.iter_attachments())
    assert att.get_filename() == "Chấm công tháng 11.xlsx"
    assert att.get_content_type() == XLSX and att.get_payload(decode=True) == b"PK\x03\x04"
    assert msg.get_body(("html",)) is None  # html omitted -> text only


async def test_partial_refusal_returns_addresses() -> None:
    Fake.result = {"x@y": (550, b"no")}
    assert await smtp.send_mail(ctx(), to=["a@x", "x@y"], subject="s", text="t") == ["x@y"]


async def test_all_refused_is_smtp_refused() -> None:
    Fake.result = smtplib.SMTPRecipientsRefused({"x@y": (550, b"no")})
    with pytest.raises(smtp.SmtpError) as exc:
        await smtp.send_mail(ctx(), to="x@y", subject="s", text="t")
    assert exc.value.code == "smtp_refused"


@pytest.mark.parametrize("field", ["to", "cc", "reply_to", "subject"])
async def test_crlf_is_invalid(field: str) -> None:
    kw: dict[str, Any] = {"to": ["a@x"], "subject": "s", "text": "t", "cc": [], "reply_to": None}
    kw[field] = "a\r\nBcc: z@z" if field in ("subject", "reply_to") else ["a@x\nBcc: z@z"]
    with pytest.raises(smtp.SmtpError) as exc:
        await smtp.send_mail(ctx(), **kw)
    assert exc.value.code == "smtp_invalid_message" and Fake.sent == []
