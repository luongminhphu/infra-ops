"""biostar_offboard across several BioStar systems (fake clients)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.connectors.base import Purpose
from app.core.connectors.biostar import BioStarError
from app.core.errors import CapabilityUnavailable
from app.modules.lifecycle import offboard_biostar as ob
from tests.test_ms_onboard import cfg

MAIN, EXTRA = "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"


def user(uid: str, name: str = "Phạm Thị Bình", disabled: str = "false") -> dict[str, Any]:
    return {"user_id": uid, "name": name, "disabled": disabled, "access_groups": [{"id": "1"}]}


class Server:
    def __init__(self, *users: dict[str, Any]) -> None:
        self.users = {u["user_id"]: u for u in users}
        self.writes: list[tuple[str, str]] = []
        self.down = self.no_write = False


@pytest.fixture
def bs(monkeypatch):  # type: ignore[no-untyped-def]
    servers = {"main": Server(user("002100")), "extra": Server(user("102100", "Binh Pham Thi"))}
    s = cfg(biostar_profile_id=MAIN, biostar_sources=[{"profile_id": MAIN}, {"profile_id": EXTRA}])

    def which(profile_id: Any) -> str:
        return "main" if str(profile_id) == MAIN else "extra"

    async def select_profile(_s: Any, _t: str, **kw: Any) -> Any:
        return SimpleNamespace(name=which(kw["profile_id"]))

    async def open_connection(_s: Any, _t: str, purpose: Purpose, **kw: Any) -> Any:
        name = which(kw["profile_id"])
        if purpose == Purpose.WRITE and servers[name].no_write:
            raise CapabilityUnavailable("chưa có credential Write")
        return None, name

    class Client:
        def __init__(self, name: str) -> None:
            self.name, self.s = name, servers[name]

        async def __aenter__(self) -> Client:
            if self.s.down:
                raise BioStarError("không kết nối được")
            return self

        async def __aexit__(self, *_a: object) -> None:
            return None

        async def get_user(self, uid: str) -> dict[str, Any] | None:
            u = self.s.users.get(uid)
            return dict(u) if u else None

        async def list_users(self) -> list[dict[str, Any]]:
            return list(self.s.users.values())

        async def update_user(self, uid: str, fields: dict[str, Any]) -> None:
            self.s.users[uid].update(fields)
            self.s.writes.append(("disable", uid))

        async def delete_user(self, uid: str) -> None:
            del self.s.users[uid]
            self.s.writes.append(("delete", uid))

    async def load(_s: Any) -> Any:
        return s

    async def no_gate(*_a: Any) -> None:
        return None

    for name, value in (
        ("select_profile", select_profile),
        ("open_connection", open_connection),
        ("BioStarClient", Client),
        ("load_module_settings", load),
        ("lock_gate", no_gate),
    ):
        monkeypatch.setattr(ob, name, value)

    step = SimpleNamespace(before_state=None, output={})
    ctx = SimpleNamespace(
        session=None, step=step, params={"employee": {"id": "002100", "full_name": "Phạm Thị Bình"}}
    )

    async def run() -> Any:
        out = await ob.biostar_offboard(ctx)  # type: ignore[arg-type]
        step.output = {**step.output, **out.output}
        return out

    return SimpleNamespace(run=run, settings=s, **servers)


def results(out: Any) -> list[tuple[str, str | None, str]]:
    return [(r["name"], r["user_id"], r["result"]) for r in out.output["systems"]]


async def test_every_system_is_locked_once_and_extras_are_never_deleted(bs) -> None:  # type: ignore[no-untyped-def]
    bs.settings.biostar_offboard_action = "delete"
    out = await bs.run()
    assert out.status == "done" and out.output["action"] == "delete"
    assert results(out) == [("main", "002100", "deleted"), ("extra", "102100", "disabled")]
    assert set(out.before_state["systems"]) == {"main", "extra"} and out.before_state["user"]
    again = await bs.run()  # nothing is written twice and the result still names what was locked
    assert results(again) == results(out) and again.status == "done"
    assert bs.main.writes == [("delete", "002100")] and bs.extra.writes == [("disable", "102100")]


async def test_same_digits_other_name_and_ambiguous_match_are_not_touched(bs) -> None:  # type: ignore[no-untyped-def]
    bs.extra.users = {"102100": user("102100", "Người Khác")}
    out = await bs.run()
    assert out.status == "done" and "khác tên" in out.message and bs.extra.writes == []
    bs.extra.users = {"002100": user("002100", "Người Khác")}  # the full ID, but someone else
    out = await bs.run()
    assert out.status == "done" and "tên khác" in out.message and bs.extra.writes == []
    bs.extra.users = {u: user(u) for u in ("102100", "202100")}
    out = await bs.run()
    assert out.status == "failed" and "102100" in out.message and "202100" in out.message
    assert bs.extra.writes == []


async def test_missing_write_fails_until_disabled_by_hand(bs) -> None:  # type: ignore[no-untyped-def]
    bs.extra.no_write = True
    out = await bs.run()
    assert out.status == "failed" and "extra: không khoá được user 102100" in out.message
    assert "bấm Chạy lại" in out.message and bs.main.writes == [("disable", "002100")]
    bs.extra.users["102100"].update(disabled="true", access_groups=[])
    out = await bs.run()
    assert out.status == "done" and bs.extra.writes == [] and len(bs.main.writes) == 1


async def test_a_system_that_is_down_waits_without_holding_the_others(bs) -> None:  # type: ignore[no-untyped-def]
    bs.extra.down = True
    out = await bs.run()
    assert out.status == "waiting" and out.retry_in_seconds == 120 and bs.main.writes
    bs.extra.down = False
    out = await bs.run()
    assert out.status == "done" and bs.extra.writes == [("disable", "102100")] and len(bs.main.writes) == 1


async def test_not_found_anywhere_asks_for_a_manual_check(bs) -> None:  # type: ignore[no-untyped-def]
    bs.main.users, bs.extra.users = {}, {}
    out = await bs.run()
    assert out.status == "done" and out.output["action"] == "none" and "kiểm tra tay" in out.message
    assert out.before_state is None
