"""Phase 79 T-07: end-to-end dry run of the four lifecycle workflows through the real HTTP API and engine.

Every system is reached by its REAL client through ``open_connection`` (profile + Read credential in the test DB; the
Write credential is deliberately missing on AD / Exchange / Graph, so each of them must give a "will wait" warning):
SDP / BioStar / Graph over respx, AD over a fake ldap3 ``Connection``, Exchange over a fake pypsrp. Nothing may be
written to any of them. A Job is created with ``POST /api/lifecycle/jobs/dry-run`` and driven only with core API
calls (start, confirm, complete) plus the worker's ``pump``, one HTTP request per action (K4).

Assumptions are listed in the docstring of each case."""

from __future__ import annotations

import io
import re
import shutil
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, ClassVar

import httpx
import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.core.connectors import active_directory as ad
from app.core.db import get_sessionmaker
from app.core.documents.models import Document
from app.core.timeutil import today_vn
from app.core.workflow import engine
from app.core.workflow.models import Job, JobEvent
from app.modules.lifecycle.models import AssetMovement, LifecycleRequest
from app.modules.lifecycle.settings import AllocationMatrix, MatrixLevel, OuRule
from tests.test_dryrun_api import SUP, URL, _put_settings, env  # noqa: F401  (fixture)
from tests.test_dryrun_e2e_title_change import tidy  # noqa: F401  (fixture)
from tests.test_dryrun_guards_ad_exchange import FakePS, fake_ps  # noqa: F401  (fixture)
from tests.test_dryrun_guards_http import TENANT, TOKEN_URL, G
from tests.test_workflows import run_worker, systems  # noqa: F401  (fixture)

BASE = "OU=Users,DC=corp,DC=local"
SALES, IT_OU = f"OU=Sales,{BASE}", f"OU=IT,{BASE}"
BAN, RETAINED = f"OU=Ban_Users,{BASE}", f"OU=Retained,{BASE}"
G_SALES, G_IT, G_SHARED = (f"CN={n},OU=Groups,{BASE}" for n in ("G-Sales", "G-IT", "G-Shared"))
BINH_DN = f"CN=Phạm Thị Bình,{SALES}"
GUID = "11111111-2222-3333-4444-555555555555"
SKU_E3, SKU_F1 = "aaaaaaaa-0000-0000-0000-000000000001", "aaaaaaaa-0000-0000-0000-000000000002"
UPN = "binh.pt@corp.vn"
needs_soffice = pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")


# ------------------------------------------------------------------------------------------------- fakes
class Ldap:
    """The directory behind the fake ldap3 Connection; every write command lands in ``writes`` (must stay empty)."""

    entries: ClassVar[dict[str, dict[str, Any]]] = {}
    writes: ClassVar[list[str]] = []

    @classmethod
    def reset(cls) -> None:
        cls.entries, cls.writes = {}, []
        for ou in (BASE, SALES, IT_OU, BAN, RETAINED):
            cls.put(ou)
        for g in (G_SALES, G_IT, G_SHARED):
            cls.put(g, objectClass=["top", "group"], adminCount=0)

    @classmethod
    def put(cls, dn: str, **attrs: Any) -> None:
        cls.entries[dn.lower()] = {"dn": dn, "attributes": attrs}

    @classmethod
    def user(cls, dn: str = BINH_DN, **kw: Any) -> None:
        cls.put(dn, **{
            "sAMAccountName": "binh.pt", "userPrincipalName": UPN, "displayName": "Phạm Thị Bình",
            "employeeID": "002100", "userAccountControl": 512, "memberOf": [G_SALES], "title": "Staff",
            "department": "Sales", **kw,
        })  # fmt: skip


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
            hits = [Ldap.entries[base.lower()]] if base.lower() in Ldap.entries else []
        else:
            terms = re.findall(r"\((employeeID|sAMAccountName|userPrincipalName|mail)=([^)]*)\)", flt)
            hits = [
                e for e in Ldap.entries.values() if any(str(e["attributes"].get(k)) == v for k, v in terms)
            ]
        self.result = {"result": 0 if hits or search_scope != "BASE" else 32}
        self.response = [
            {
                "type": "searchResEntry",
                "dn": e["dn"],
                "attributes": {a: e["attributes"][a] for a in attributes if a in e["attributes"]}
                | ({"distinguishedName": e["dn"]} if "distinguishedName" in attributes else {}),
            }
            for e in hits
        ]
        return True

    def _w(self, name: str, *a: Any, **kw: Any) -> bool:
        Ldap.writes.append(name)
        return True

    add = modify = modify_dn = delete = extended = lambda self, *a, **kw: self._w("write", *a, **kw)


class Entra:
    """Microsoft Graph on respx: reads only. Any other method is caught by ``non_get`` (and 404s here)."""

    def __init__(self) -> None:
        self.users: list[dict[str, Any]] = []

    def user(self, **kw: Any) -> dict[str, Any]:
        u = {"id": GUID, "employeeId": "002100", "userPrincipalName": UPN, "displayName": "Phạm Thị Bình",
             "mail": UPN, "accountEnabled": True, "assignedLicenses": [], "licenseAssignmentStates": [], **kw}  # fmt: skip
        self.users.append(u)
        return u

    def install(self, r: Any) -> None:
        r.post(TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        )
        sku = lambda k: {"skuId": k, "skuPartNumber": "X", "prepaidUnits": {"enabled": 5}, "consumedUnits": 1}  # noqa: E731
        r.get(f"{G}/subscribedSkus").mock(
            return_value=httpx.Response(200, json={"value": [sku(SKU_E3), sku(SKU_F1)]})
        )

        def listing(request: httpx.Request) -> httpx.Response:
            m = re.search(
                r"(employeeId|userPrincipalName) eq '([^']*)'", request.url.params.get("$filter", "")
            )
            hits = [u for u in self.users if m and str(u.get(m.group(1))).lower() == m.group(2).lower()]
            return httpx.Response(200, json={"value": hits})

        def one(request: httpx.Request, uid: str) -> httpx.Response:
            u = next((u for u in self.users if u["id"] == uid), None)
            return (
                httpx.Response(200, json=u)
                if u
                else httpx.Response(404, json={"error": {"code": "NotFound"}})
            )

        r.get(f"{G}/users").mock(side_effect=listing)
        r.get(url__regex=rf"{re.escape(G)}/users/(?P<uid>[0-9a-f-]{{36}})(\?|$)").mock(side_effect=one)
        r.get(f"{G}/directory/deletedItems/microsoft.graph.user").mock(
            return_value=httpx.Response(200, json={"value": []})
        )
        r.get(url__regex=rf"{re.escape(G)}/directory/deletedItems/[0-9a-f-]+$").mock(return_value=httpx.Response(404, json={}))  # fmt: skip


def non_get(router: Any) -> list[str]:
    """Every request that could change something: not GET, other than token / BioStar login+logout / events search."""
    return [
        f"{c.request.method} {c.request.url.path}"
        for c in router.calls
        if c.request.method != "GET"
        and not c.request.url.path.endswith(("/login", "/logout", "/token", "/events/search"))
    ]


async def profile(
    admin, system_type: str, name: str, url: str, config: dict, auth: str, public: dict, secrets: dict
) -> str:  # type: ignore[no-untyped-def,type-arg]
    p = (await admin.post("/api/core/connections", json={"system_type": system_type, "name": name, "base_url": url, "config": config})).json()  # fmt: skip
    assert "id" in p, p
    r = await admin.put(  # a Read credential only: Write is missing on purpose (a dry run never decrypts it)
        f"/api/core/connections/{p['id']}/credentials/read",
        json={"auth_type": auth, "public": public, "secrets": secrets, "expires_at": "2099-01-01T00:00:00Z"},
    )
    assert r.status_code in (200, 201), r.text
    return p["id"]


def matrix() -> dict[str, Any]:
    levels = [
        MatrixLevel(name="Staff", titles=["Staff"], license_skus=[SKU_F1], license_names=["F1"]),
        MatrixLevel(name="Manager", titles=["Manager"], license_skus=[SKU_E3], license_names=["E3"]),
    ]
    return AllocationMatrix(levels=levels, cells=[[], []]).model_dump(mode="json")


@pytest.fixture
async def world(env, admin, client, respx_mock, systems, fake_ps, monkeypatch):  # type: ignore[no-untyped-def]  # noqa: F811
    """Real clients everywhere; Microsoft on; dry run on; supervisor logged in. Removed by `env` / `tidy`."""
    Ldap.reset()
    monkeypatch.setattr(ad, "Connection", FakeConn)

    def invoke(self: Any) -> list[Any]:  # Exchange: every Get-* finds nothing
        FakePS.calls.append((self.cmd, self.params))
        return []

    monkeypatch.setattr(FakePS, "invoke", invoke)
    entra = Entra()
    entra.install(respx_mock)
    pw = {"username_password": {"public": {"username": "svc@corp.local"}, "secrets": {"password": "p"}}}["username_password"]  # fmt: skip
    ids = {
        "ad_profile_id": await profile(
            admin,
            "active_directory",
            "AD E2E",
            "ldaps://dc.corp.local:636",
            {"base_dn": "DC=corp,DC=local"},
            "username_password",
            **pw,
        ),
        "exchange_profile_id": await profile(
            admin, "exchange", "EX E2E", "https://ex.corp.local/PowerShell", {}, "username_password", **pw
        ),
        "graph_profile_id": await profile(
            admin,
            "msgraph",
            "GRAPH E2E",
            G,
            {"tenant_id": TENANT},
            "oauth2_client_credentials",
            {"client_id": "99999999-2222-3333-4444-555555555555"},
            {"client_secret": "s"},
        ),
    }
    values = (await admin.get("/api/lifecycle/settings")).json()["values"]
    await _put_settings(
        admin, values, **ids, microsoft_enabled=True, upn_domain="corp.vn", ad_base_ou=BASE, ad_default_ou=SALES,
        ad_ban_ou=BAN, ad_retained_ou=RETAINED, mailbox_retention_days=90, remote_routing_domain="corp.mail.onmicrosoft.com",
        allocation_matrix=matrix(), biostar_access_group_ids=["7"],
        ad_ou_map=[
            OuRule(department="Sales", ou=SALES, groups=[G_SALES, G_SHARED], biostar_access_group_ids=["1"]).model_dump(mode="json"),
            OuRule(department="IT", ou=IT_OU, groups=[G_IT, G_SHARED], biostar_access_group_ids=["8"]).model_dump(mode="json"),
        ],
        dry_run_enabled=True,
    )  # fmt: skip
    sup = await client.login(SUP)
    async with get_sessionmaker()() as s:
        before = SimpleNamespace(
            jobs=set(
                (await s.scalars(select(Job.id))).all()
            ),  # the dry-run filter hides dry Jobs: only real ones
            docs=await s.scalar(select(func.count()).select_from(Document)),
            movements=await s.scalar(select(func.count()).select_from(AssetMovement)),
        )
    return SimpleNamespace(sup=sup, admin=admin, entra=entra, ldap=Ldap, ps=FakePS, sdp=systems, http=respx_mock, before=before)  # fmt: skip


async def set_request(rid: str, **kw: Any) -> None:
    async with get_sessionmaker()() as s:
        req = await s.get(LifecycleRequest, rid)
        assert req is not None
        for k, v in kw.items():
            setattr(req, k, v)
        await s.commit()


async def add_request(w, rid: str, kind: str, emp: str, name: str, fields: dict[str, Any], days: int) -> None:  # type: ignore[no-untyped-def]
    w.sdp.requests[rid] = "Open"
    async with get_sessionmaker()() as s:
        s.add(LifecycleRequest(
            id=rid, display_id=f"79{rid[-2:]}", subject=f"RTR {kind}", employee_id=emp, full_name=name,
            change_type_raw=kind, kind=kind, effective_date=today_vn() + timedelta(days=days), fields=fields,
            parse_errors=[], description_text="",
        ))  # fmt: skip
        await s.commit()


# ------------------------------------------------------------------------------------------------- driving
MANUAL: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "account_plan": lambda st: {"sam": st["output"]["proposed_sam"]},
    "it_handover": lambda st: {"installed": st["output"]["software"]},
    "transfer_assets": lambda st: {"acknowledged": True},
    "collect_assets": lambda st: {"assets": [{"id": "5002", "condition": "good", "note": ""}]},
}


async def create(w, request_id: str) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = await w.sup.post(URL, json={"request_id": request_id})
    assert r.status_code == 201, r.text
    assert r.json()["warnings"] == [] and r.json()["status"] == "draft" and r.json()["dry_run"] is True
    return r.json()


async def start_and_drive(
    w, j: dict[str, Any], data: dict[str, dict[str, Any]] | None = None
) -> tuple[dict[str, Any], list[str]]:  # type: ignore[no-untyped-def]
    """Start, then act like the person (confirm / complete one step per request) between worker pumps."""
    jid, log = j["id"], []
    r = await w.sup.post(f"/api/core/jobs/{jid}/start", json={"version": j["version"]})
    assert r.status_code == 200, r.text
    for _ in range(80):
        await run_worker()
        cur = (await w.sup.get(f"/api/core/jobs/{jid}")).json()
        if cur["status"] in ("completed", "failed", "cancelled"):
            return cur, log
        st = next((s for s in cur["steps"] if s["status"] not in ("done", "skipped")), None)
        assert st is not None, cur["status"]
        assert st["status"] != "verify", f"dry run must self-verify: {st['key']}"
        if st["status"] == "waiting" and st["requires_confirm"] and not st["confirmed_at"]:
            r = await w.sup.post(
                f"/api/core/jobs/{jid}/steps/{st['key']}/confirm", json={"typed": cur["subject_key"]}
            )
            log.append(f"confirm {st['key']}")
        elif st["status"] == "waiting" and st["kind"] == "manual":
            body = {**(MANUAL.get(st["key"], lambda _s: {})(st)), **(data or {}).get(st["key"], {})}
            r = await w.sup.post(f"/api/core/jobs/{jid}/steps/{st['key']}/complete", json={"data": body})
            log.append(f"manual {st['key']}")
        else:
            continue  # an automatic step retries on the next pump
        assert r.status_code == 200, (st["key"], r.text)
    raise AssertionError([(s["key"], s["status"], s["message"]) for s in cur["steps"]])


async def effects(w, jid: str) -> dict[str, list[dict[str, Any]]]:  # type: ignore[no-untyped-def]
    rep = (await w.sup.get(f"/api/core/jobs/{jid}/dry-run-report")).json()
    return {g["system"]: g["effects"] for g in rep["systems"]}


def ops(effs: list[dict[str, Any]], *kinds: str) -> list[str]:
    return [e["op"] for e in effs if e["kind"] in (kinds or ("write", "assumption"))]


async def assert_nothing_real(w, jid: str) -> None:  # type: ignore[no-untyped-def]
    """The shared invariants of every case: not one write left the process, nothing real or child was created."""
    assert non_get(w.http) == [], non_get(w.http)  # SDP, BioStar and Graph
    assert w.ldap.writes == [] and w.sdp.calls == []
    assert all(c.startswith("Get-") for c, _ in w.ps.calls), w.ps.calls
    assert len(w.http.calls) > 0
    async with get_sessionmaker()() as s:
        assert set((await s.scalars(select(Job.id))).all()) == w.before.jobs  # no real Job appeared
        assert await s.scalar(select(func.count()).select_from(Document)) == w.before.docs  # no Document
        assert (
            await s.scalar(select(func.count()).select_from(AssetMovement)) == w.before.movements
        )  # no ledger
        others = (await s.scalars(select(Job.id).where(Job.dry_run.is_(True), Job.id != jid).execution_options(include_dry_run=True))).all()  # fmt: skip
        assert others == []  # no dry-run child Job either
        msgs = list(await s.scalars(select(JobEvent.message).where(JobEvent.job_id == jid)))
    assert msgs and all(m.startswith("[CHẠY THỬ]") for m in msgs), [
        m for m in msgs if not m.startswith("[CHẠY THỬ]")
    ]
    rep = await w.sup.get(f"/api/core/jobs/{jid}/dry-run-report")
    assert rep.status_code == 200 and rep.json()["job"]["dry_run"] is True
    for system, effs in (
        await effects(w, jid)
    ).items():  # Write credential missing on purpose -> a warning per system
        if system in ("active_directory", "exchange", "msgraph") and ops(effs, "write"):
            assert any("quyền ghi" in e["note"] for e in effs if e["kind"] == "warning"), system
    x = await w.sup.get(f"/api/core/jobs/{jid}/dry-run-report.xlsx")
    assert x.status_code == 200 and load_workbook(io.BytesIO(x.content)).active.max_row > 1


def assert_done(j: dict[str, Any]) -> None:
    assert j["status"] == "completed", [(s["key"], s["status"], s["message"]) for s in j["steps"] if s["status"] not in ("done", "skipped")]  # fmt: skip
    assert all(s["status"] in ("done", "skipped") for s in j["steps"])


async def warnings_of(w, jid: str) -> str:  # type: ignore[no-untyped-def]
    return " | ".join(
        e["note"] for effs in (await effects(w, jid)).values() for e in effs if e["kind"] == "warning"
    )


# ------------------------------------------------------------------------------------------------- cases
def leaver(w, licenses: list[str] | None = None) -> None:  # type: ignore[no-untyped-def]
    """Phạm Thị Bình (002100): enabled AD account in Sales, Entra user (optionally with direct licenses)."""
    w.ldap.user()
    w.entra.user(
        assignedLicenses=[{"skuId": k} for k in licenses or []],
        licenseAssignmentStates=[{"skuId": k, "assignedByGroup": None} for k in licenses or []],
    )


def step_of(j: dict[str, Any], key: str) -> dict[str, Any]:
    return next(s for s in j["steps"] if s["key"] == key)


async def test_onboard_end_to_end(world) -> None:  # type: ignore[no-untyped-def]
    """Assumes: the Entra user / SDP user of the new AD account appear by sync (assumption effects); the device
    enrolment at BioStar is assumed; the SDP technician key of the supervisor is missing (warning on SDP)."""
    w = world
    w.ldap.user(dn=f"CN=Sếp,{SALES}", employeeID="000100", sAMAccountName="sep", displayName="Sếp")
    await set_request("9101", fields={"department": "Kinh Doanh", "job_title": "Manager"})
    j = await create(w, "9101")
    asset = {"id": "5001", "name": "HSC-LT-5001", "tag": "LT5001", "product_type": "Laptop"}
    r = await w.sup.put(
        f"/api/lifecycle/jobs/{j['id']}/params", json={"version": j["version"], "assets": [asset]}
    )
    assert r.status_code == 200, r.text
    done, log = await start_and_drive(w, r.json())
    jid = j["id"]
    assert_done(done)
    assert log == ["manual account_plan", "confirm ad_account", "manual biostar_enroll", "manual it_handover", "manual rtr_checklist"]  # fmt: skip
    assert [s["key"] for s in done["steps"]] == [
        "check_request", "account_plan", "ad_account", "m365_license", "find_sdp_user", "assign_assets",
        "biostar_user", "biostar_enroll", "it_handover", "handover_doc", "rtr_checklist", "close_request",
    ]  # fmt: skip
    eff = await effects(w, jid)
    dn = f"CN=Nguyễn Văn An,{SALES}"
    # AD: the account is created disabled, gets a (hidden) password, must change it, then is enabled
    assert ops(eff["active_directory"], "write") == ["add", "modify", "modify", "modify"]
    add, pwd, must_change, enable = (e for e in eff["active_directory"] if e["kind"] == "write")
    assert add["target"] == dn and add["payload"]["attributes"]["employeeID"] == "003551"
    assert add["payload"]["attributes"]["userAccountControl"] == 514 and "userPassword" not in add["payload"]["attributes"]  # fmt: skip
    assert pwd["payload"]["changes"]["unicodePwd"] == "[ẩn]"  # the password never reaches the report
    assert must_change["payload"]["changes"] == {"pwdLastSet": [["MODIFY_REPLACE", [0]]]}
    assert enable["payload"]["changes"] == {"userAccountControl": [["MODIFY_REPLACE", [512]]]}
    assert ops(eff["exchange"], "write") == ["Enable-RemoteMailbox"] and eff["exchange"][-1]["target"] == dn
    # Entra: assumed sync created the user; license + usage location written for the FAKE id; mailbox assumed
    gid = next(e["target"] for e in eff["msgraph"] if e["op"] == "provision_plan").rsplit("/", 1)[1]
    assert ops(eff["msgraph"], "assumption") == ["POST /users", "provision_plan"]
    assert ops(eff["msgraph"], "write") == [f"PATCH /users/{gid}", f"POST /users/{gid}/assignLicense"]
    lic = next(e for e in eff["msgraph"] if e["op"].endswith("/assignLicense"))
    assert [a["skuId"] for a in lic["payload"]["json"]["addLicenses"]] == [SKU_E3]
    assert gid != GUID  # the fake id, never a real object
    assert ops(eff["sdp"], "write") == ["PUT /api/v3/assets/5001", "POST /api/v3/requests/9101/notes", "PUT /api/v3/requests/9101"]  # fmt: skip
    assert ops(eff["sdp"], "assumption") == ["POST /api/v3/users", "attach_document"]
    assert ops(eff["biostar"], "write") == ["POST /api/users"] and ops(eff["biostar"], "assumption") == [
        "enroll"
    ]
    assert ops(eff["lifecycle"], "assumption") == [
        "document"
    ]  # no child Job is scheduled, only the record is assumed
    # the handover record: a preview step output, no Document row (assert_nothing_real counts them)
    doc = step_of(done, "handover_doc")
    assert doc["output"]["number"] == "DRY RUN" and "document_id" not in doc["output"]
    assert doc["output"]["dry_run_document"]["data"]["assets"][0]["tag"] == "LT5001"
    if shutil.which("soffice"):
        pdf = await w.sup.get(f"/api/lifecycle/jobs/{jid}/dry-run-document/handover_doc.pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    await assert_nothing_real(w, jid)


async def test_offboard_keep_mailbox_end_to_end(world) -> None:  # type: ignore[no-untyped-def]
    """Assumes: the Entra sync of the disabled flag happens (assumption), the child Job is only SCHEDULED (assumption)."""
    w = world
    leaver(w)
    j = await create(w, "9102")
    r = await w.sup.put(f"/api/lifecycle/jobs/{j['id']}/params", json={"version": j["version"], "mailbox_handover": True})  # fmt: skip
    assert r.status_code == 200, r.text
    done, log = await start_and_drive(w, r.json())
    jid = j["id"]
    assert_done(done)
    assert log == ["confirm account_disable", "confirm biostar_offboard", "manual mailbox_handover", "confirm ad_move_ban", "manual collect_assets", "manual rtr_checklist"]  # fmt: skip
    assert step_of(done, "account_disable")["attempts"] == 1  # N3: done on the first run, no "waiting" round
    eff = await effects(w, jid)  # a fresh request: effects (and their assumption flag) come back from the DB
    assert ops(eff["biostar"], "write") == ["PUT /api/users/002100"]
    assert eff["biostar"][0]["payload"]["json"]["User"] == {"disabled": "true", "access_groups": []}
    assert ops(eff["active_directory"], "write") == ["modify", "modify", "modify", "modify_dn"]
    assert (
        next(e for e in eff["active_directory"] if e["op"] == "modify_dn")["payload"]["new_superior"]
        == RETAINED
    )  # the OU that keeps the mailbox
    assert [e["payload"]["changes"] for e in eff["active_directory"] if e["op"] == "modify"] == [{"userAccountControl": [["MODIFY_REPLACE", [514]]]}, {"unicodePwd": "[ẩn]"}, {"unicodePwd": "[ẩn]"}]  # fmt: skip
    gx = [e for e in eff["msgraph"] if e["kind"] != "warning"]
    assumed = [e for e in gx if e["kind"] == "assumption"]
    assert [(e["op"], e["payload"]) for e in assumed] == [
        (f"PATCH /users/{GUID}", {"accountEnabled": False})
    ]  # exactly one
    assert [e["op"] for e in gx if e["kind"] == "write"] == [f"POST /users/{GUID}/revokeSignInSessions"] * 2
    assert [e["step_key"] for e in assumed] == ["account_disable"]
    assert ops(eff["lifecycle"], "assumption") == ["schedule_job", "document"]
    sched = next(e for e in eff["lifecycle"] if e["op"] == "schedule_job")
    assert sched["payload"]["workflow"] == "lifecycle.mailbox_release" and sched["note"].startswith("Khi chạy thật: tạo Job")  # fmt: skip
    assert "deleted_user" not in ops(
        eff["msgraph"], "assumption"
    )  # the mailbox is kept: Entra keeps the user
    assert ops(eff["sdp"], "write") == ["PUT /api/v3/assets/5002", "POST /api/v3/requests/9102/notes", "PUT /api/v3/requests/9102"]  # fmt: skip
    assert w.sdp.assets["5002"]["state"]["name"] == "In Use"  # the fake SDP itself never changed
    assert w.ldap.entries[BINH_DN.lower()]["attributes"]["userAccountControl"] == 512
    await assert_nothing_real(w, jid)


async def test_offboard_without_mailbox_end_to_end(world) -> None:  # type: ignore[no-untyped-def]
    """Assumes: moving to Ban_Users makes Entra delete the user (assumption `deleted_user`)."""
    w = world
    leaver(w)
    j = await create(w, "9102")
    done, log = await start_and_drive(w, j)
    jid = j["id"]
    assert_done(done)
    assert "confirm ad_move_ban" in log and step_of(done, "ad_move_ban")["output"]["ou"] == BAN
    eff = await effects(w, jid)
    assert ops(eff["active_directory"], "write") == ["modify", "modify", "modify", "modify_dn"]
    assert (
        next(e for e in eff["active_directory"] if e["op"] == "modify_dn")["payload"]["new_superior"] == BAN
    )
    assert [(e["op"], e["target"]) for e in eff["msgraph"] if e["kind"] == "assumption"] == [
        (f"PATCH /users/{GUID}", f"/users/{GUID}"),
        ("deleted_user", GUID),
    ]
    assert ops(eff["lifecycle"], "assumption") == ["document"]  # no schedule_job: nothing is kept
    assert step_of(done, "ad_move_ban")["attempts"] == 1
    await assert_nothing_real(w, jid)


async def test_offboard_closed_request_warns_and_completes(world) -> None:  # type: ignore[no-untyped-def]
    """P1: a closed request only warns in a dry run; close_request assumes (never PUTs) the status change."""
    w = world
    leaver(w)
    w.sdp.requests["9102"] = "Closed"
    j = await create(w, "9102")
    done, _ = await start_and_drive(w, j)
    jid = j["id"]
    assert_done(done)
    assert "Closed" in await warnings_of(w, jid)
    eff = await effects(w, jid)
    assert "PUT /api/v3/requests/9102" not in ops(eff["sdp"], "write")
    assert any(e["note"] == "Khi chạy thật: request đã đóng – không đổi trạng thái." for e in eff["sdp"])
    await assert_nothing_real(w, jid)


async def test_transfer_end_to_end(world) -> None:  # type: ignore[no-untyped-def]
    """Assumes: effective date is today; BioStar groups come from the OU rules (1 = Sales, 8 = IT) plus global 7."""
    w = world
    leaver(w, [SKU_F1])
    await add_request(w, "9103", "transfer", "002100", "Phạm Thị Bình", {"department": "IT", "job_title": "Manager", "old": {"department": "Sales"}}, 0)  # fmt: skip
    j = await create(w, "9103")
    done, log = await start_and_drive(w, j)
    jid = j["id"]
    assert_done(done)
    assert log == ["manual transfer_plan", "confirm ad_transfer", "confirm m365_relicense", "confirm biostar_transfer", "manual transfer_assets", "manual rtr_checklist"]  # fmt: skip
    eff = await effects(w, jid)
    ad_fx = [(e["op"], e["target"], e["payload"]) for e in eff["active_directory"] if e["kind"] == "write"]
    assert [(o, t) for o, t, _ in ad_fx] == [
        ("member_add", G_IT), ("member_add", G_SHARED), ("modify", BINH_DN), ("modify_dn", BINH_DN), ("member_remove", G_SALES),
    ]  # fmt: skip
    assert ad_fx[2][2]["changes"] == {"title": [["MODIFY_REPLACE", ["Manager"]]], "department": [["MODIFY_REPLACE", ["IT"]]]}  # fmt: skip
    assert ad_fx[3][2]["new_superior"] == IT_OU
    assert ad_fx[4][2]["member"] == f"CN=Phạm Thị Bình,{IT_OU}"  # the removal follows the entry to its new DN
    (lic,) = [e for e in eff["msgraph"] if e["kind"] == "write"]
    assert lic["op"] == f"POST /users/{GUID}/assignLicense"
    assert [a["skuId"] for a in lic["payload"]["json"]["addLicenses"]] == [SKU_E3]
    assert lic["payload"]["json"]["removeLicenses"] == [SKU_F1]
    assert [e["kind"] for e in eff["msgraph"] if e["kind"] == "assumption"] == []
    assert ops(eff["biostar"]) == ["PUT /api/users/002100"]
    assert eff["biostar"][0]["payload"]["json"]["User"] == {"access_groups": [{"id": "7"}, {"id": "8"}]}
    assert w.sdp.bs_users["002100"]["access_groups"] == [
        {"id": "1", "name": "HCM"}
    ]  # the fake BioStar user is untouched
    assert w.ldap.entries[BINH_DN.lower()]["attributes"]["memberOf"] == [G_SALES]
    await assert_nothing_real(w, jid)


async def test_title_change_with_license_ticks_and_idempotent_retry(world) -> None:  # type: ignore[no-untyped-def]
    """Ticks 1 add (E3) + 1 remove (F1). Then the licence step is run AGAIN through the engine (retry): the overlay
    sees the first run's effect, so no second assignLicense / remove is recorded (L5)."""
    w = world
    leaver(w, [SKU_F1])
    await add_request(w, "9104", "title_change", "002100", "Phạm Thị Bình", {"job_title": "Manager"}, 30)
    j = await create(w, "9104")
    plan = {"transfer_plan": {"add_licenses": [SKU_E3], "remove_licenses": [SKU_F1]}}
    done, log = await start_and_drive(w, j, plan)
    jid = j["id"]
    assert_done(done)
    assert log == ["manual transfer_plan", "confirm ad_transfer", "confirm m365_relicense", "manual transfer_assets", "manual rtr_checklist"]  # fmt: skip
    eff = await effects(w, jid)
    assert [(e["op"], e["payload"]["changes"]) for e in eff["active_directory"] if e["kind"] == "write"] == [("modify", {"title": [["MODIFY_REPLACE", ["Manager"]]]})]  # fmt: skip
    (lic,) = [e for e in eff["msgraph"] if e["kind"] == "write"]
    assert lic["op"] == f"POST /users/{GUID}/assignLicense"
    assert [a["skuId"] for a in lic["payload"]["json"]["addLicenses"]] == [SKU_E3]
    assert lic["payload"]["json"]["removeLicenses"] == [SKU_F1]
    assert "biostar" not in eff  # a title change never touches BioStar
    # retry: put the step back and let the worker run it again
    async with get_sessionmaker()() as s:
        job = await engine.get_job(s, jid, for_update=True, include_dry_run=True)
        st = next(x for x in job.steps if x.key == "m365_relicense")
        st.status, job.status = "pending", "running"
        await s.commit()
    for _ in range(3):
        await run_worker()
    again = (await w.sup.get(f"/api/core/jobs/{jid}")).json()
    assert_done(again)
    assert step_of(again, "m365_relicense")["attempts"] == 2  # it really ran twice ...
    eff2 = await effects(w, jid)
    assert [e["op"] for e in eff2["msgraph"] if e["kind"] == "write"] == [f"POST /users/{GUID}/assignLicense"]  # ... without writing again  # fmt: skip
    await assert_nothing_real(w, jid)


async def test_offboard_ban_ou_missing_fails_like_the_real_run(world) -> None:  # type: ignore[no-untyped-def]
    """Assumes: a missing Ban_Users OU must fail at ad_move_ban (a real modify_dn would be refused by AD)."""
    w = world
    leaver(w)
    del w.ldap.entries[BAN.lower()]
    j = await create(w, "9102")
    done, _ = await start_and_drive(w, j)
    assert done["status"] == "failed"
    st = step_of(done, "ad_move_ban")
    assert st["status"] == "failed" and st["message"] == f"Không tìm thấy OU {BAN} trên AD."
    eff = await effects(w, j["id"])
    assert ops(eff["active_directory"], "write") == ["modify"] * 3  # disable + passwords: no move recorded
    assert "deleted_user" not in ops(eff["msgraph"], "assumption")
    await assert_nothing_real(w, j["id"])


async def test_offboard_account_already_disabled_waits_then_fails(world) -> None:  # type: ignore[no-untyped-def]
    """Assumes: AD was disabled before the Job (a stuck real Job) and Entra still enabled -> a real run would wait
    for Entra Connect; the dry run must NOT assume the sync, it stops after DRY_MAX_WAITS (3) runs."""
    w = world
    leaver(w)
    w.ldap.user(userAccountControl=514)
    j = await create(w, "9102")
    done, _ = await start_and_drive(w, j)
    assert done["status"] == "failed"
    st = step_of(done, "account_disable")
    assert st["status"] == "failed" and st["attempts"] == 3
    assert st["message"].startswith("Khi chạy thật sẽ phải chờ: Chờ Entra Connect đồng bộ trạng thái vô hiệu")
    eff = await effects(w, j["id"])
    # nothing left to disable; the password reset still happens, once across the three runs
    assert [list(e["payload"]["changes"]) for e in eff["active_directory"] if e["kind"] == "write"] == [["unicodePwd"]] * 2  # fmt: skip
    assert ops(eff["msgraph"], "assumption") == []  # the sync is not assumed
    await assert_nothing_real(w, j["id"])
