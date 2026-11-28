"""Dry-run write guards for Active Directory (ldap3) and Exchange (pypsrp): fakes only, no network."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, ClassVar

import pytest
from ldap3 import MODIFY_ADD, MODIFY_DELETE, Connection, Server
from ldap3.core.exceptions import LDAPConnectionIsReadOnlyError, LDAPSocketOpenError
from pydantic import BaseModel

from app.core.connectors import active_directory as ad
from app.core.connectors import dryrun
from app.core.connectors import exchange as ex
from app.core.connectors.base import ConnectionContext, Purpose

OU = "OU=Staff,DC=co,DC=local"
DN = "CN=A B,OU=Staff,DC=co,DC=local"
GRP = "CN=G,OU=Groups,DC=co,DC=local"
WRITE_OPS = ("add", "modify", "modify_dn", "delete")


def ctx(config: BaseModel, url: str, *, dry: bool) -> ConnectionContext:
    return ConnectionContext(
        base_url=url,
        config=config,
        purpose=Purpose.WRITE,
        auth_type="username_password",
        public={"username": "svc@co.local"},
        secrets={"password": "S3cr3t-Pa55!"},
        dry_run=dry,
    )


def recorder() -> dryrun.DryRunRecorder:
    return dryrun.DryRunRecorder(job_id=uuid.uuid4())


# ---------------- AD ----------------


class FakeConn:
    instances: ClassVar[list[FakeConn]] = []

    def __init__(self, server: Any, **kw: Any) -> None:
        self.kw = kw
        self.writes: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.result: dict[str, Any] = {"result": 0}
        self.response: list[Any] = []
        FakeConn.instances.append(self)

    def bind(self) -> bool:
        return True

    def unbind(self) -> None:
        pass

    def search(self, *a: Any, **kw: Any) -> bool:
        return True

    def _w(self, name: str, *a: Any, **kw: Any) -> bool:
        self.writes.append((name, a, kw))
        return True

    def add(self, *a: Any, **kw: Any) -> bool:
        return self._w("add", *a, **kw)

    def modify(self, *a: Any, **kw: Any) -> bool:
        return self._w("modify", *a, **kw)

    def modify_dn(self, *a: Any, **kw: Any) -> bool:
        return self._w("modify_dn", *a, **kw)

    def delete(self, *a: Any, **kw: Any) -> bool:
        return self._w("delete", *a, **kw)


@pytest.fixture
def fake_ldap(monkeypatch: pytest.MonkeyPatch) -> type[FakeConn]:
    FakeConn.instances = []
    monkeypatch.setattr(ad, "Connection", FakeConn)
    return FakeConn


def ad_ctx(dry: bool) -> ConnectionContext:
    return ctx(ad.AdConfig(base_dn="DC=co,DC=local"), "ldaps://dc.co.local:636", dry=dry)


async def _ad_writes(c: ad.AdClient) -> None:
    await c.add_user(OU, "A B", {"sAMAccountName": "ab", "userPassword": "x"})
    await c.set_password_random(DN)
    await c.modify(DN, {"title": "Dev", "department": None})
    await c.add_member(GRP, DN)
    await c.remove_member(GRP, DN)
    await c.move(DN, "OU=Other,DC=co,DC=local", "CN=A B (1)")
    await c._t(c._do, "delete", DN)
    c.get = _fake_get  # type: ignore[method-assign]
    await c.enable(DN)
    await c.disable(DN)


async def _fake_get(dn: str) -> dict[str, Any]:
    return {"dn": dn, "userAccountControl": 512}


async def test_ad_dry_run_records_and_never_writes(fake_ldap: type[FakeConn]) -> None:
    rec = recorder()
    with dryrun.use(rec):
        async with ad.AdClient(ad_ctx(True)) as c:
            await _ad_writes(c)
    conn = fake_ldap.instances[0]
    assert conn.kw["read_only"] is True
    assert conn.writes == []
    ops = [(e.op, e.target) for e in rec.effects]
    assert ops == [
        ("add", f"CN=A B,{OU}"),
        ("modify", DN),
        ("modify", DN),
        ("member_add", GRP),
        ("member_remove", GRP),
        ("modify_dn", DN),
        ("delete", DN),
        ("modify", DN),  # disable (enable is a no-op: already enabled)
    ]
    assert {e.system for e in rec.effects} == {"active_directory"}
    for e in rec.effects:
        json.dumps(e.payload)
        json.dumps(e.response)
    assert rec.effects[5].payload == {"new_rdn": "CN=A B (1)", "new_superior": "OU=Other,DC=co,DC=local"}
    assert rec.effects[3].payload == {"member": DN}


async def test_ad_set_password_effect_has_no_password(fake_ldap: type[FakeConn]) -> None:
    rec = recorder()
    with dryrun.use(rec):
        async with ad.AdClient(ad_ctx(True)) as c:
            await c.set_password_random(DN)
    dumped = json.dumps(rec.effects[0].payload, ensure_ascii=False)
    assert dryrun.HIDDEN in dumped and "bytes" not in dumped and "sha256" not in dumped
    assert rec.effects[0].payload == {"changes": {"unicodePwd": dryrun.HIDDEN}}


async def test_ad_outside_dry_run_writes_for_real(fake_ldap: type[FakeConn]) -> None:
    async with ad.AdClient(ad_ctx(False)) as c:
        await c.add_user(OU, "A B", {"sAMAccountName": "ab"})
        await c.add_member(GRP, DN)
        await c.move(DN, OU)
    conn = fake_ldap.instances[0]
    assert conn.kw["read_only"] is False
    assert [w[0] for w in conn.writes] == ["add", "modify", "modify_dn"]
    assert conn.writes[1][1] == (GRP, {"member": [(MODIFY_ADD, [DN])]})


async def test_ad_symmetric_guard(fake_ldap: type[FakeConn]) -> None:
    with dryrun.use(recorder()):
        async with ad.AdClient(ad_ctx(False)) as c:
            with pytest.raises(RuntimeError):
                c._do("modify", DN, {})
            with pytest.raises(RuntimeError):
                c._member_op(MODIFY_DELETE, (0,), GRP, DN)
    assert fake_ldap.instances[0].writes == []


async def test_ad_dry_run_without_recorder_fails_closed(fake_ldap: type[FakeConn]) -> None:
    async with ad.AdClient(ad_ctx(True)) as c:
        with pytest.raises(RuntimeError):
            c._do("delete", DN)
        with pytest.raises(RuntimeError):
            c._member_op(MODIFY_ADD, (0,), GRP, DN)
    assert fake_ldap.instances[0].writes == []


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.modify("CN=x,DC=a", {"title": [("MODIFY_REPLACE", ["x"])]}),
        lambda c: c.modify_dn("CN=x,DC=a", "CN=y"),
        lambda c: c.delete("CN=x,DC=a"),
    ],
)
def test_ldap3_read_only_blocks_writes(call: Any) -> None:
    # A2: the installed ldap3 refuses every write on a read_only connection (no network needed).
    conn = Connection(Server("ldaps://127.0.0.1:1", use_ssl=True), read_only=True)
    with pytest.raises(LDAPConnectionIsReadOnlyError):
        call(conn)


def test_ldap3_read_only_does_not_block_add() -> None:
    # Finding (ldap3 2.9.1): Connection.add never checks read_only, so the _do guard is the only protection
    # for "add"; read_only is defence in depth for modify/modify_dn/delete only.
    conn = Connection(Server("ldaps://127.0.0.1:1", use_ssl=True), read_only=True)
    with pytest.raises(LDAPSocketOpenError):
        conn.add("CN=x,DC=a", "user", {})


def test_ad_source_has_no_other_conn_writes() -> None:
    import inspect

    src = inspect.getsource(ad)
    assert src.count("self._conn.modify(") == 1  # only in _member_op's real branch
    assert "getattr(self._conn, op)" in src
    for name in ("self._conn.add(", "self._conn.delete(", "self._conn.modify_dn("):
        assert name not in src


# ---------------- Exchange ----------------


class FakePS:
    calls: ClassVar[list[tuple[str, dict[str, Any]]]] = []

    def __init__(self, pool: Any) -> None:
        self.cmd = ""
        self.params: dict[str, Any] = {}
        self.had_errors = False
        self.streams = type("S", (), {"error": []})()

    def add_cmdlet(self, name: str) -> FakePS:
        self.cmd = name
        return self

    def add_parameter(self, k: str, v: Any = None) -> FakePS:
        self.params[k] = v
        return self

    def invoke(self) -> list[Any]:
        FakePS.calls.append((self.cmd, self.params))
        return [type("O", (), {"adapted_properties": {"Name": "a"}, "extended_properties": {}})()]


@pytest.fixture
def fake_ps(monkeypatch: pytest.MonkeyPatch) -> type[FakePS]:
    import pypsrp.powershell as pp
    import pypsrp.wsman as ws

    FakePS.calls = []

    class Pool:
        def __init__(self, *a: Any, **kw: Any) -> None:
            pass

        def open(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(pp, "PowerShell", FakePS)
    monkeypatch.setattr(pp, "RunspacePool", Pool)
    monkeypatch.setattr(ws, "WSMan", lambda *a, **kw: object())
    return FakePS


def ex_ctx(dry: bool) -> ConnectionContext:
    return ctx(ex.ExchangeConfig(), "https://ex.co.local/PowerShell", dry=dry)


async def test_exchange_dry_run_records_writes_reads_for_real(fake_ps: type[FakePS]) -> None:
    rec = recorder()
    with dryrun.use(rec):
        async with ex.ExchangeClient(ex_ctx(True)) as c:
            await c.enable_remote_mailbox("a.b", "a.b@co.mail.onmicrosoft.com")
            for cmdlet in sorted(ex.ALLOWED_CMDLETS - {"Get-RemoteMailbox"}):
                await c.run(cmdlet, {"Identity": "x", "Confirm": False})
            assert (
                c._run("Set-RemoteMailbox", {"Identity": "z", "Hidden": True}) == []
            )  # primitive guarded too
            assert await c.get_remote_mailbox("other") == {"Name": "a"}  # not written by this Job: a real Get
    assert [x[0] for x in fake_ps.calls] == ["Get-RemoteMailbox"]
    assert [(e.system, e.op, e.target) for e in rec.effects] == [
        ("exchange", "Enable-RemoteMailbox", "a.b"),
        ("exchange", "Enable-RemoteMailbox", "x"),
        ("exchange", "Set-RemoteMailbox", "z"),
    ]
    for e in rec.effects:
        json.dumps(e.payload)
    assert rec.effects[0].payload["RemoteRoutingAddress"] == "a.b@co.mail.onmicrosoft.com"


async def test_exchange_outside_dry_run_unchanged(fake_ps: type[FakePS]) -> None:
    async with ex.ExchangeClient(ex_ctx(False)) as c:
        await c.enable_remote_mailbox("a.b", None)
    assert fake_ps.calls == [("Enable-RemoteMailbox", {"Identity": "a.b"})]


async def test_exchange_symmetric_and_fail_closed(fake_ps: type[FakePS]) -> None:
    async with ex.ExchangeClient(ex_ctx(True)) as c:
        with pytest.raises(RuntimeError):
            c._run("Enable-RemoteMailbox", {"Identity": "x"})
    with dryrun.use(recorder()):
        async with ex.ExchangeClient(ex_ctx(False)) as c:
            with pytest.raises(RuntimeError):
                c._run("Enable-RemoteMailbox", {"Identity": "x"})
    assert fake_ps.calls == []


async def test_recorder_survives_to_thread() -> None:
    rec = recorder()
    with dryrun.use(rec):
        assert await asyncio.to_thread(dryrun.active) is rec


async def test_ad_connection_blocks_add_and_extended_in_dry_run(fake_ldap: type[FakeConn]) -> None:
    # H1: ldap3 read_only does not cover add/extended, so _open replaces them on the instance.
    async with ad.AdClient(ad_ctx(True)) as c:
        for name in ("add", "extended"):
            with pytest.raises(dryrun.DryRunBlocked):
                getattr(c._conn, name)("CN=x,DC=a", "user", {})
    assert fake_ldap.instances[0].writes == []
    async with ad.AdClient(ad_ctx(False)) as c:
        c._conn.add("CN=x,DC=a", "user", {})  # live connection untouched
    assert fake_ldap.instances[1].writes[0][0] == "add"


async def test_ad_guard_raises_dry_run_blocked_not_ldap_error(fake_ldap: type[FakeConn]) -> None:
    with dryrun.use(recorder()):
        async with ad.AdClient(ad_ctx(False)) as c:
            with pytest.raises(dryrun.DryRunBlocked):
                await c._t(c._do, "modify", DN, {})


async def test_exchange_run_reraises_dry_run_blocked(fake_ps: type[FakePS]) -> None:
    with dryrun.use(recorder()):
        async with ex.ExchangeClient(ex_ctx(False)) as c:
            with pytest.raises(dryrun.DryRunBlocked):
                await c.run("Enable-RemoteMailbox", {"Identity": "x"})
