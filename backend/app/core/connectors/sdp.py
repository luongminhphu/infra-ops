"""ManageEngine ServiceDesk Plus (API v3) – on-prem (authtoken) or cloud (Zoho OAuth)."""

from __future__ import annotations

import json
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from app.core.connectors import dryrun, http
from app.core.connectors.base import (
    ConnectionContext,
    ConnectorType,
    PermissionCheck,
    Purpose,
    TestReport,
    TestStep,
)
from app.core.connectors.netcheck import check_reachability
from app.core.connectors.registry import register
from app.core.logging import get_logger

log = get_logger(__name__)

ACCEPT_V3 = "application/vnd.manageengine.sdp.v3+json"
ZOHO_ACCOUNTS = {
    "us": "https://accounts.zoho.com",
    "eu": "https://accounts.zoho.eu",
    "in": "https://accounts.zoho.in",
    "au": "https://accounts.zoho.com.au",
    "jp": "https://accounts.zoho.jp",
    "ca": "https://accounts.zohocloud.ca",
    "uk": "https://accounts.zoho.uk",
    "cn": "https://accounts.zoho.com.cn",
    "sa": "https://accounts.zoho.sa",
}


class SdpConfig(BaseModel):
    edition: Literal["onprem", "cloud"] = Field(
        "onprem", title="Phiên bản", description="On-prem dùng authtoken; Cloud dùng Zoho OAuth."
    )
    verify_tls: bool = Field(
        True, title="Kiểm tra chứng chỉ SSL", description="Tắt nếu máy chủ dùng chứng chỉ tự ký."
    )
    data_center: Literal["us", "eu", "in", "au", "jp", "ca", "uk", "cn", "sa"] = Field(
        "us",
        title="Data center (Cloud)",
        description="Chỉ dùng cho bản Cloud.",
        json_schema_extra={"x-show-when": {"edition": "cloud"}},  # hidden in the form for on-prem
    )


class SdpError(http.ConnectorHttpError):
    pass


def _field(obj: dict[str, Any], dotted: str) -> Any:
    cur: Any = obj
    for part in dotted.split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
    return cur


def _matches(obj: dict[str, Any], dotted: str, value: str) -> bool:
    cur = _field(obj, dotted)
    return cur is not None and str(cur).casefold() == str(value).casefold()


class SdpClient:
    """Thin API v3 client shared by connection tests and module adapters."""

    def __init__(self, ctx: ConnectionContext) -> None:
        self.ctx = ctx
        self.config: SdpConfig = ctx.config  # type: ignore[assignment]
        self._client = http.make_client(
            ctx.base_url,
            verify=self.config.verify_tls,
            timeout=ctx.timeout,
            headers={"Accept": ACCEPT_V3},
            dry_run_reads=(lambda m, p: m == "GET") if ctx.dry_run else None,
        )
        self._access_token: str | None = None

    async def __aenter__(self) -> SdpClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    async def _auth_headers(self) -> dict[str, str]:
        if self.ctx.auth_type == "api_key":
            return {"authtoken": self.ctx.credential("api_key")}
        if self._access_token is None:
            await self.refresh_access_token()
        return {"Authorization": f"Zoho-oauthtoken {self._access_token}"}

    async def refresh_access_token(self) -> None:
        url = f"{ZOHO_ACCOUNTS[self.config.data_center]}/oauth/v2/token"
        params = {
            "refresh_token": self.ctx.credential("refresh_token"),
            "client_id": self.ctx.credential("client_id"),
            "client_secret": self.ctx.credential("client_secret"),
            "grant_type": "refresh_token",
        }
        async with httpx.AsyncClient(timeout=self.ctx.timeout) as client:
            resp = await http.request(client, "POST", url, params=params)
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        token = data.get("access_token")
        if resp.status_code != 200 or not token:
            raise SdpError(
                f"Không lấy được access token Zoho: {data.get('error', resp.status_code)}",
                status=resp.status_code,
                hint="Kiểm tra client ID/secret, refresh token và data center.",
            )
        self._access_token = str(token)

    async def get(self, path: str, list_info: dict[str, Any] | None = None) -> dict[str, Any]:
        params = {"input_data": json.dumps({"list_info": list_info})} if list_info else None
        resp = await http.request(
            self._client, "GET", path, params=params, headers=await self._auth_headers()
        )
        return self._parse(resp)

    async def list_all(
        self,
        path: str,
        collection: str,
        *,
        search_criteria: list[dict[str, Any]] | dict[str, Any] | None = None,
        sort_field: str | None = None,
        sort_order: Literal["asc", "desc"] = "desc",
        fields_required: list[str] | None = None,
        page_size: int = 100,
        max_rows: int = 20000,
    ) -> list[dict[str, Any]]:
        """Read every page of a v3 list endpoint (``list_info.has_more_rows``).

        Offset paging over a list in no stable order skips and repeats records (seen on a real SDP: users and
        assets missing from the list): pass a unique ``sort_field`` such as ``id``. An SDP that refuses that
        sort is read unsorted. Rows are de-duplicated by ``id``; a short read against SDP's total is logged."""
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        start = 1
        total: int | None = None
        while len(rows) < max_rows:
            info: dict[str, Any] = {"row_count": page_size, "start_index": start}
            if search_criteria:
                info["search_criteria"] = search_criteria
            if sort_field:
                info["sort_field"] = sort_field
                info["sort_order"] = sort_order
            if fields_required:
                info["fields_required"] = fields_required
            if start == 1:
                info["get_total_count"] = True
            try:
                data = await self.get(path, info)
            except SdpError as exc:
                if not (sort_field and start == 1):
                    raise
                log.warning("sdp_list_sort_refused", path=path, sort_field=sort_field, error=str(exc))
                sort_field = None
                continue
            list_info = data.get("list_info") or {}
            if start == 1 and str(list_info.get("total_count", "")).isdigit():
                total = int(list_info["total_count"])
            page = data.get(collection) or []
            for r in page:
                rid = str(r.get("id")) if isinstance(r, dict) and r.get("id") is not None else None
                if rid is None or rid not in seen:
                    rows.append(r)
                    if rid is not None:
                        seen.add(rid)
            if not list_info.get("has_more_rows") or not page:
                break
            start += len(page)
        if total is not None and len(rows) < min(total, max_rows):
            log.warning("sdp_list_incomplete", path=path, read=len(rows), total=total)
        return rows[:max_rows]

    async def write(self, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """API v3 write: the JSON body goes in the ``input_data`` form field. Not retried (avoid duplicates)."""
        if rec := http.dry_run_recorder(self.ctx.dry_run):
            root = next(iter(payload), "")
            body = payload.get(root)
            obj = dict(body) if isinstance(body, dict) else {}
            last = path.rstrip("/").rsplit("/", 1)[-1]
            if method == "POST":
                obj["id"] = rec.fake_number()
            elif last.isdigit():
                obj["id"] = last
            fake = {root: obj, "response_status": {"status_code": 2000, "status": "success"}}
            return rec.write("sdp", f"{method} {path}", path, payload, fake)
        resp = await http.request(
            self._client,
            method,
            path,
            max_attempts=1,
            headers=await self._auth_headers(),
            data={"input_data": json.dumps(payload, ensure_ascii=False)},
        )
        return self._parse(resp)

    # -- dry-run read-your-writes overlay ------------------------------------------------
    # Only when ctx.dry_run: a read returns the real data with this Job's recorded writes applied, in seq order
    # (a plain dict.update per write: the new value replaces the old one, no deep merge). Write -> read affected:
    #   create_asset(asset)             -> get_asset(fake id) returns the fake asset, no GET (the id is fake);
    #                                      find_assets(field, value) adds it when the field equals value;
    #                                      assets_of_user(user) adds it when its user.id is that user
    #   update_asset / set_asset_state  -> get_asset(id) with state/user replaced; assets_of_user(user) drops an
    #                                      asset moved away and adds one moved to the user (read with a GET by id);
    #                                      find_assets drops a hit whose searched field was patched and no longer
    #                                      matches. shortcut: an asset patched INTO a find_assets match is not
    #                                      added (only assets_of_user does that); upgrade if a step needs it.
    #   add_note(request, html)         -> request_notes(request) gets the fake note (description, id)
    #   post_file(path, ...)            -> request_attachments(request) gets {id, name} when path is under
    #                                      /requests/<id>/
    #   set_request_status / _technician-> get_request(id) with status / technician replaced
    def _sdp_writes(self) -> list[tuple[str, list[str], dict[str, Any], dict[str, Any], dryrun.Effect]]:
        out = []
        for e in dryrun.writes("sdp", self.ctx.dry_run):
            method, _, path = e.op.partition(" ")
            seg = path.strip("/").split("/")[2:]  # after api/v3
            root = next(iter(e.payload), "")
            body = e.payload.get(root)
            out.append((method, seg, body if isinstance(body, dict) else {}, e.response, e))
        return out

    def _asset_overlay(self) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        created: dict[str, dict[str, Any]] = {}
        patch: dict[str, dict[str, Any]] = {}
        for method, seg, body, response, _ in self._sdp_writes():
            if seg[:1] != ["assets"]:
                continue
            if method == "POST" and len(seg) == 1:
                asset = dict(response.get("asset") or {})
                created[str(asset.get("id"))] = asset
            elif method == "PUT" and len(seg) == 2:
                (created[seg[1]] if seg[1] in created else patch.setdefault(seg[1], {})).update(body)
        return created, patch

    # -- typed helpers used by workflows ------------------------------------------------
    async def get_request(self, request_id: str) -> dict[str, Any]:
        request = (await self.get(f"/api/v3/requests/{request_id}")).get("request") or {}
        for method, seg, body, _, _ in self._sdp_writes():
            if method == "PUT" and seg == ["requests", str(request_id)]:
                request.update(body)
        return request

    async def get_asset(self, asset_id: str) -> dict[str, Any]:
        created, patch = self._asset_overlay()
        if str(asset_id) in created:
            return dict(created[str(asset_id)])
        asset = (await self.get(f"/api/v3/assets/{asset_id}")).get("asset") or {}
        return {**asset, **patch.get(str(asset_id), {})}

    async def find_users(self, field: str, value: str) -> list[dict[str, Any]]:
        rows = await self.list_all(
            "/api/v3/users",
            "users",
            search_criteria={"field": field, "condition": "is", "value": value},
            max_rows=20,
        )
        # Users the dry run assumes SDP imported from AD (recorder.assume, op "POST /api/v3/users").
        fake = [
            u
            for e in dryrun.writes("sdp", self.ctx.dry_run)
            if e.assumption and e.op == "POST /api/v3/users" and isinstance(u := e.payload.get("user"), dict)
        ]
        fake = [u for u in fake if _matches(u, field, value)]
        if rows and fake and (rec := dryrun.active()):
            # Re-hire: SDP already has a user with this id. Never add a second (fake) one; the real AD import may
            # or may not merge them, which a dry run cannot tell.
            rec.warn("sdp", "SDP đã có user cùng Mã NV – khi chạy thật kiểm tra AD import có gộp không.")
            fake = []
        return rows + fake

    async def assets_of_user(self, user_id: str) -> list[dict[str, Any]]:
        rows = await self.list_all(
            "/api/v3/assets",
            "assets",
            search_criteria={"field": "user.id", "condition": "is", "value": user_id},
            max_rows=200,
        )
        created, patch = self._asset_overlay()
        if not created and not patch:
            return rows
        by_id = {str(a.get("id")): {**a, **patch.get(str(a.get("id")), {})} for a in rows}
        for aid, p in patch.items():
            if aid not in by_id and str((p.get("user") or {}).get("id")) == str(user_id):
                by_id[aid] = await self.get_asset(aid)
        return [a for a in [*by_id.values(), *created.values()] if _matches(a, "user.id", user_id)]

    async def find_assets(self, field: str, value: str) -> list[dict[str, Any]]:
        rows = await self.list_all(
            "/api/v3/assets",
            "assets",
            search_criteria={"field": field, "condition": "is", "value": value},
            max_rows=20,
        )
        created, patch = self._asset_overlay()
        out = []
        for a in rows:
            p = patch.get(str(a.get("id")), {})
            merged = {**a, **p}
            if field.split(".")[0] not in p or _matches(merged, field, value):
                out.append(merged)
        return [*out, *(a for a in created.values() if _matches(a, field, value))]

    async def create_asset(self, asset: dict[str, Any]) -> dict[str, Any]:
        return (await self.write("POST", "/api/v3/assets", {"asset": asset})).get("asset") or {}

    async def update_asset(self, asset_id: str, state: str, user_id: str | None) -> dict[str, Any]:
        asset: dict[str, Any] = {"state": {"name": state}, "user": {"id": user_id} if user_id else None}
        return (await self.write("PUT", f"/api/v3/assets/{asset_id}", {"asset": asset})).get("asset") or {}

    async def set_asset_state(self, asset_id: str, state: str) -> dict[str, Any]:
        """Change only the state (the user stays as it is)."""
        asset = {"state": {"name": state}}
        return (await self.write("PUT", f"/api/v3/assets/{asset_id}", {"asset": asset})).get("asset") or {}

    async def add_note(self, request_id: str, html: str) -> dict[str, Any]:
        note = {
            "description": html,
            "show_to_requester": False,
            "mark_first_response": False,
            "add_to_linked_requests": False,
        }
        return await self.write("POST", f"/api/v3/requests/{request_id}/notes", {"note": note})

    async def request_notes(self, request_id: str) -> list[dict[str, Any]]:
        rows = await self.list_all(f"/api/v3/requests/{request_id}/notes", "notes", max_rows=500)
        fake = [
            r["note"]
            for m, seg, _, r, _ in self._sdp_writes()
            if m == "POST"
            and seg == ["requests", str(request_id), "notes"]
            and isinstance(r.get("note"), dict)
        ]
        return [*rows, *fake]

    async def request_attachments(self, request_id: str) -> list[dict[str, Any]]:
        rows = await self.list_all(f"/api/v3/requests/{request_id}/attachments", "attachments", max_rows=500)
        marker = f"/requests/{request_id}/"
        fake = [
            f
            for *_, e in self._sdp_writes()
            if "filename" in e.payload and marker in e.target + "/"
            for f in e.response.get("files") or []
        ]
        return [*rows, *fake]

    async def set_request_status(self, request_id: str, status: str) -> dict[str, Any]:
        return await self.write(
            "PUT", f"/api/v3/requests/{request_id}", {"request": {"status": {"name": status}}}
        )

    async def set_request_technician(self, request_id: str, technician_id: str | int) -> dict[str, Any]:
        return await self.write(
            "PUT", f"/api/v3/requests/{request_id}", {"request": {"technician": {"id": technician_id}}}
        )

    async def post_file(self, path: str, field: str, filename: str, data: bytes, mime: str) -> dict[str, Any]:
        """Multipart upload (e.g. request attachments). Never retried on failure to avoid duplicates."""
        if rec := http.dry_run_recorder(self.ctx.dry_run):
            payload = {"field": field, "filename": filename, "mime": mime, "data": data}
            fake = {"files": [{"id": rec.fake_number(), "name": filename}]}
            return rec.write("sdp", f"POST {path}", path, payload, fake)
        resp = await http.request(
            self._client,
            "POST",
            path,
            max_attempts=1,
            headers=await self._auth_headers(),
            files={field: (filename, data, mime)},
        )
        return self._parse(resp)

    @staticmethod
    def _parse(resp: httpx.Response) -> dict[str, Any]:
        try:
            data: dict[str, Any] = resp.json()
        except ValueError as exc:
            raise SdpError(
                f"Máy chủ trả về dữ liệu không phải JSON (HTTP {resp.status_code}).",
                status=resp.status_code,
                hint="Kiểm tra Base URL trỏ đúng tới ServiceDesk Plus (bản on-prem không có /app/...).",
            ) from exc
        status = data.get("response_status")
        if isinstance(status, list):
            status = status[0] if status else {}
        if resp.status_code in (401, 403) or (status and status.get("status") == "failed"):
            messages = (status or {}).get("messages") or []
            msg = (
                "; ".join(str(m.get("message", m)) for m in messages if isinstance(m, dict))
                or f"HTTP {resp.status_code}"
            )
            code = (status or {}).get("status_code")
            hint = ""
            if resp.status_code == 401 or code in (4001, 4002):
                hint = "API key không hợp lệ hoặc đã hết hạn. Tạo lại key cho technician trong SDP."
            elif resp.status_code == 403:
                hint = "Technician sở hữu API key chưa có quyền với module này trong SDP."
            raise SdpError(msg, status=resp.status_code, hint=hint)
        if resp.status_code >= 400:
            raise SdpError(f"HTTP {resp.status_code}", status=resp.status_code)
        return data


@register
class SdpConnector(ConnectorType):
    system_type = "sdp"
    dry_run_guarded = True
    display_name = "ServiceDesk Plus"
    description = "ITSM: request onboard/offboard, tài sản, worklog, đính kèm."
    icon = "ticket"
    base_url_hint = "https://sdp.congty.local:8080"
    config_model = SdpConfig
    auth_types = ("api_key", "oauth2_refresh_token")
    # Each technician's own API key: Jobs, receiving goods and reassigning tasks run as that person on SDP.
    personal_credentials = True

    READ_PROBES = (
        ("Đọc request", "/api/v3/requests"),
        ("Đọc tài sản", "/api/v3/assets"),
        ("Đọc người dùng", "/api/v3/users"),
    )

    async def test_connection(self, ctx: ConnectionContext) -> TestReport:
        report = TestReport()
        config: SdpConfig = ctx.config  # type: ignore[assignment]
        if not await check_reachability(
            report, ctx.base_url, verify=config.verify_tls, connect_timeout=ctx.timeout
        ):
            return report
        async with SdpClient(ctx) as client:
            try:
                if ctx.auth_type == "oauth2_refresh_token":
                    await client.refresh_access_token()
                data = await client.get("/api/v3/requests", {"row_count": 1, "get_total_count": True})
            except http.ConnectorHttpError as exc:
                report.add(TestStep("auth", "Xác thực API", "fail", exc.message, exc.hint))
                return report
            total = (data.get("list_info") or {}).get("total_count")
            report.add(
                TestStep(
                    "auth",
                    "Xác thực API",
                    "ok",
                    "Đăng nhập API v3 thành công" + (f" · {total} request" if total is not None else ""),
                )
            )
            for label, path in self.READ_PROBES:
                try:
                    probe = await client.get(path, {"row_count": 1, "get_total_count": True})
                    count = (probe.get("list_info") or {}).get("total_count")
                    report.permissions.append(
                        PermissionCheck(label, True, f"{count} bản ghi" if count is not None else "")
                    )
                except http.ConnectorHttpError as exc:
                    report.permissions.append(PermissionCheck(label, False, exc.message))
        if ctx.purpose == Purpose.WRITE:
            report.permissions.append(
                PermissionCheck(
                    "Ghi worklog, cập nhật tài sản, đính kèm",
                    None,
                    "Không kiểm tra được mà không ghi dữ liệu; sẽ xác nhận ở lần thực thi đầu tiên.",
                )
            )
        if any(p.granted is False for p in report.permissions):
            report.add(
                TestStep(
                    "permissions",
                    "Quyền truy cập",
                    "warn",
                    "Thiếu một số quyền đọc.",
                    "Cấp quyền cho technician sở hữu API key trong SDP (Admin → Roles).",
                )
            )
        else:
            report.add(TestStep("permissions", "Quyền truy cập", "ok", "Đủ quyền đọc cần thiết."))
        return report
