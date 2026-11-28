import asyncio
import json
import uuid

import pytest

from app.core.auth.models import User
from app.core.connections import service
from app.core.connections.models import ConnectionProfile
from app.core.connections.service import apply_credential, open_connection, set_personal_credential
from app.core.connectors import dryrun
from app.core.connectors.base import Purpose
from app.core.db import get_sessionmaker
from app.core.errors import CapabilityUnavailable, PersonalCredentialMissing
from app.core.secrets import crypto

READ, WRITE, PERSONAL = "read-secret-111", "write-secret-222", "personal-secret-333"


async def _profile(session, *, with_write=True) -> ConnectionProfile:  # type: ignore[no-untyped-def]
    p = ConnectionProfile(
        system_type="sdp",
        name=f"SDP dry {uuid.uuid4().hex[:8]}",
        base_url="https://sdp.example.local",
        environment="test",
        config={"edition": "onprem"},
    )
    p.credentials = []  # avoid a lazy load on the pending object
    session.add(p)
    await session.flush()
    apply_credential(p, None, "read", "api_key", {}, {"api_key": READ}, None, None)
    if with_write:
        apply_credential(p, None, "write", "api_key", {}, {"api_key": WRITE}, None, None)
    await session.flush()
    return p


async def _user(session, *, key: bool) -> User:  # type: ignore[no-untyped-def]
    u = User(upn=f"dry-{uuid.uuid4().hex[:8]}@test.local", display_name="Dry")
    session.add(u)
    await session.flush()
    return u


def test_sanitize() -> None:
    out = dryrun.sanitize({"a": ({"UnicodePwd": b"\x00x"}, [b"abc"]), "k": object(), "Password": "p"})
    json.dumps(out)
    assert out["a"][0] == {"UnicodePwd": "[ẩn]"}
    assert out["a"][1][0]["bytes"] == 3 and len(out["a"][1][0]["sha256"]) == 64
    assert out["Password"] == "[ẩn]" and out["k"].startswith("<class")


def test_recorder_basics() -> None:
    rec = dryrun.DryRunRecorder(uuid.uuid4())
    rec.current_step = "s1"
    resp = rec.write("sdp", "post", "/x", {"api_key": "z"}, {"id": rec.fake_number()})
    rec.warn("sdp", "n")
    assert [e.seq for e in rec.effects] == [1, 2] and rec.effects[0].payload == {"api_key": "[ẩn]"}
    assert resp == {"id": "900000001"} and rec.effects[0].step_key == "s1"
    assert len(rec.effects_for("sdp")) == 2 and rec.fake_guid("sdp", 1) == rec.fake_guid("sdp", 1)
    again = dryrun.DryRunRecorder(rec.job_id, list(rec.effects))
    again.warn("sdp", "m")
    assert [e.note for e in again.new_effects()] == ["m"]


async def test_use_resets_and_propagates() -> None:
    rec = dryrun.DryRunRecorder(uuid.uuid4())
    assert dryrun.active() is None
    with pytest.raises(RuntimeError, match="without recorder"):
        dryrun.require_recorder()
    with pytest.raises(ValueError, match="boom"), dryrun.use(rec):
        assert dryrun.active() is rec
        assert await asyncio.to_thread(dryrun.active) is rec
        raise ValueError("boom")
    assert dryrun.active() is None


async def test_write_in_dry_run_uses_read_credential(app, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[str] = []
    real = crypto.Keyring.decrypt_json

    def spy(self, enc, aad):  # type: ignore[no-untyped-def]
        calls.append(aad)
        return real(self, enc, aad)

    monkeypatch.setattr(crypto.Keyring, "decrypt_json", spy)
    rec = dryrun.DryRunRecorder(uuid.uuid4())
    async with get_sessionmaker()() as s:
        p = await _profile(s)
        with dryrun.use(rec):
            _, ctx = await open_connection(s, "sdp", Purpose.WRITE, profile_id=p.id)
        assert ctx.dry_run and ctx.purpose == Purpose.WRITE and ctx.credential("api_key") == READ
        assert calls == [service.credential_aad(p.id, "read")]
        assert rec.effects == []
        _, plain = await open_connection(s, "sdp", Purpose.WRITE, profile_id=p.id)
        assert not plain.dry_run and plain.credential("api_key") == WRITE

        q = await _profile(s, with_write=False)
        with dryrun.use(rec):
            _, ctx = await open_connection(s, "sdp", Purpose.WRITE, profile_id=q.id)
        assert ctx.credential("api_key") == READ
        assert [e.op for e in rec.effects] == ["warning"] and "quyền ghi" in rec.effects[0].note
        with dryrun.use(rec):
            _, rctx = await open_connection(s, "sdp", Purpose.READ, profile_id=q.id)
        assert rctx.dry_run and rctx.purpose == Purpose.READ
        await s.rollback()


async def test_as_user_in_dry_run(app, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[str] = []
    real = crypto.Keyring.decrypt_json
    monkeypatch.setattr(
        crypto.Keyring, "decrypt_json", lambda self, enc, aad: (calls.append(aad), real(self, enc, aad))[1]
    )
    rec = dryrun.DryRunRecorder(uuid.uuid4())
    async with get_sessionmaker()() as s:
        p = await _profile(s)
        u = await _user(s, key=False)
        with dryrun.use(rec):
            _, ctx = await open_connection(s, "sdp", Purpose.WRITE, profile_id=p.id, as_user=u.id)
            _, ctx2 = await open_connection(s, "sdp", Purpose.READ, profile_id=p.id, as_user="nobody@x.y")
        assert ctx.dry_run and ctx.credential("api_key") == READ and ctx2.dry_run
        notes = [e.note for e in rec.effects]
        assert any("Khoá API cá nhân" in n for n in notes) and any("không xác định" in n for n in notes)
        with pytest.raises(PersonalCredentialMissing):
            await open_connection(s, "sdp", Purpose.WRITE, profile_id=p.id, as_user=u.id)

        cred, _ = set_personal_credential(p, u.id, None, "api_key", {}, {"api_key": PERSONAL})
        s.add(cred)
        await s.flush()
        calls.clear()
        n = len(rec.effects)
        with dryrun.use(rec):
            _, ctx = await open_connection(s, "sdp", Purpose.WRITE, profile_id=p.id, as_user=u.id)
        assert ctx.credential("api_key") == READ and len(rec.effects) == n
        assert not any(a.startswith("user-credential:") for a in calls)
        _, real_ctx = await open_connection(s, "sdp", Purpose.WRITE, profile_id=p.id, as_user=u.id)
        assert real_ctx.credential("api_key") == PERSONAL and not real_ctx.dry_run
        await s.rollback()


def test_sanitize_secret_names_and_nul() -> None:
    body = {
        "client_secret": "a",
        "refresh_token": "b",
        "Authorization": "c",
        "bs-session-id": "d",
        "pin": "1234",
        "pinned": "ok",
        "n": {"x\x00y": "a\x00b"},
    }
    out = dryrun.sanitize(body)
    assert [out[k] for k in ("client_secret", "refresh_token", "Authorization", "bs-session-id", "pin")] == [
        "[ẩn]"
    ] * 5
    assert out["pinned"] == "ok" and out["n"]["x\x00y"] == "ab"


def test_warn_dedupes_and_does_not_shift_fake_ids() -> None:
    rec = dryrun.DryRunRecorder(uuid.uuid4())
    first = rec.fake_number()
    rec.warn("sdp", "n")
    rec.warn("sdp", "n")
    assert [e.op for e in rec.effects] == ["warning"]
    assert rec.fake_number() == first and rec.fake_guid("sdp") == rec.fake_guid("sdp")
    rec.warn("sdp", "other")
    assert rec.fake_number() == first


@pytest.mark.parametrize("system", ["teams", "smtp"])
def test_unguarded_connector_refused_in_dry_run(system: str) -> None:
    from types import SimpleNamespace

    profile = SimpleNamespace(system_type=system, name="x", credentials=[], id=uuid.uuid4())
    with dryrun.use(dryrun.DryRunRecorder(uuid.uuid4())):
        with pytest.raises(CapabilityUnavailable) as err:
            service.build_context(profile, Purpose.READ, 5)  # type: ignore[arg-type]
    assert err.value.code == "dry_run_unsupported"
