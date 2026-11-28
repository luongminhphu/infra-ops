"""Dry-run read-your-writes overlay of the AD and Exchange clients (write -> read table: see the overlay classes)."""

from __future__ import annotations

import re
import uuid
from typing import Any, ClassVar

import pytest

from app.core.connectors import active_directory as ad
from app.core.connectors import dryrun
from app.core.connectors import exchange as ex
from tests.test_dryrun_guards_ad_exchange import FakePS, ex_ctx, fake_ps  # noqa: F401  (fixture)
from tests.test_dryrun_guards_ad_exchange import ad_ctx as _ad_ctx

BASE = "DC=co,DC=local"
OU = f"OU=Staff,{BASE}"
OU2 = f"OU=Other,{BASE}"
DN = f"CN=An Binh,{OU}"
G1, G2 = f"CN=G1,OU=Groups,{BASE}", f"CN=G2,OU=Groups,{BASE}"


class Directory:
    """In-memory LDAP server behind the fake ldap3 Connection: answers the few filters AdClient sends."""

    users: ClassVar[list[dict[str, Any]]] = []
    writes: ClassVar[list[tuple[str, Any]]] = []


def user(**kw: Any) -> dict[str, Any]:
    return {
        "dn": DN,
        "sAMAccountName": "binh",
        "userPrincipalName": "binh@co.vn",
        "mail": "binh@co.vn",
        "employeeID": "002100",
        "userAccountControl": 512,
        "title": "Sales",
        "department": "Sales",
        "memberOf": [G1],
        **kw,
    }


class FakeConn:
    def __init__(self, server: Any, **kw: Any) -> None:
        self.result: dict[str, Any] = {"result": 0}
        self.response: list[dict[str, Any]] = []

    def bind(self) -> bool:
        return True

    def unbind(self) -> None:
        pass

    def search(
        self, base: str, flt: str, search_scope: str = "SUBTREE", attributes: Any = (), **_: Any
    ) -> bool:
        if search_scope == "BASE":
            hits = [u for u in Directory.users if u["dn"].lower() == base.lower()]
        else:
            terms = re.findall(r"\((employeeID|sAMAccountName|userPrincipalName|mail)=([^)]*)\)", flt)
            hits = [u for u in Directory.users if any(str(u.get(k)) == v for k, v in terms)]
        self.result = {"result": 0 if hits or search_scope != "BASE" else 32}
        self.response = [
            {
                "type": "searchResEntry",
                "dn": u["dn"],
                "attributes": {a: u[a] for a in attributes if a in u}
                | ({"distinguishedName": u["dn"]} if "distinguishedName" in attributes else {}),
            }
            for u in hits
        ]
        return True

    def _w(self, name: str, *a: Any, **kw: Any) -> bool:
        Directory.writes.append((name, a))
        return True

    add = modify = modify_dn = delete = extended = lambda self, *a, **kw: self._w("write", *a, **kw)


@pytest.fixture
def directory(monkeypatch: pytest.MonkeyPatch) -> type[Directory]:
    Directory.users, Directory.writes = [user()], []
    monkeypatch.setattr(ad, "Connection", FakeConn)
    return Directory


@pytest.fixture
def rec():  # type: ignore[no-untyped-def]
    with dryrun.use(dryrun.DryRunRecorder(uuid.uuid4())) as r:
        yield r


def client() -> ad.AdClient:
    return ad.AdClient(_ad_ctx(True))


async def test_real_reads_unchanged_without_writes(directory, rec) -> None:  # type: ignore[no-untyped-def]
    async with client() as c:
        assert [u["dn"] for u in await c.find_users("002100")] == [DN]
        assert (await c.get(DN))["title"] == "Sales" and await c.get(OU) is None
        assert await c.exists_any("binh", None, None) == [DN]


async def test_add_user_visible_everywhere_and_enable(directory, rec) -> None:  # type: ignore[no-untyped-def]
    async with client() as c:
        attrs = {"sAMAccountName": "an", "userPrincipalName": "an@co.vn", "employeeID": "003551", "mail": "an@co.vn", "userPassword": "x"}  # fmt: skip
        dn = await c.add_user(OU, "An, Nguyen", attrs)
        assert dn == f"CN=An\\, Nguyen,{OU}"
        await c.set_password_random(dn)
        got = await c.get(dn)
        assert got["dn"] == dn and got["userAccountControl"] == 546 and got["memberOf"] == []
        assert got["sAMAccountName"] == "an" and got["manager"] is None and "userPassword" not in got
        assert [u["dn"] for u in await c.find_users("003551")] == [dn]
        assert (
            await c.exists_any(None, "AN@co.vn", None) == [dn] and await c.exists_any("zz", None, None) == []
        )
        await c.enable(dn)
        assert (await c.get(dn))["userAccountControl"] == 544
        n = len(rec.effects)
        await c.enable(dn)
        assert len(rec.effects) == n  # idempotent: nothing left to enable
        await c.disable(dn)
        assert (await c.find_users("003551"))[0]["userAccountControl"] == 546
    assert Directory.writes == []


async def test_modify_merges_and_none_removes(directory, rec) -> None:  # type: ignore[no-untyped-def]
    async with client() as c:
        await c.modify(DN, {"title": "Dev", "department": None})
        row = (await c.find_users("002100"))[0]
        assert row["title"] == "Dev" and row["department"] is None and row["memberOf"] == [G1]
        assert (await c.get(DN))["title"] == "Dev"
        await c.disable(DN)
        assert (await c.get(DN))["userAccountControl"] == 514
        await c.modify(DN, {"employeeID": "009999"})
        assert await c.find_users("002100") == [] and Directory.users[0]["title"] == "Sales"
    assert Directory.writes == []


async def test_move_get_old_none_new_entry_and_find_users(directory, rec) -> None:  # type: ignore[no-untyped-def]
    async with client() as c:
        await c.move(DN, OU2, "CN=An Binh (002100)")
        new = f"CN=An Binh (002100),{OU2}"
        assert await c.get(DN) is None
        assert (await c.get(new))["employeeID"] == "002100" and (await c.get(new))["dn"] == new
        assert [u["dn"] for u in await c.find_users("002100")] == [new]
        assert await c.exists_any("binh", None, None) == [new]
        await c.modify(new, {"title": "Dev"})  # follows the entry to its new DN
        assert (await c.find_users("002100"))[0]["title"] == "Dev"
        await c.move(new, OU)  # keeps the RDN
        assert [u["dn"] for u in await c.find_users("002100")] == [f"CN=An Binh (002100),{OU}"]
    assert Directory.writes == [] and Directory.users[0]["dn"] == DN


async def test_members_change_memberof(directory, rec) -> None:  # type: ignore[no-untyped-def]
    async with client() as c:
        await c.add_member(G2, DN)
        assert (await c.get(DN))["memberOf"] == [G1, G2]
        await c.remove_member(G1, DN)
        assert (await c.find_users("002100"))[0]["memberOf"] == [G2]
        await c.add_member(G1, DN)
        assert sorted((await c.get(DN))["memberOf"]) == [
            G1,
            G2,
        ]  # leaving then re-joining G1 = still a member
        await c.remove_member(G2.upper(), DN.lower())  # DN comparison ignores case
        assert (await c.get(DN))["memberOf"] == [G1]
        fake = await c.add_user(OU, "New", {"employeeID": "000001"})
        await c.add_member(G2, fake)
        assert (await c.get(fake))["memberOf"] == [G2]
    assert Directory.writes == []


async def test_delete_hides_entry(directory, rec) -> None:  # type: ignore[no-untyped-def]
    async with client() as c:
        await c._t(c._do, "delete", DN)
        assert await c.get(DN) is None and await c.find_users("002100") == []


async def test_other_job_and_normal_connection_see_nothing(directory) -> None:  # type: ignore[no-untyped-def]
    with dryrun.use(dryrun.DryRunRecorder(uuid.uuid4())):
        async with client() as c:
            await c.modify(DN, {"title": "Dev"})
    with dryrun.use(dryrun.DryRunRecorder(uuid.uuid4())):  # another Job: empty recorder
        async with client() as c:
            assert (await c.get(DN))["title"] == "Sales"
    async with ad.AdClient(_ad_ctx(False)) as c:  # not a dry run: a recorder-less client never overlays
        assert (await c.find_users("002100"))[0]["title"] == "Sales"


# ---------------- Exchange ----------------


async def test_exchange_mailbox_visible_by_dn_and_by_upn_of_the_created_user(fake_ps, directory, rec) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async with client() as c:
        dn = await c.add_user(OU, "An", {"sAMAccountName": "an", "userPrincipalName": "an@co.vn"})
    async with ex.ExchangeClient(ex_ctx(True)) as x:
        await x.enable_remote_mailbox(dn, "an@co.mail.onmicrosoft.com")
        for ident in (dn, dn.upper(), "an@co.vn", "AN"):
            mb = await x.get_remote_mailbox(ident)
            assert mb and mb["Identity"] == dn and mb["UserPrincipalName"] == "an@co.vn"
            assert mb["RemoteRoutingAddress"] == "an@co.mail.onmicrosoft.com"
            assert all(isinstance(v, str) for v in mb.values())
        assert fake_ps.calls == []  # not one real cmdlet ran for the overlay hits
        await x.get_remote_mailbox("zz@co.vn")
        assert [c[0] for c in fake_ps.calls] == ["Get-RemoteMailbox"]


async def test_exchange_overlay_off_outside_dry_run(fake_ps, rec) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    rec.write("exchange", "Enable-RemoteMailbox", "x", {"Identity": "x"}, {})
    async with ex.ExchangeClient(ex_ctx(False)) as x:
        assert x._fake_mailbox("x") is None
