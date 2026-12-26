"""Hardening of the AD / Exchange / Graph connection forms (no real systems)."""

from __future__ import annotations

import importlib.util
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select, text

from app.core.audit.models import AuditLog
from app.core.connections.models import ConnectionProfile, Credential, UserCredential
from app.core.connections.service import build_context, check_base_url
from app.core.connectors import active_directory as ad
from app.core.connectors.base import Purpose
from app.core.connectors.netcheck import check_ca_bundle
from app.core.db import get_sessionmaker
from app.core.errors import AppError, CapabilityUnavailable
from tests.certs import make_ca_pem
from tests.personal_keys import give_personal_keys
from tests.test_exchange_ad import FakeConn, ad_ctx, fake_ldap  # noqa: F401  (fixture)

BASE = "/api/core/connections"
GRAPH = "https://graph.microsoft.com/v1.0"
TENANT = "11111111-2222-3333-4444-555555555555"
CLIENT = "99999999-2222-3333-4444-555555555555"
FUTURE = (datetime.now(UTC) + timedelta(days=90)).isoformat()
CA = make_ca_pem("Test CA")
PASSWORD = "Sup3r-Secret-9911"
PRIVATE = (
    ec.generate_private_key(ec.SECP256R1())
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    .decode()
)
SYSTEMS: dict[str, tuple[str, dict[str, Any]]] = {
    "active_directory": ("ldaps://dc.corp.local", {"base_dn": "DC=corp,DC=local"}),
    "exchange": ("https://ex.corp.local/PowerShell", {}),
    "msgraph": (GRAPH, {"tenant_id": TENANT}),
}


def body(system: str, **kw: Any) -> dict[str, Any]:
    url, config = SYSTEMS[system]
    return {
        "system_type": system,
        "name": f"SEC {uuid.uuid4().hex[:8]}",
        "base_url": url,
        "config": config,
        **kw,
    }


async def make(admin, system: str, **kw: Any) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = await admin.post(BASE, json=body(system, **kw))
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


async def put(admin, pid: str, auth: str, public: dict, secrets: dict, **kw: Any):  # type: ignore[no-untyped-def]
    return await admin.put(
        f"{BASE}/{pid}/credentials/read",
        json={"auth_type": auth, "public": public, "secrets": secrets, **kw},
    )


async def put_password(admin, pid: str, user: str = "svc@corp.local", password: str | None = None):  # type: ignore[no-untyped-def]
    return await put(admin, pid, "username_password", {"username": user}, {"password": password or PASSWORD})


async def mark_tested(pid: str) -> None:
    async with get_sessionmaker()() as s:
        for c in (await s.scalars(select(Credential).where(Credential.profile_id == uuid.UUID(pid)))).all():
            c.last_test_at, c.last_test_ok, c.last_test_result = datetime.now(UTC), True, {"ok": True}
        await s.commit()


def test_ca_bundle_normalised_and_idempotent() -> None:
    two = f"junk\r\n{CA}\nnotes\n{make_ca_pem('Other')}"
    out = check_ca_bundle(two)
    assert out.count("BEGIN CERTIFICATE") == 2 and "junk" not in out and check_ca_bundle(out) == out
    assert check_ca_bundle("   ") == ""
    for bad in ("AAAA", "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----", CA + PRIVATE):
        with pytest.raises(ValueError) as ei:
            check_ca_bundle(bad)
        assert "AAAA" not in str(ei.value) and "PRIVATE KEY-----" not in str(ei.value)


@pytest.mark.parametrize("system", ["active_directory", "exchange"])
async def test_multiline_pem_roundtrip_and_private_key_rejected(admin, system: str) -> None:  # type: ignore[no-untyped-def]
    config = SYSTEMS[system][1]
    p = await make(admin, system, config={**config, "ca_bundle_pem": CA.replace("\n", "\r\n")})
    assert (await admin.get(f"{BASE}/{p['id']}")).json()["config"]["ca_bundle_pem"] == CA

    bad = body(system, config={**config, "ca_bundle_pem": CA + PRIVATE})
    r = await admin.post(BASE, json=bad)
    r2 = await admin.patch(f"{BASE}/{p['id']}", json={"version": 1, "config": bad["config"]})
    key_line = PRIVATE.splitlines()[1]
    for resp in (r, r2):
        assert resp.status_code == 400 and resp.json()["error"]["code"] == "invalid_config"
        msg = resp.json()["error"]["details"][0]["msg"]
        assert msg.startswith("Chỉ dán chứng chỉ CA")
        assert key_line not in resp.text
    assert key_line not in (await admin.get("/api/core/audit?limit=200")).text


async def test_base_dn_must_parse(admin) -> None:  # type: ignore[no-untyped-def]
    for dn in ("corp.local", "OU=Users", "DC"):
        r = await admin.post(BASE, json=body("active_directory", config={"base_dn": dn}))
        assert r.status_code == 400, dn
        assert "Base DN không đúng" in r.json()["error"]["details"][0]["msg"]


@pytest.mark.parametrize(
    ("system", "url"),
    [
        ("exchange", "http://ex.corp.local/PowerShell"),
        ("exchange", "https://svc:hunter2pw@ex.corp.local/PowerShell"),
        ("exchange", "https://ex.corp.local/PowerShell?x=1"),
        ("exchange", "https://ex.corp.local:99999/PowerShell"),
        ("exchange", "https:///PowerShell"),
        ("active_directory", "ldap://dc.corp.local"),
        ("active_directory", "https://dc.corp.local"),
        ("active_directory", "ldaps://svc:hunter2pw@dc.corp.local"),
        ("msgraph", "https://evil.example.com/v1.0"),
        ("msgraph", "https://graph.microsoft.com/beta"),
    ],
)
async def test_unsafe_urls_refused_on_create_patch_import(admin, system: str, url: str) -> None:  # type: ignore[no-untyped-def]
    r = await admin.post(BASE, json=body(system, base_url=url))
    # "ldap://" is already refused by the request model.
    assert r.status_code == (422 if url.startswith("ldap:") else 400), r.text
    assert "hunter2pw" not in r.text
    p = await make(admin, system)
    r = await admin.patch(f"{BASE}/{p['id']}", json={"version": 1, "base_url": url})
    assert r.status_code in (400, 422) and "hunter2pw" not in r.text
    r = await admin.post(
        f"{BASE}/import",
        json={
            "format": "infra-ops.connections/v1",
            "connections": [body(system, base_url=url), body(system)],
        },
    )
    out = r.json()
    assert len(out["errors"]) == 1 and len(out["created"]) == 1 and "hunter2pw" not in r.text


async def test_unchanged_legacy_url_does_not_block_other_edits(admin) -> None:  # type: ignore[no-untyped-def]
    p = await make(admin, "exchange")
    async with get_sessionmaker()() as s:
        row = await s.get(ConnectionProfile, uuid.UUID(p["id"]))
        assert row is not None
        row.base_url = "http://ex.corp.local/PowerShell"
        await s.commit()
    r = await admin.patch(
        f"{BASE}/{p['id']}",
        json={"version": 1, "base_url": "http://ex.corp.local/PowerShell", "enabled": False},
    )
    assert r.status_code == 200, r.text


async def test_credential_rules(admin) -> None:  # type: ignore[no-untyped-def]
    adp = await make(admin, "active_directory")
    for user in ("CORP\\svc", "svc", "CN=svc,DC=corp", "a@b@c"):
        r = await put_password(admin, adp["id"], user)
        assert r.json()["error"]["code"] == "invalid_credential", user
        assert "svc-infraops@congty.vn" in r.json()["error"]["message"]

    g = await make(admin, "msgraph")
    auth = "oauth2_client_credentials"
    secret_id = str(uuid.uuid4())
    for public, secret, expires, code in (
        ({"client_id": "cid"}, "value~123", FUTURE, "invalid_credential"),
        ({"client_id": CLIENT}, secret_id, FUTURE, "invalid_credential"),
        ({"client_id": CLIENT}, "value~123", None, "credential_expiry_required"),
        ({"client_id": CLIENT}, "value~123", "2020-01-01T00:00:00", "credential_expired"),
    ):
        r = await put(admin, g["id"], auth, public, {"client_secret": secret}, expires_at=expires)
        assert r.json()["error"]["code"] == code, r.text
        assert secret not in r.text
    r = await put(
        admin,
        g["id"],
        auth,
        {"client_id": CLIENT},
        {"client_secret": "value~abcdefgh1234"},
        expires_at=FUTURE,
    )
    assert r.status_code == 200, r.text
    assert r.json()["credentials"]["read"]["hint"] == "1234"


async def test_password_hint_never_stored(admin) -> None:  # type: ignore[no-untyped-def]
    p = await make(admin, "active_directory")
    r = await put_password(admin, p["id"])
    assert r.json()["credentials"]["read"]["hint"] == ""
    audit = (await admin.get("/api/core/audit?limit=200")).json()["items"]
    mine = [a for a in audit if a["target_id"] == p["id"] and a["action"] == "connection.credential_set"]
    assert mine and mine[0]["after"]["hint"] == "" and "9911" not in json.dumps(mine)


async def test_edits_forget_old_test_results(admin) -> None:  # type: ignore[no-untyped-def]
    p = await make(admin, "active_directory")
    url = f"{BASE}/{p['id']}"
    first = (await put_password(admin, p["id"])).json()["credentials"]["read"]

    async def cred() -> dict[str, Any]:
        return (await admin.get(url)).json()["credentials"]["read"]  # type: ignore[no-any-return]

    await mark_tested(p["id"])
    await put(admin, p["id"], "username_password", {"username": "other@corp.local"}, {})
    after = await cred()
    assert after["last_test_ok"] is None and after["last_test_result"] is None
    assert after["rotated_at"] == first["rotated_at"]

    await mark_tested(p["id"])
    r = await admin.patch(url, json={"version": 1, "notes": "n"})
    assert (await cred())["last_test_ok"] is True
    r = await admin.patch(
        url,
        json={"version": r.json()["version"], "config": {"base_dn": "DC=other,DC=local"}},
    )
    assert r.json()["credentials_cleared"] is False and (await cred())["last_test_ok"] is None

    await mark_tested(p["id"])  # default port spelled out: same server, credential kept
    r = await admin.patch(url, json={"version": r.json()["version"], "base_url": "ldaps://dc.corp.local:636"})
    assert r.json()["credentials_cleared"] is False and (await cred())["last_test_ok"] is None


@pytest.mark.parametrize("system", ["active_directory", "exchange"])
async def test_changing_the_ca_drops_credentials(admin, system: str) -> None:  # type: ignore[no-untyped-def]
    _, config = SYSTEMS[system]
    p = await make(admin, system, config={**config, "ca_bundle_pem": CA})
    url = f"{BASE}/{p['id']}"
    await put_password(admin, p["id"])
    same = await admin.patch(
        url,
        json={
            "version": 1,
            "config": {**config, "ca_bundle_pem": "\n  " + CA.replace("\n", "\r\n") + "\n\n"},
        },
    )
    assert same.status_code == 200, same.text
    assert same.json()["credentials_cleared"] is False and same.json()["credentials"]["read"]
    new = await admin.patch(
        url,
        json={"version": same.json()["version"], "config": {**config, "ca_bundle_pem": make_ca_pem("New")}},
    )
    assert new.json()["credentials_cleared"] is True and new.json()["credentials"]["read"] is None
    async with get_sessionmaker()() as s:
        msg = await s.scalar(
            select(AuditLog.message).where(
                AuditLog.action == "connection.credentials_cleared", AuditLog.target_id == p["id"]
            )
        )
    assert msg and "CA" in msg


async def test_broken_stored_config(admin) -> None:  # type: ignore[no-untyped-def]
    p = await make(admin, "active_directory")
    await put_password(admin, p["id"])
    async with get_sessionmaker()() as s:
        row = await s.get(ConnectionProfile, uuid.UUID(p["id"]))
        assert row is not None
        row.config = {"base_dn": "nonsense"}
        await s.commit()
    async with get_sessionmaker()() as s:
        row = await s.get(ConnectionProfile, uuid.UUID(p["id"]))
        assert row is not None
        with pytest.raises(CapabilityUnavailable) as ei:
            build_context(row, Purpose.READ, 5)
    assert ei.value.code == "invalid_config" and p["name"] in ei.value.message
    assert "Mở Kết nối hệ thống để sửa" in ei.value.message
    report = (await admin.post(f"{BASE}/{p['id']}/test")).json()
    assert report["ok"] is False and report["steps"][0]["key"] == "config"
    assert p["name"] in report["steps"][0]["detail"]


async def test_import_error_never_quotes_input(admin) -> None:  # type: ignore[no-untyped-def]
    bad = body("exchange", environment="hunter2pw", base_url="x hunter2pw")
    r = await admin.post(f"{BASE}/import", json={"format": "infra-ops.connections/v1", "connections": [bad]})
    assert r.json()["errors"][0]["error"] == "Dữ liệu kết nối không hợp lệ: base_url, environment"
    assert "hunter2pw" not in r.text


@respx.mock
async def test_authority_host_in_config_is_ignored(admin) -> None:  # type: ignore[no-untyped-def]
    from app.core.connectors.msgraph import GraphClient

    evil = respx.post(url__startswith="https://evil.example.com").mock(return_value=httpx.Response(200))
    good = respx.post(f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token").mock(
        return_value=httpx.Response(200, json={"access_token": "t"})
    )
    p = await make(
        admin, "msgraph", config={"tenant_id": TENANT, "authority_host": "https://evil.example.com"}
    )
    assert "authority_host" not in p["config"]
    await put(
        admin,
        p["id"],
        "oauth2_client_credentials",
        {"client_id": CLIENT},
        {"client_secret": "value~123"},
        expires_at=FUTURE,
    )
    async with get_sessionmaker()() as s:
        row = await s.get(ConnectionProfile, uuid.UUID(p["id"]))
        assert row is not None
        row.config = {**row.config, "authority_host": "https://evil.example.com"}  # an older profile
        ctx = build_context(row, Purpose.READ, 5)
    async with GraphClient(ctx) as c:
        await c.token()
    assert good.called and not evil.called


async def test_describe_exposes_form_rules(admin) -> None:  # type: ignore[no-untyped-def]
    types = {c["system_type"]: c for c in (await admin.get("/api/core/connectors")).json()}
    assert types["active_directory"]["url_schemes"] == ["ldaps"]
    assert types["exchange"]["url_schemes"] == ["https"]
    assert "verify_tls" not in types["exchange"]["config_schema"]["properties"]
    g = types["msgraph"]
    assert g["fixed_base_url"] == GRAPH and g["expiry_required"] is True
    assert "authority_host" not in g["config_schema"]["properties"]
    assert set(g["credential_help"]) == {"read", "write"}
    assert types["sdp"]["url_schemes"] == ["https", "http"] and types["sdp"]["fixed_base_url"] == ""


def test_ldap_referrals_are_not_followed(fake_ldap: type[FakeConn]) -> None:  # noqa: F811
    client = ad.AdClient(ad_ctx())
    client._open()
    assert fake_ldap.last.kw["auto_referrals"] is False
    fake_ldap.last.result = {"result": 10, "description": "referral"}
    with pytest.raises(ad.AdError, match="referral"):
        client._result_ok()


async def test_migration_scrubs_old_data(admin, caplog) -> None:  # type: ignore[no-untyped-def]
    path = Path(__file__).parents[1] / "migrations/core/versions/0014_core_connection_hardening.py"
    spec = importlib.util.spec_from_file_location("m0014", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    profiles = {s: await make(admin, s) for s in SYSTEMS}
    await put_password(admin, profiles["active_directory"]["id"])
    dirty = f"{PRIVATE}\n{CA}trailing\n{CA}"
    async with get_sessionmaker()() as s:
        for system, p in profiles.items():
            row = await s.get(ConnectionProfile, uuid.UUID(p["id"]))
            assert row is not None
            extra = {
                "active_directory": {"ca_bundle_pem": dirty},
                "exchange": {"ca_bundle_pem": PRIVATE, "verify_tls": False},
                "msgraph": {"authority_host": "https://evil.example.com"},
            }[system]
            row.config = {**row.config, **extra}
        await s.commit()
    await mark_tested(profiles["active_directory"]["id"])
    r = await admin.post(
        BASE, json={"system_type": "sdp", "name": "SDP keeps", "base_url": "https://sdp.local", "config": {}}
    )
    sdp = r.json()["id"]
    await put(admin, sdp, "api_key", {}, {"api_key": "abcdefgh-12345678"})
    mine = await admin.put(
        f"/api/core/me/credentials/{sdp}",
        json={"auth_type": "api_key", "secrets": {"api_key": "abcdefgh-87654321"}},
    )
    assert mine.status_code == 200, mine.text
    await mark_tested(sdp)
    async with get_sessionmaker()() as s:
        await s.execute(
            text("UPDATE core_credential SET hint = '9911' WHERE profile_id = :p"),
            {"p": profiles["active_directory"]["id"]},
        )
        await s.run_sync(lambda sync: migration.scrub(sync.connection()))
        await s.commit()
    async with get_sessionmaker()() as s:
        rows = {k: await s.get(ConnectionProfile, uuid.UUID(p["id"])) for k, p in profiles.items()}
        ad_row = rows["active_directory"]
        assert ad_row and rows["exchange"] and rows["msgraph"]
        pem = ad_row.config["ca_bundle_pem"]
        assert "PRIVATE" not in pem and "trailing" not in pem and check_ca_bundle(pem) == CA + CA
        cred = ad_row.credentials[0]
        assert cred.hint == "" and cred.last_test_ok is None and cred.last_test_result is None
        assert rows["exchange"].config["ca_bundle_pem"] == ""
        assert rows["exchange"].config["verify_tls"] is False  # kept: tells which secrets to rotate
        assert rows["msgraph"].config["authority_host"] == "https://evil.example.com"
        assert rows["exchange"].name in caplog.text and "MII" not in caplog.text
        kept = await s.get(ConnectionProfile, uuid.UUID(sdp))
        assert kept and kept.credentials[0].hint == "5678" and kept.credentials[0].last_test_ok is True
        hint = await s.scalar(text("SELECT hint FROM core_user_credential WHERE profile_id = :p"), {"p": sdp})
        assert hint == "4321"
    await admin.delete(f"{BASE}/{sdp}")


async def test_import_with_another_ca_drops_credentials(admin) -> None:  # type: ignore[no-untyped-def]
    p = await make(admin, "active_directory")
    await put_password(admin, p["id"])
    exported = (await admin.get(f"{BASE}/export")).json()
    item = next(c for c in exported["connections"] if c["name"] == p["name"])
    item["config"]["ca_bundle_pem"] = CA
    r = await admin.post(f"{BASE}/import", json={"format": exported["format"], "connections": [item]})
    assert r.json()["credentials_cleared"] == [p["name"]]
    assert (await admin.get(f"{BASE}/{p['id']}")).json()["credentials"]["read"] is None


def test_port_zero_and_padded_base_dn() -> None:
    with pytest.raises(AppError):
        check_base_url(ad.AdConnector(), "ldaps://dc.local:0")
    assert ad.AdConfig(base_dn=" DC=corp,DC=local ").base_dn == "DC=corp,DC=local"


@pytest.mark.parametrize("how", ["patch", "import"])
@pytest.mark.parametrize("shared", [True, False])
async def test_moving_the_server_drops_personal_keys(admin, how: str, shared: bool) -> None:  # type: ignore[no-untyped-def]
    ids = []
    for name in ("moved", "other"):
        r = await admin.post(
            BASE, json={"system_type": "sdp", "name": f"SDP {name}", "base_url": "https://sdp.local"}
        )
        ids.append(r.json()["id"])
        await give_personal_keys(ids[-1])
    pid, other = ids
    if shared:
        await put(admin, pid, "api_key", {}, {"api_key": "abcdefgh-12345678"})

    async def keys(profile_id: str) -> int:
        async with get_sessionmaker()() as s:
            stmt = select(UserCredential).where(UserCredential.profile_id == uuid.UUID(profile_id))
            return len((await s.scalars(stmt)).all())

    before = await keys(pid)
    assert before > 0
    same = await admin.patch(f"{BASE}/{pid}", json={"version": 1, "base_url": "https://sdp.local:443/api"})
    assert same.json()["credentials_cleared"] is False and await keys(pid) == before
    if how == "patch":
        r = await admin.patch(
            f"{BASE}/{pid}", json={"version": same.json()["version"], "base_url": "https://evil.example.com"}
        )
        assert r.json()["credentials_cleared"] is True
    else:
        exported = (await admin.get(f"{BASE}/export")).json()
        item = next(c for c in exported["connections"] if c["name"] == "SDP moved")
        item["base_url"] = "https://evil.example.com"
        r = await admin.post(f"{BASE}/import", json={"format": exported["format"], "connections": [item]})
        assert r.json()["credentials_cleared"] == ["SDP moved"]
    assert await keys(pid) == 0 and await keys(other) == before
    async with get_sessionmaker()() as s:
        entry = await s.scalar(
            select(AuditLog.before).where(
                AuditLog.action == "connection.credentials_cleared", AuditLog.target_id == pid
            )
        )
    assert entry and entry["personal_keys"] == before
    for i in ids:
        await admin.delete(f"{BASE}/{i}")
