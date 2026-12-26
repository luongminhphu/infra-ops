"""Microsoft Graph (app-only, OAuth2 client credentials): licences, usage location, sign-in sessions.

Certificate (client assertion) auth is not offered: it needs JWT signing; add it when required.
"""

from __future__ import annotations

import base64
import json
import re
import time
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.core.connectors import dryrun, http
from app.core.connectors.base import (
    ConnectionContext,
    ConnectorType,
    PermissionCheck,
    TestReport,
    TestStep,
)
from app.core.connectors.netcheck import check_reachability
from app.core.connectors.registry import register

SCOPE = "https://graph.microsoft.com/.default"
# Fixed (global cloud only, like SCOPE): the client secret and tokens must never go to a configured host.
AUTHORITY = "https://login.microsoftonline.com"
BASE_URL = "https://graph.microsoft.com/v1.0"
USER_SELECT = "id,userPrincipalName,displayName,accountEnabled,mail,usageLocation,assignedLicenses,licenseAssignmentStates,employeeId,provisionedPlans"
_GUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
_EMP = re.compile(r"^\d{1,20}$")

HINTS = {
    400: "Yêu cầu không hợp lệ; kiểm tra dữ liệu gửi lên Microsoft Graph.",
    401: "Token bị từ chối; kiểm tra tenant, client ID và client secret.",
    403: "Ứng dụng Entra chưa được cấp quyền (API permissions) và admin consent cho thao tác này.",
    404: "Không tìm thấy đối tượng trên Microsoft Graph.",
    429: "Microsoft Graph đang giới hạn tốc độ; thử lại sau.",
}


class MsGraphConfig(BaseModel):
    tenant_id: str = Field(title="Tenant ID", pattern=_GUID, description="Directory (tenant) ID dạng GUID.")
    timeout_seconds: float = Field(20.0, title="Timeout (giây)", ge=5, le=120)


class MsGraphError(http.ConnectorHttpError):
    pass


def token_roles(token: str) -> list[str] | None:
    """Read the ``roles`` claim without verifying the token (display only). None when unreadable."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        roles = claims.get("roles", [])
        return [str(r) for r in roles] if isinstance(roles, list) else None
    except (IndexError, ValueError):
        return None


def check_base_url(url: str) -> None:
    if url.rstrip("/") != BASE_URL:
        raise MsGraphError("Địa chỉ Microsoft Graph không hợp lệ.", hint=f"Dùng đúng {BASE_URL}")


class GraphClient:
    def __init__(self, ctx: ConnectionContext) -> None:
        self.ctx = ctx
        self.config: MsGraphConfig = ctx.config  # type: ignore[assignment]
        check_base_url(ctx.base_url)
        timeout = min(ctx.timeout, self.config.timeout_seconds)
        self._client = http.make_client(
            ctx.base_url,
            verify=True,
            timeout=timeout,
            dry_run_reads=(lambda m, p: m == "GET") if ctx.dry_run else None,
        )
        self._auth = http.make_client(
            AUTHORITY,
            verify=True,
            timeout=timeout,
            dry_run_reads=(lambda m, p: m == "POST" and p.endswith("/oauth2/v2.0/token"))
            if ctx.dry_run
            else None,
        )
        self._token: str | None = None
        self._expires_at = 0.0

    async def __aenter__(self) -> GraphClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()
        await self._auth.aclose()

    async def token(self) -> str:
        if self._token and time.monotonic() < self._expires_at:
            return self._token
        resp = await http.request(
            self._auth,
            "POST",
            f"/{self.config.tenant_id}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": self.ctx.credential("client_id"),
                "client_secret": self.ctx.credential("client_secret"),
                "scope": SCOPE,
            },
        )
        data = self._json(resp)
        if resp.status_code != 200 or not data.get("access_token"):
            # Only the error code: descriptions can echo request details.
            raise MsGraphError(
                f"Lấy token Microsoft Entra thất bại: {data.get('error') or resp.status_code}",
                status=resp.status_code,
                hint="Kiểm tra Tenant ID, Client ID, Client secret (chưa hết hạn) của ứng dụng Entra.",
            )
        self._token = str(data["access_token"])
        try:
            lifetime = float(data.get("expires_in") or 3600)
        except (TypeError, ValueError):
            lifetime = 0.0
        self._expires_at = time.monotonic() + max(lifetime - 60, 0)
        return self._token

    async def _call(
        self,
        method: str,
        path: str,
        *,
        ok_404: bool = False,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        if method != "GET" and (rec := http.dry_run_recorder(self.ctx.dry_run)):
            body = kwargs.get("json") or {}
            fake: dict[str, Any] = {}
            if method == "POST" and path.rstrip("/") == "/users":
                fake = {**body, "id": rec.fake_guid("msgraph")}
            return rec.write(
                "msgraph", f"{method} {path}", path, {"json": body, "params": kwargs.get("params")}, fake
            )
        for refreshed in (False, True):
            token = await self.token()
            resp = await http.request(
                self._client,
                method,
                path,
                max_attempts=3 if method == "GET" else 1,  # writes are never retried blindly
                headers={"Authorization": f"Bearer {token}", **(headers or {})},
                **kwargs,
            )
            if resp.status_code != 401 or refreshed:
                break
            self._token = None  # 401 = not executed, so retrying even a write once is safe
        if ok_404 and resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            err = self._json(resp).get("error")
            code = err.get("code") if isinstance(err, dict) else None
            raise MsGraphError(
                f"Microsoft Graph từ chối: {code or resp.status_code}",
                status=resp.status_code,
                hint=HINTS.get(resp.status_code, ""),
            )
        return self._json(resp) if resp.content else {}

    async def find_user_by_employee_id(self, emp: str) -> list[dict[str, Any]]:
        if not _EMP.match(emp):
            raise ValueError("Mã nhân viên chỉ gồm chữ số.")
        data = await self._call(
            "GET",
            "/users",
            params={
                "$filter": f"employeeId eq '{emp.replace(chr(39), chr(39) * 2)}'",
                "$select": USER_SELECT,
                "$count": "true",
            },
            headers={"ConsistencyLevel": "eventual"},
        )
        found = [self._overlay(u) for u in (data or {}).get("value") or []]
        ids = {u.get("id") for u in found}
        return found + [
            self._overlay(u)
            for u in self._created_users()
            if u.get("employeeId") == emp and u["id"] not in ids
        ]

    async def find_user_by_upn(self, upn: str) -> dict[str, Any] | None:
        data = await self._call(
            "GET",
            "/users",
            params={
                "$filter": f"userPrincipalName eq '{upn.replace(chr(39), chr(39) * 2)}'",
                "$select": USER_SELECT,
                "$count": "true",
            },
            headers={"ConsistencyLevel": "eventual"},
        )
        found = [self._overlay(u) for u in (data or {}).get("value") or []]
        found += [
            self._overlay(u)
            for u in self._created_users()
            if str(u.get("userPrincipalName", "")).lower() == upn.lower()
        ]
        return found[0] if found else None

    async def address_taken(self, value: str) -> bool:
        """True when any user (live or deleted) already uses this UPN, mail or smtp proxy address."""
        v = value.replace("'", "''")
        live = f"userPrincipalName eq '{v}' or mail eq '{v}' or proxyAddresses/any(p:p eq 'smtp:{v}')"
        data = await self._call(
            "GET",
            "/users",
            params={"$filter": live, "$select": "id", "$count": "true", "$top": "1"},
            headers={"ConsistencyLevel": "eventual"},
        )
        if (data or {}).get("value"):
            return True
        deleted = await self._call(
            "GET",
            "/directory/deletedItems/microsoft.graph.user",
            params={"$filter": f"userPrincipalName eq '{v}' or mail eq '{v}'", "$select": "id", "$top": "1"},
        )
        return bool((deleted or {}).get("value"))

    # Dry-run read-your-writes overlay (this Job's recorded msgraph writes; other Jobs never see them).
    #   write                              -> read that reflects it
    #   POST /users (recorder fake user)   -> get_user(fake id) / find_user_by_* return it (no GET for a fake id)
    #   PATCH /users/{id} (any keys)       -> get_user / find_user_by_* merge the body (set_usage_location, or an
    #                                         assumed accountEnabled=false from the AD sync)
    #   assign_licenses / swap_licenses    -> assignedLicenses gain / lose {skuId}, licenseAssignmentStates follow
    #   revoke_sessions(uid)               -> no read changes
    #   free_units / subscribed_skus       -> NOT simulated (consumedUnits unchanged; shortcut: licence stock is not
    #                                         decremented by a dry run)
    # Assumed effects (recorder.assume, flat payload instead of {"json": ...}) are applied like writes:
    #   POST /users                        -> an Entra user created by the assumed Entra Connect sync
    #   provision_plan (target /users/id)  -> provisionedPlans gain {service, Enabled/Success} (the mailbox exists)
    #   deleted_user (target = user id)    -> deleted_user(id) returns {id, deletedDateTime}
    #   limit: deleted_user only affects deleted_user(id); get_user / find_user_* still return the (live) user, so
    #   a step that reads the user after the assumed deletion sees it as present.
    @staticmethod
    def _body(e: dryrun.Effect) -> dict[str, Any]:
        return e.payload if e.assumption else e.payload.get("json") or {}

    def _created_users(self) -> list[dict[str, Any]]:
        out = []
        for e in dryrun.writes("msgraph", self.ctx.dry_run):
            if e.op == "POST /users" and (u := e.response or (e.payload if e.assumption else {})).get("id"):
                out.append({**u, "accountEnabled": u.get("accountEnabled", True)})
        return out

    def _overlay(self, user: dict[str, Any]) -> dict[str, Any]:
        user = dict(user)
        prefix = f"/users/{user.get('id')}".lower()
        for e in dryrun.writes("msgraph", self.ctx.dry_run):
            body = self._body(e)
            if e.op.lower() == f"patch {prefix}":
                user.update({k: v for k, v in body.items() if v != dryrun.HIDDEN})
            elif e.op == "provision_plan" and e.target.lower() == prefix:
                user["provisionedPlans"] = [
                    *(user.get("provisionedPlans") or []),
                    {
                        "service": body.get("service"),
                        "capabilityStatus": "Enabled",
                        "provisioningStatus": "Success",
                    },
                ]
            elif e.op.lower() == f"post {prefix}/assignlicense":
                drop = {str(x).lower() for x in body.get("removeLicenses") or []}
                lic = [
                    a for a in user.get("assignedLicenses") or [] if str(a.get("skuId")).lower() not in drop
                ]
                have = {str(a.get("skuId")).lower() for a in lic}
                add = [a for a in body.get("addLicenses") or [] if str(a.get("skuId")).lower() not in have]
                user["assignedLicenses"] = lic + add
                states = [
                    st
                    for st in user.get("licenseAssignmentStates") or []
                    if str(st.get("skuId")).lower() not in drop
                ]
                seen = {str(st.get("skuId")).lower() for st in states}
                user["licenseAssignmentStates"] = states + [
                    {"skuId": a.get("skuId"), "state": "Active", "assignedByGroup": None}
                    for a in add
                    if str(a.get("skuId")).lower() not in seen
                ]
        return user

    async def get_user(self, user_id: str) -> dict[str, Any] | None:
        uid = self._uid(user_id)
        for u in self._created_users():
            if str(u["id"]).lower() == uid.lower():
                return self._overlay(u)
        data = await self._call("GET", f"/users/{uid}", ok_404=True, params={"$select": USER_SELECT})
        return self._overlay(data) if data else data

    async def subscribed_skus(self) -> list[dict[str, Any]]:
        data = await self._call("GET", "/subscribedSkus")
        return [
            {
                "skuId": s.get("skuId"),
                "skuPartNumber": s.get("skuPartNumber"),
                "enabled": (s.get("prepaidUnits") or {}).get("enabled", 0),
                "consumed": s.get("consumedUnits", 0),
            }
            for s in (data or {}).get("value") or []
        ]

    async def free_units(self, sku_id: str) -> int | None:
        for s in await self.subscribed_skus():
            if str(s["skuId"]).lower() == sku_id.lower():
                return int(s["enabled"]) - int(s["consumed"])
        return None

    async def set_usage_location(self, user_id: str, code: str) -> None:
        await self._call("PATCH", f"/users/{self._uid(user_id)}", json={"usageLocation": code})

    async def assign_licenses(self, user_id: str, add_sku_ids: list[str]) -> None:
        body = {"addLicenses": [{"skuId": s, "disabledPlans": []} for s in add_sku_ids], "removeLicenses": []}
        await self._call("POST", f"/users/{self._uid(user_id)}/assignLicense", json=body)

    async def swap_licenses(self, user_id: str, add_sku_ids: list[str], remove_sku_ids: list[str]) -> None:
        """Add and remove SKUs in one assignLicense call (atomic on the Graph side)."""
        if not add_sku_ids and not remove_sku_ids:
            return
        for s in (*add_sku_ids, *remove_sku_ids):
            if not re.match(_GUID, s):
                raise ValueError("Mã SKU Microsoft Graph phải là GUID.")
        body = {
            "addLicenses": [{"skuId": s, "disabledPlans": []} for s in add_sku_ids],
            "removeLicenses": list(remove_sku_ids),
        }
        await self._call("POST", f"/users/{self._uid(user_id)}/assignLicense", json=body)

    async def revoke_sessions(self, user_id: str) -> None:
        await self._call("POST", f"/users/{self._uid(user_id)}/revokeSignInSessions")

    async def deleted_user(self, user_id: str) -> dict[str, Any] | None:
        for e in dryrun.writes("msgraph", self.ctx.dry_run):
            if e.op == "deleted_user" and e.target.lower() == user_id.lower():
                return {"id": user_id, "deletedDateTime": e.payload.get("deletedDateTime")}
        return await self._call("GET", f"/directory/deletedItems/{self._uid(user_id)}", ok_404=True)

    @staticmethod
    def _uid(user_id: str) -> str:
        if not re.match(_GUID, user_id):
            raise ValueError("Mã người dùng Microsoft Graph phải là GUID.")
        return user_id

    @staticmethod
    def _json(resp: Any) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}


@register
class MsGraphConnector(ConnectorType):
    system_type = "msgraph"
    dry_run_guarded = True
    display_name = "Microsoft Graph (Entra ID / Microsoft 365)"
    description = "Giấy phép Microsoft 365, vị trí sử dụng và phiên đăng nhập (ứng dụng Entra, app-only)."
    icon = "cloud"
    base_url_hint = BASE_URL
    config_model = MsGraphConfig
    auth_types = ("oauth2_client_credentials",)
    url_schemes = ("https",)
    fixed_base_url = BASE_URL
    expiry_required = True
    credential_help: ClassVar[dict[str, str]] = {
        "read": "App registration riêng, chỉ có quyền đọc: User.Read.All và quyền đọc giấy phép (subscribedSkus).",
        "write": "App registration khác với User.Read.All, LicenseAssignment.ReadWrite.All và User.RevokeSessions.All.",
    }

    def check_credential(self, public: dict[str, Any], secrets: dict[str, Any]) -> None:
        if not re.match(_GUID, str(public.get("client_id", ""))):
            raise ValueError("Client ID phải là GUID (Application (client) ID).")
        if re.match(_GUID, str(secrets.get("client_secret", "")).strip()):
            raise ValueError("Đây là Secret ID. Dán cột Value của client secret.")

    async def test_connection(self, ctx: ConnectionContext) -> TestReport:
        report = TestReport()
        try:
            check_base_url(ctx.base_url)
        except MsGraphError as exc:
            return TestReport.fail("dns", "Địa chỉ máy chủ", exc.message, exc.hint)
        for url in (AUTHORITY, ctx.base_url):
            if not await check_reachability(report, url, verify=True, connect_timeout=ctx.timeout):
                return report
        async with GraphClient(ctx) as client:
            try:
                token = await client.token()
            except http.ConnectorHttpError as exc:
                report.add(TestStep("auth", "Lấy token Microsoft Entra", "fail", exc.message, exc.hint))
                return report
            report.add(TestStep("auth", "Lấy token Microsoft Entra", "ok", "Đã nhận access token."))
            roles = token_roles(token)
            for label, path, params in (
                ("Đọc giấy phép (subscribedSkus)", "/subscribedSkus", None),
                ("Đọc người dùng (User.Read.All)", "/users", {"$top": "1"}),
            ):
                try:
                    await client._call("GET", path, params=params)
                    report.permissions.append(PermissionCheck(label, True))
                except http.ConnectorHttpError as exc:
                    report.permissions.append(PermissionCheck(label, False, exc.message))
        for label, any_of in (
            ("Gán giấy phép / đặt vị trí sử dụng", ("LicenseAssignment.ReadWrite.All", "User.ReadWrite.All")),
            ("Thu hồi phiên đăng nhập", ("User.RevokeSessions.All", "User.ReadWrite.All")),
        ):
            if roles is None:
                report.permissions.append(PermissionCheck(label, None, "Không đọc được quyền từ token."))
            else:
                granted = any(r in roles for r in any_of)
                report.permissions.append(
                    PermissionCheck(label, granted, "Cần một trong: " + ", ".join(any_of))
                )
        if any(p.granted is False for p in report.permissions[:2]):
            report.add(
                TestStep("permissions", "Quyền truy cập", "warn", "Thiếu một số quyền đọc.", HINTS[403])
            )
        else:
            report.add(TestStep("permissions", "Quyền truy cập", "ok", "Đủ quyền đọc cần thiết."))
        return report
