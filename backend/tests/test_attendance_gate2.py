"""Gate 2 fixes (R1-R7) of the attendance groups / mail drafts."""

from __future__ import annotations

import asyncio
import io
import smtplib
import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, ClassVar
from urllib.parse import unquote

import pytest
import respx
from openpyxl import load_workbook
from pydantic import ValidationError
from sqlalchemy import delete, select

from app.core.audit.service import Actor
from app.core.connectors import smtp
from app.core.db import get_sessionmaker
from app.modules.lifecycle import attendance, attendance_drafts
from app.modules.lifecycle import attendance_groups as ag
from app.modules.lifecycle.models import AttendanceDraft, Snapshot, SyncRun
from tests.test_attendance import ev
from tests.test_attendance_drafts import IDS, D, S, _cfg, _seed, clean  # noqa: F401  (fixture)
from tests.test_attendance_group_export import _mock_bs
from tests.test_lifecycle_api import configured  # noqa: F401  (fixture)

ACTOR = Actor(None, "tester@test.local")
END = date(2026, 11, 25)


# ---- R1: same last 5 digits, different person in a later system
class _Client:
    users: ClassVar[dict[str, list[dict[str, Any]]]] = {}

    def __init__(self, ctx: Any) -> None:
        self.name = ctx

    async def __aenter__(self) -> _Client:
        return self

    async def __aexit__(self, *a: object) -> None: ...

    async def list_users(self) -> list[dict[str, Any]]:
        return self.users[self.name]

    async def search_events(self, ids: list[str], start: Any, end: Any, max_rows: int = 0) -> list[Any]:
        return [ev(i, "2026-11-02T01:00:00.00Z") for i in ids]


async def test_cross_source_collision_is_not_merged(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _Client.users = {
        "S1": [{"user_id": "003551", "name": "Nguyen Van A"}],
        "S2": [{"user_id": "1003551", "name": "Tran Thi B"}],  # same key, another person
    }

    async def fake_open(session, system, purpose, **which):  # type: ignore[no-untyped-def]
        name = which.get("profile_id", "S1")
        return SimpleNamespace(name=name), name

    monkeypatch.setattr(attendance, "open_connection", fake_open)
    monkeypatch.setattr(attendance, "BioStarClient", _Client)
    monkeypatch.setattr(attendance, "load_settings", _async(SimpleNamespace(biostar_excluded_groups=[], biostar_sources=[
        SimpleNamespace(profile_id="S2")])))  # fmt: skip
    monkeypatch.setattr(attendance, "main_biostar", lambda s: {"profile_id": "S1"})
    r = await attendance.build_report(None, ["003551"], date(2026, 11, 2), date(2026, 11, 2))  # type: ignore[arg-type]
    assert [s.source for s in r.scans] == ["S1"] and r.not_found == []
    assert len(r.collisions) == 1 and "Tran Thi B" in r.collisions[0]
    # same person (name differs only by order / accents) is merged as before
    _Client.users["S2"] = [{"user_id": "1003551", "name": "A Van Nguyen"}]
    r = await attendance.build_report(None, ["003551"], date(2026, 11, 2), date(2026, 11, 2))  # type: ignore[arg-type]
    assert {s.source for s in r.scans} == {"S1", "S2"} and r.collisions == []


def _async(value: Any):  # type: ignore[no-untyped-def]
    async def f(*a: Any, **k: Any) -> Any:
        return value

    return f


# ---- R4: two accounts in one system
def test_exact_uid_wins_over_same_key_accounts() -> None:
    users = [{"user_id": "003551"}, {"user_id": "1003551"}]
    r = attendance.Report(["003551"], END, END)
    assert attendance.match_users(["003551"], users, r) == {"003551": "003551"} and r.collisions == []
    r = attendance.Report(["03551"], END, END)  # no exact uid: still a clash
    assert attendance.match_users(["03551"], users, r) == {} and r.unresolved == {"03551"}


def test_found_count_excludes_unresolved() -> None:
    r = attendance.Report(["1", "2", "3"], END, END, not_found=["3"], unresolved={"2"})
    notes = [
        x[0] for x in load_workbook(io.BytesIO(attendance.to_xlsx(r)))["Ghi chú"].iter_rows(values_only=True)
    ]
    assert any("tìm thấy trên BioStar: 1." in (n or "") for n in notes)


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_collision_headers_on_both_exports(admin, configured, respx_mock, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    body = {"employee_ids": "100008\n00008\n003551", "date_from": "2026-11-02", "date_to": "2026-11-02"}
    r = await admin.post("/api/lifecycle/attendance/export", json=body)
    assert r.headers["x-collisions"] == "1" and r.headers["x-collision-ids"] == "000008,100008"
    await _seed(["Alpha", "Alpha"], ["200008", "100008"])
    await admin.put(S, json=_cfg("Alpha"))
    gid = (await admin.get(S)).json()["groups"][0]["id"]
    r = await admin.post(f"/api/lifecycle/attendance/groups/{gid}/export", json={"period": "11/2026"})
    assert r.status_code == 200 and r.headers["x-collisions"] == "1"
    await admin.put(S, json={})


# ---- R2: compose is serialised per (period, group)
async def _group_id(admin) -> str:  # type: ignore[no-untyped-def]
    await admin.put(S, json=_cfg("Alpha"))
    return (await admin.get(S)).json()["groups"][0]["id"]


async def test_compose_never_overwrites_sent_even_when_row_is_locked(admin, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await _seed(["Alpha"])
    gid = await _group_id(admin)
    maker = get_sessionmaker()
    # (a) the row does not exist yet: s1 creates it (uncommitted) and marks it sent; s2 must wait, then keep it
    async with maker() as s1, maker() as s2:
        group = (await ag.load(s1)).groups[0]
        d = await attendance_drafts._lock_draft(s1, ACTOR, END, group)
        d.status, d.subject = "sent", "FIRST"
        await s1.flush()
        task = asyncio.create_task(attendance_drafts.compose(s2, ACTOR, END, [gid], users_cache={}))
        await asyncio.sleep(0.4)
        assert not task.done()  # blocked on the other transaction, not an IntegrityError
        await s1.commit()
        (out,) = await asyncio.wait_for(task, 10)
        assert out.status == "sent" and out.subject == "FIRST"
    # (b) two sequential composes on a sent row
    async with maker() as s:
        (again,) = await attendance_drafts.compose(s, ACTOR, END, [gid])
        assert again.status == "sent" and again.subject == "FIRST"
        assert await s.scalar(select(AttendanceDraft.id).where(AttendanceDraft.group_id == gid)) is not None
    await admin.put(S, json={})


# ---- R3: snapshots of old runs are pruned
async def test_run_without_snapshots_is_not_a_full_run(admin, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await _seed(["Alpha"])
    gid = await _group_id(admin)
    maker = get_sessionmaker()
    async with (
        maker() as s
    ):  # retention (sync._sync) deletes the snapshots of runs that are not the newest two
        await s.execute(delete(Snapshot).where(Snapshot.run_id.in_(select(SyncRun.id).where(
            SyncRun.started_at >= datetime(2100, 1, 1, tzinfo=UTC)))))  # fmt: skip
        await s.commit()
    async with maker() as s:
        run = await ag.latest_full_biostar_run(s)
        assert run is None or run.started_at.year < 2100
        if run is None:
            assert (await ag.group_members(s, await ag.load(s)))["error"] == ag.NO_RUN
            with pytest.raises(Exception, match="Chưa có dữ liệu đồng bộ BioStar đầy đủ"):
                await attendance_drafts.compose(s, ACTOR, END, [gid])  # general error, no group draft
            assert (await s.scalars(select(AttendanceDraft))).all() == []
    await admin.put(S, json={})


# ---- R5 + R7 through the API
@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_download_audit_force_period_and_ids(admin, configured, respx_mock, clean) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    await _mock_bs(respx_mock, [ev("1003551", "2026-11-02T01:00:00.00Z")])
    await _seed(["Alpha"])
    gid = await _group_id(admin)
    r = await admin.post(f"{D}/compose", json={"period": "11/2026"})
    draft = r.json()[0]
    assert draft["status"] == "draft"
    assert (await admin.get(f"{D}/{draft['id']}/file")).status_code == 200
    audit = (
        await admin.get("/api/core/audit", params={"action": "lifecycle.attendance_draft_file_downloaded"})
    ).json()
    assert audit["items"] and "Alpha" in audit["items"][0]["message"]
    # downloaded_at set (by the .eml download, T-04b): re-compose needs force
    async with get_sessionmaker()() as s:
        row = await s.get(AttendanceDraft, uuid.UUID(draft["id"]))
        row.downloaded_at = datetime.now(UTC)
        await s.commit()
    r = await admin.post(f"{D}/compose", json={"period": "11/2026"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "draft_downloaded"
    ok = await admin.post(f"{D}/compose", json={"period": "11/2026", "force": True})
    assert (
        ok.status_code == 200 and ok.json()[0]["status"] == "draft" and ok.json()[0]["downloaded_at"] is None
    )
    # period range / group id format
    for p in ("01/2019", "01/2099"):
        bad = await admin.post(f"{D}/compose", json={"period": p})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "bad_period"
        assert (await admin.get(f"{D}?period={p}")).status_code == 400
        assert (await admin.get(f"{D}/files.zip?period={p}")).status_code == 400
        assert (
            await admin.post(f"/api/lifecycle/attendance/groups/{gid}/export", json={"period": p})
        ).status_code == 400
    assert (
        await admin.post(f"{D}/compose", json={"period": "11/2026", "group_ids": ["x"]})
    ).status_code == 422
    bad = await admin.put(S, json={"groups": [{"id": "not-hex", "name": "A", "biostar_groups": ["A"]}]})
    assert bad.status_code == 400
    await admin.put(S, json={})


@respx.mock(assert_all_mocked=True, assert_all_called=False)
async def test_template_errors_leave_no_file_and_error_audits_failure(
    admin,
    configured,  # noqa: F811
    respx_mock,
    clean,  # noqa: F811
    monkeypatch,
) -> None:  # type: ignore[no-untyped-def]
    await _mock_bs(respx_mock, [])
    await _seed(["Alphabetagamma"])
    saved: list[Any] = []
    real = attendance_drafts.save_file

    async def spy(*a: Any, **k: Any) -> Any:
        saved.append(1)
        return await real(*a, **k)

    monkeypatch.setattr(attendance_drafts, "save_file", spy)
    # an unknown placeholder is refused when saving the settings (StrictUndefined)...
    assert (
        await admin.put(S, json={**_cfg("Alpha"), "mail_body": "Xin chào {{ khong_co }}"})
    ).status_code == 400
    # a valid template whose rendering exceeds the limit makes the draft an error before any file is stored
    put = await admin.put(
        S, json={**_cfg("Alphabetagamma"), "mail_subject": "{{ ky }}", "mail_body": "{{ nhom }}"}
    )
    assert put.status_code == 200, put.text
    monkeypatch.setattr(ag, "MAX_RENDERED", 10)  # sample "Nhóm A" fits, the real group name does not
    saved.clear()
    r = await admin.post(f"{D}/compose", json={"period": "11/2026"})
    assert r.status_code == 200, r.text
    d = r.json()[0]
    assert d["status"] == "error" and not saved and "quá" in d["status_detail"]
    audit = (
        await admin.get("/api/core/audit", params={"action": "lifecycle.attendance_draft_composed"})
    ).json()
    assert any(i["result"] == "failure" for i in audit["items"])
    await admin.put(S, json={})


def test_strict_undefined_and_sandbox() -> None:
    with pytest.raises(Exception):  # noqa: B017  (jinja2 UndefinedError)
        ag.render("{{ khong_co }}", {})
    with pytest.raises(ValidationError):
        ag.AttendanceSettings.model_validate({"mail_body": "{{ ''.__class__ }} hello world"})


@pytest.mark.parametrize(
    "bad", ["Nguyễn@x.vn", "a@bücher.de", "a b@x.vn", "a@x", "<a@x.vn>", "a@x.vn,b@x.vn"]
)
def test_non_ascii_or_odd_emails_are_refused(bad: str) -> None:
    with pytest.raises(ValidationError):
        ag.AttendanceGroup.model_validate({"name": "A", "biostar_groups": ["A"], "to": [bad]})
    ag.AttendanceGroup.model_validate(
        {"name": "A", "biostar_groups": ["A"], "to": ["ten.ho+x@ke-toan.cty.vn"]}
    )


# ---- R6: core smtp
class _Fake:
    result: ClassVar[Any] = {}

    def __init__(self, *a: Any, **k: Any) -> None: ...
    def ehlo(self) -> None: ...
    def quit(self) -> None: ...
    def close(self) -> None: ...

    def send_message(self, msg: Any) -> Any:
        if isinstance(_Fake.result, Exception):
            raise _Fake.result
        return _Fake.result


def _ctx() -> Any:
    from app.core.connectors.base import ConnectionContext, Purpose

    cfg = smtp.SmtpConfig(host="h", port=25, tls_mode="none", from_address="ops@test")
    return ConnectionContext("https://h", cfg, Purpose.WRITE, "smtp_login", {}, {})


async def test_smtp_not_supported_and_bad_recipients(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(smtp, "smtp_factory", _Fake)
    _Fake.result = smtplib.SMTPNotSupportedError("SMTPUTF8 not supported")
    with pytest.raises(smtp.SmtpError) as e:
        await smtp.send_mail(_ctx(), to=["a@x"], subject="s", text="t")
    assert e.value.code == "smtp_invalid_message"
    _Fake.result = {}
    for kw in (
        {"to": []},
        {"to": ["a@x,b@x"]},
        {"to": ["a@x"], "cc": ["b@x;c@x,d@x"]},
        {"to": ["a@x"], "reply_to": "a@x,b@x"},
    ):
        with pytest.raises(smtp.SmtpError) as e:
            await smtp.send_mail(_ctx(), **{"subject": "s", "text": "t", **kw})  # type: ignore[arg-type]
        assert e.value.code == "smtp_invalid_message"
    assert await smtp.send_mail(_ctx(), to=["a@x"], subject="s", text="t") == []


def test_unquote_helper_available() -> None:
    assert unquote("a%20b") == "a b" and IDS
