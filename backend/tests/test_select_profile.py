import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app.core.connections.models import ConnectionProfile
from app.core.connections.service import open_connection, select_profile
from app.core.connectors.base import Purpose
from app.core.db import get_sessionmaker
from app.core.errors import AppError, CapabilityUnavailable
from app.modules.lifecycle.jobs_api import _dry_run_preflight


async def _add(system: str, name: str, **kw) -> uuid.UUID:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:  # one commit each: created_at orders the profiles
        p = ConnectionProfile(system_type=system, name=f"{system}-{name}", base_url="https://x.local", **kw)
        s.add(p)
        await s.commit()
        return p.id


async def test_select_profile_table() -> None:
    sys = f"t{uuid.uuid4().hex[:8]}"
    async with get_sessionmaker()() as s:
        assert await select_profile(s, sys) is None
    off = await _add(sys, "off", enabled=False)
    test_env = await _add(sys, "test", environment="test")
    first = await _add(sys, "first")
    second = await _add(sys, "second")
    async with get_sessionmaker()() as s:
        assert (await select_profile(s, sys)).id == first  # type: ignore[union-attr]
        assert (await select_profile(s, sys, exclude=[first])).id == second  # type: ignore[union-attr]
        assert await select_profile(s, sys, exclude=[first, second]) is None
        assert (await select_profile(s, sys, environment="test")).id == test_env  # type: ignore[union-attr]
        pinned = await select_profile(s, sys, profile_id=off)  # pinned: no enabled filter
        assert pinned is not None and pinned.id == off and not pinned.enabled
        assert await select_profile(s, sys, profile_id=uuid.uuid4()) is None


async def test_open_connection_errors_unchanged() -> None:
    sys = f"t{uuid.uuid4().hex[:8]}"
    off = await _add(sys, "off", enabled=False)
    async with get_sessionmaker()() as s:
        with pytest.raises(CapabilityUnavailable) as none:
            await open_connection(s, sys, Purpose.READ)
        with pytest.raises(CapabilityUnavailable) as disabled:
            await open_connection(s, sys, Purpose.READ, profile_id=off)
    assert none.value.message == f"Chưa cấu hình kết nối cho hệ thống “{sys}”."
    assert disabled.value.message == f"Kết nối “{sys}-off” đang tắt."


async def test_preflight_messages_unchanged() -> None:
    off = await _add("sdp", f"pf-{uuid.uuid4().hex[:6]}", enabled=False)
    wf = SimpleNamespace(steps=[])
    cfg = {
        "sdp_profile_id": off,
        "exchange_profile_id": None,
        "ad_profile_id": None,
        "graph_profile_id": None,
    }
    async with get_sessionmaker()() as s:
        with pytest.raises(AppError) as e:
            await _dry_run_preflight(s, SimpleNamespace(**cfg), wf, {})
        assert e.value.details["missing"] == [
            f"Kết nối sdp-{(await s.get(ConnectionProfile, off)).name[4:]} (ServiceDesk Plus) đang tắt"
        ]  # type: ignore[union-attr]
        with pytest.raises(AppError) as e2:
            await _dry_run_preflight(s, SimpleNamespace(**{**cfg, "sdp_profile_id": uuid.uuid4()}), wf, {})
    assert e2.value.details["missing"] == ["Chưa cấu hình kết nối ServiceDesk Plus"]


async def test_preflight_excludes_extra_biostar_sources() -> None:
    from app.modules.lifecycle.jobs_api import _SYSTEM_LABEL

    mine = await _add("biostar", f"src-{uuid.uuid4().hex[:6]}")
    wf = SimpleNamespace(steps=[SimpleNamespace(when=lambda p: True, writes=("biostar",))])
    async with get_sessionmaker()() as s:
        every = (
            await s.scalars(select(ConnectionProfile.id).where(ConnectionProfile.system_type == "biostar"))
        ).all()
        cfg = SimpleNamespace(
            sdp_profile_id=None,
            exchange_profile_id=None,
            ad_profile_id=None,
            graph_profile_id=None,
            biostar_profile_id=None,
            biostar_sources=[SimpleNamespace(profile_id=i) for i in every],  # all are extra read-only sources
        )
        with pytest.raises(AppError) as e:
            await _dry_run_preflight(s, cfg, wf, {})
    assert mine in every
    assert f"Chưa cấu hình kết nối {_SYSTEM_LABEL['biostar']}" in e.value.details["missing"]


@pytest.fixture(autouse=True)
async def _cleanup_profiles():  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as s:
        before = set((await s.scalars(select(ConnectionProfile.id))).all())
    yield
    async with get_sessionmaker()() as s:
        await s.execute(delete(ConnectionProfile).where(ConnectionProfile.id.not_in(before)))
        await s.commit()
