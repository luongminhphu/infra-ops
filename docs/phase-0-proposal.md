# Phase 0 – Hiện trạng, kiến trúc đề xuất & câu hỏi mở

> Trạng thái: **DRAFT – chờ review**. Chưa có dòng code nào được viết. Sau khi anh/chị chốt các mục
> ở §9 (Câu hỏi mở), Phase 1 mới bắt đầu.

---

## 1. Hiện trạng repo

| Hạng mục | Hiện trạng |
|---|---|
| Commit | 1 commit `Initial commit` trên `main` |
| File | Chỉ có `README.md` (1 dòng `# infra-ops`) |
| Stack / dependency | Chưa có |
| Build / deploy / CI | Chưa có |
| `CLAUDE.md`, convention | Chưa có |

**Kết luận:** repo trống, không có stack hay convention nào cần giữ. Toàn bộ stack đề xuất trong yêu cầu
được áp dụng (chi tiết §3). Convention sẽ được định nghĩa ở Phase 1 và ghi vào `CLAUDE.md`.

---

## 2. Giả định (cần xác nhận hoặc sửa)

| # | Giả định |
|---|---|
| A1 | App chạy **on-prem**, trong mạng thấy được Domain Controller (LDAPS 636), server BioStar, SDP (nếu on-prem), và có egress ra `graph.microsoft.com` / `login.microsoftonline.com`. |
| A2 | Có sẵn (hoặc được phép dựng) PostgreSQL ≥ 15. Không bắt buộc Redis (xem §3.3). |
| A3 | Người dùng app là team IT (khoảng vài chục người). Tải thấp: vài chục Job/tuần, vài nghìn nhân viên trong đối soát → 1 instance API + 1 worker là đủ; không cần thiết kế phân tán. |
| A4 | Mã NV là duy nhất trong toàn công ty, không bao giờ tái sử dụng cho người khác. |
| A5 | Một nhân viên có tối đa 1 tài khoản chính (không xử lý tài khoản admin phụ `adm.xxx` trong Module 1). |
| A6 | ~~Không có Exchange on-prem hybrid~~ → **Sai**: ảnh EAC cho thấy có Exchange hybrid. Xem §11.2. |
| A7 | UI chỉ dành cho máy tính (laptop 13" trở lên). Mobile chỉ cần không vỡ layout, không tối ưu. |
| A8 | Font chữ & asset tải về đóng gói cùng app (không phụ thuộc CDN/Google Fonts lúc chạy). |
| A9 | Biên bản in khổ A4, font chữ theo mẫu thật (thường là Times New Roman) → container LibreOffice phải có font này. |

---

## 3. Stack đề xuất

### 3.1 Backend
- **Python 3.12 + FastAPI**, Pydantic v2, **SQLAlchemy 2.0** (async), **Alembic**, PostgreSQL.
- Tích hợp: `httpx` (SDP, BioStar, Graph REST), `msal` (token Graph – client secret/certificate),
  `ldap3` (AD LDAPS), `pypsrp` (tuỳ chọn – WinRM tới server Entra Connect).
- Biên bản: `docxtpl` (Jinja2 trong DOCX) + **LibreOffice headless** (DOCX → PDF) chạy trong image worker.
- Mã hoá secret: `cryptography` – **AES-256-GCM**, keyring có version (`MASTER_KEYS=v2:…,v1:…`)
  để rotate master key; AAD = `credential_id|purpose` để chống tráo ciphertext giữa các bản ghi.
- Log: `structlog` JSON, luôn kèm `correlation_id`, `module`, `job_id`, `step_key`.
- Test: `pytest`, `respx` (mock httpx), mock LDAP (`ldap3` MOCK_SYNC strategy), Postgres thật qua testcontainers.
- Kiểm soát ranh giới module: **`import-linter`** chạy trong CI – module không được import module khác.

### 3.2 Frontend
- **React 18 + Vite + TypeScript + Tailwind CSS + shadcn/ui** (Radix primitives).
  - Lý do chọn shadcn/ui: component được copy vào repo (ta sở hữu code, chỉnh theo design token),
    xây trên Radix nên keyboard/ARIA đúng sẵn cho dialog, menu, combobox – quan trọng vì yêu cầu WCAG AA.
    Không khoá vào theme của một UI kit lớn (MUI/Ant) vốn khó làm ra bản sắc riêng.
- **TanStack Table** (DataTable: sort, filter, sticky header, virtualize cho đối soát vài nghìn dòng),
  **TanStack Query** (cache/loading/error), **React Router**, `react-hook-form` + `zod`,
  `date-fns` + `date-fns-tz` (dd/MM/yyyy, Asia/Ho_Chi_Minh), `lucide-react` (icon), `sonner` (toast).
- Biểu đồ Dashboard: Recharts (ít, chủ yếu KPI tile + bar).

### 3.3 Job nền – đề xuất **không dùng Redis/Celery**
Workflow có các bước chờ dài (chờ sync vài chục phút, chờ ký vài ngày, lên lịch theo ngày nghỉ việc).
Trạng thái phải nằm trong DB dù có hàng đợi hay không. Vì vậy:

- **PostgreSQL là hàng đợi**: worker lặp `SELECT … FROM job_step WHERE status='pending' AND next_run_at <= now()
  FOR UPDATE SKIP LOCKED LIMIT n`. Retry/backoff = cập nhật `next_run_at`. Lên lịch = đặt `next_run_at`.
- Tác vụ định kỳ (poll đối soát, cảnh báo secret hết hạn) = bảng `scheduled_task` cùng cơ chế.
- Ưu điểm: bớt 1 thành phần hạ tầng, transaction cùng DB (không mất job khi crash giữa chừng),
  dễ debug bằng SQL. Tải của ta (A3) thấp hơn nhiều so với giới hạn của cách này.
- Nếu sau này cần throughput lớn, interface `TaskQueue` ở core cho phép thay bằng Celery/RQ mà module không đổi.

### 3.4 Đóng gói
- `docker-compose` (api, worker, web, postgres) cho local; Helm chart cho K8s.
- Image `worker` chứa LibreOffice + font; image `api` gọn nhẹ.
- File lưu qua interface `FileStorage` (mặc định: volume/PVC; sau này S3/MinIO).

---

## 4. Kiến trúc Platform Core + Modules

### 4.1 Cấu trúc thư mục

```
infra-ops/
├── backend/
│   ├── app/
│   │   ├── main.py                 # tạo FastAPI app, nạp module theo ENABLED_MODULES
│   │   ├── core/                   # ── PLATFORM CORE ──
│   │   │   ├── config.py           # env: DB, MASTER_KEYS, OIDC, ENABLED_MODULES…
│   │   │   ├── db/                 # engine, session, Base, mixins
│   │   │   ├── auth/               # OIDC (Entra), session cookie, current_user
│   │   │   ├── rbac/               # Permission registry, require("lifecycle.job.execute")
│   │   │   ├── audit/              # audit.record(...) – append-only, che secret
│   │   │   ├── secrets/            # AES-GCM keyring, mask, rotate
│   │   │   ├── connections/        # ConnectionProfile CRUD, Test Connection API
│   │   │   ├── connectors/         # ── adapter dùng chung ──
│   │   │   │   ├── registry.py     # @register_connector("entra") …
│   │   │   │   ├── base.py         # Connector protocol + ConnectionTestResult
│   │   │   │   ├── entra/  ad/  sdp/  biostar/  winrm/
│   │   │   ├── workflow/           # Job/JobStep engine, StepDefinition, runner, worker loop
│   │   │   ├── scheduler/          # scheduled_task
│   │   │   ├── documents/          # template versioning, render docxtpl, PDF, số biên bản
│   │   │   ├── storage/            # FileStorage
│   │   │   ├── notifications/
│   │   │   ├── dashboard/          # widget registry
│   │   │   └── modules/            # ModuleManifest + loader
│   │   └── modules/
│   │       └── lifecycle/          # ── MODULE 1 ──
│   │           ├── manifest.py     # id, permissions, nav, routers, workflows, widgets, connectors cần dùng
│   │           ├── models.py
│   │           ├── api/
│   │           ├── workflows/      # onboard.py, offboard.py (danh sách StepDefinition)
│   │           ├── steps/          # từng step: assign_assets, create_entra_user, wait_ad_sync…
│   │           ├── reconciliation/ # collectors + rules
│   │           └── naming.py       # ten.ho, bỏ dấu, hậu tố số
│   ├── migrations/
│   │   ├── core/versions/          # Alembic branch "core"
│   │   └── lifecycle/versions/     # Alembic branch "lifecycle", depends_on core
│   └── tests/
├── frontend/
│   └── src/
│       ├── core/                   # shell, router, auth, api client, design-system, components dùng chung
│       └── modules/lifecycle/      # manifest.ts (routes, nav items, widgets) + pages
├── deploy/  (docker/, helm/)
└── docs/    (architecture.md, adding-a-module.md, design-system.md, …)
```

### 4.2 Hợp đồng module (Module contract)

```python
# backend/app/modules/lifecycle/manifest.py  (phác thảo)
manifest = ModuleManifest(
    id="lifecycle",
    name="Vòng đời nhân sự IT",
    permissions=[
        Permission("lifecycle.job.view", "Xem Job"),
        Permission("lifecycle.job.execute", "Thực thi Job"),
        Permission("lifecycle.job.override_close", "Đóng Job không có biên bản"),
        Permission("lifecycle.reconciliation.view", "Xem đối soát"),
        Permission("lifecycle.reconciliation.sync", "Đồng bộ thủ công"),
        Permission("lifecycle.templates.manage", "Quản lý mẫu biên bản"),
    ],
    routers=[jobs_router, reconciliation_router, templates_router],
    workflows=[ONBOARD_WORKFLOW, OFFBOARD_WORKFLOW],
    connectors_used=["sdp", "entra", "ad", "biostar", "winrm"],
    scheduled_tasks=[ScheduledTask("lifecycle.reconcile", every="30m", handler=run_reconciliation)],
    dashboard_widgets=[...],
    document_kinds=[DocumentKind("handover", prefix="BG"), DocumentKind("return", prefix="TH")],
    migrations_branch="lifecycle",
)
```

Quy tắc:
1. Module chỉ import `app.core.*` (public API). `import-linter` chặn `app.modules.X` → `app.modules.Y`.
2. Bảng của module có tiền tố `<module_id>_`; migration nằm trong branch Alembic riêng.
3. Bật/tắt bằng `ENABLED_MODULES=lifecycle,...`. Module tắt → không mount router, ẩn menu, worker bỏ qua step/task của module đó (dữ liệu giữ nguyên).
4. Frontend: mỗi module export `manifest.ts`; shell dựng sidebar/route từ danh sách module mà API `/api/core/modules` trả về (đã lọc theo quyền).

### 4.3 Connector (adapter) – interface chung

```python
class Connector(Protocol):
    system_type: ClassVar[str]                     # "entra", "ad", "sdp", "biostar"
    config_schema: ClassVar[type[BaseModel]]       # field không bí mật → sinh form Settings
    secret_schema: ClassVar[type[BaseModel]]       # field bí mật
    supported_auth: ClassVar[list[AuthType]]

    async def test_connection(self) -> ConnectionTestResult   # DNS → TLS → auth → quyền thực tế
```

Năng lực theo "capability" (protocol nhỏ), connector khai báo cái nó hỗ trợ:
`DirectoryReader` (`get_by_employee_id`, `list_users`), `DirectoryWriter` (`create_user`, `disable_user`, `move`…),
`LicenseManager`, `AssetManager`, `TicketSystem` (worklog, attachment, status), `AccessControl`.

- Connector được khởi tạo **lúc runtime** từ Connection Profile + credential đã giải mã, với
  `purpose=read|write`. Xin `write` khi profile chỉ có `read` → `CapabilityUnavailable("Chưa cấu hình credential Write")` → UI khoá nút và hiện lý do.
- HTTP client dùng chung: timeout, retry + backoff + jitter, tôn trọng `Retry-After` (Graph 429/503, SDP), log request đã che secret.
- Form Settings sinh từ `config_schema`/`secret_schema` (JSON Schema) → thêm hệ thống mới (vCenter, Veeam…) không sửa UI core.

### 4.4 Workflow engine (core)

```
JobStatus:  draft → scheduled → running → waiting → completed | failed | cancelled
StepStatus: pending → in_progress → waiting → done | failed | skipped
```

- `StepDefinition` (trong module): `key`, `title`, `kind=auto|manual`, `depends_on`, `danger` (cần confirm nhập lại Mã NV),
  `when(ctx)` (điều kiện sinh step, vd. chế độ Cloud first/On-prem first), `preview(ctx)` → mô tả thay đổi dự kiến,
  `execute(ctx)` → `Done | Waiting(next_check_in) | Failed(reason, retryable)`, `poll` cho step chờ.
- **Idempotent**: mỗi step trước khi ghi đều đọc trạng thái thực tế (vd. user với `employeeId` đã tồn tại → ghi nhận và Done, không tạo lại). Job có `idempotency_key = module:type:employee_id:sdp_request_id` (unique).
- **Dry-run / Preview**: chạy `preview()` của mọi step bằng credential Read, hiện diff trước khi bấm Thực thi.
- **Không rollback tự động**: trước mỗi thay đổi, step lưu `before_state` (OU cũ, group membership, license, trạng thái tài sản) vào `job_step.before_state` + audit log.
- Step "Chờ đồng bộ": `Waiting` với backoff (1, 2, 4… tối đa N phút), quá timeout → `Failed` (retryable) để Retry thủ công.
- Job chỉ `completed` khi tài liệu bắt buộc ở trạng thái `signed`, trừ khi người có `…override_close` nhập lý do (ghi audit).

---

## 5. Data model

### 5.1 Core

| Bảng | Cột chính | Ghi chú |
|---|---|---|
| `core_user` | id, entra_oid (unique), upn, display_name, is_active, last_login_at | Tạo khi đăng nhập SSO lần đầu |
| `core_role` | id, code (unique), name, is_system | Admin, Helpdesk, Viewer |
| `core_permission` | code (PK), module_id, description | Đồng bộ từ manifest khi khởi động |
| `core_role_permission` | role_id, permission_code | |
| `core_user_role` / `core_group_role` | user_id hoặc entra_group_id → role_id | Map nhóm Entra → role (xem Q12) |
| `core_connection_profile` | id, system_type, name, base_url, environment (prod/test), enabled, config jsonb, notes, created/updated_by | `config` = field không bí mật + mapping |
| `core_credential` | id, profile_id, purpose (read/write), auth_type, ciphertext, nonce, key_version, hint_last4, expires_at, rotated_at, last_test_at, last_test_result jsonb | unique(profile_id, purpose) |
| `core_job` | id, module_id, workflow_key, subject_key (Mã NV), external_ref (SDP request id), status, params jsonb, scheduled_for, idempotency_key (unique), created_by, closed_at, close_override_reason | |
| `core_job_step` | id, job_id, seq, step_key, kind, status, attempts, next_run_at, started_at, finished_at, actor_id, before_state jsonb, output jsonb, error jsonb | index (status, next_run_at) |
| `core_job_event` | id, job_id, step_id, at, level, message, data jsonb | Log hiển thị trên UI |
| `core_scheduled_task` | key, module_id, interval, next_run_at, last_status, enabled | |
| `core_document_template` | id, module_id, kind, name | |
| `core_template_version` | id, template_id, version, file_id, placeholders jsonb, is_active, uploaded_by, uploaded_at | Không xoá, chỉ thêm version |
| `core_document` | id, module_id, kind, number (unique), job_id, template_version_id, status (draft/rendered/signed), data_snapshot jsonb, pdf_file_id, signed_file_id, signed_at | Snapshot dữ liệu lúc render để in lại y hệt |
| `core_document_sequence` | prefix, period (YYYYMM), last_value | `UPDATE … RETURNING` trong transaction → `BG-202611-0001` |
| `core_file` | id, sha256, size, mime, storage_key, uploaded_by | |
| `core_audit_log` | id (bigserial), at, actor_id, actor_ip, module_id, system_type, action, target_type, target_id, before jsonb, after jsonb, result, correlation_id, prev_hash, hash | Bất biến: trigger chặn UPDATE/DELETE + chuỗi hash để phát hiện sửa trực tiếp DB |
| `core_notification` | id, user_id/role, kind, payload, read_at | |

### 5.2 Module 1 – `lifecycle_*`

| Bảng | Cột chính |
|---|---|
| `lifecycle_employee` | employee_id (unique), full_name, department, job_title, manager_employee_id, upn, account_type, status, last_seen_sources jsonb |
| `lifecycle_request` | sdp_request_id (unique), type (onboard/offboard), employee_id, account_type (office365/user_account), effective_date, sdp_status, raw jsonb, job_id |
| `lifecycle_snapshot_run` | id, system_type, trigger (scheduled/manual), started_at, finished_at, status, record_count, error |
| `lifecycle_system_record` | run_id, system_type, employee_id, external_id, data jsonb, data_hash — 1 dòng / nhân viên / hệ thống / lần chụp |
| `lifecycle_asset_snapshot` | run_id, sdp_asset_id, asset_tag, serial, product_type, model, state, assigned_employee_id |
| `lifecycle_asset_movement` | job_id, sdp_asset_id, action (assign/return), condition (tốt/hỏng/thiếu phụ kiện/thiếu), note, confirmed_by, confirmed_at — nguồn dữ liệu cho bảng tài sản trong biên bản |
| `lifecycle_reconciliation_run` | id, started_at, snapshot_run_ids, summary jsonb |
| `lifecycle_reconciliation_row` | run_id, employee_id, cells jsonb (mỗi hệ thống 1 ô), issue_count, max_severity |
| `lifecycle_reconciliation_issue` | run_id, employee_id, rule_code, system_type, severity, detail jsonb, first_seen_run_id, acknowledged_by, ack_note |

Snapshot chỉ giữ N ngày chi tiết (cấu hình được), các lần cũ hơn chỉ giữ `summary` để xem lịch sử xu hướng.

---

## 6. API endpoint (phác thảo)

Core (`/api/core`):
```
GET  /auth/login  /auth/callback  POST /auth/logout   GET /me
GET  /modules                                  # module bật + nav theo quyền
GET  /connectors                               # loại hệ thống + JSON schema form
GET|POST /connections   GET|PATCH|DELETE /connections/{id}
PUT  /connections/{id}/credentials/{purpose}   # nhập / thay mới secret (không bao giờ trả về)
POST /connections/{id}/test?purpose=read|write
GET  /connections/export   POST /connections/import         # không kèm secret
GET  /jobs  GET /jobs/{id}  GET /jobs/{id}/events
POST /jobs/{id}/preview  /jobs/{id}/execute  /jobs/{id}/steps/{key}/retry|skip|confirm
POST /jobs/{id}/close  (override: {reason})
GET|POST /templates   POST /templates/{id}/versions   GET /templates/placeholders
POST /documents/{id}/render   GET /documents/{id}/pdf   POST /documents/{id}/signed
GET  /audit   GET /dashboard/widgets
GET|PUT /roles  /roles/{id}/permissions   GET|PUT /users/{id}/roles
GET  /health/live  /health/ready
```

Module 1 (`/api/lifecycle`):
```
POST /requests/import            # kéo request Onboard/Offboard mới từ SDP
GET  /requests   POST /requests/{id}/job           # tạo Job (chọn chế độ, override)
GET  /assets/in-store?type=laptop                   # chọn tài sản In Store
GET  /reconciliation?filter=…   GET /reconciliation/{employee_id}
POST /reconciliation/sync?systems=…                 # sync thủ công
GET  /reconciliation/export?format=xlsx|csv
POST /reconciliation/issues/{id}/acknowledge
GET|PUT /settings                                   # chế độ tạo TK mặc định, timeout, OU…
```

---

## 7. Phân tích Hybrid: Cloud → On-prem và source of authority

> Đã được cập nhật theo câu trả lời vòng 1. **Xem §11.2 và §11.3**: các mục bên dưới vẫn đúng về nguyên tắc, nhưng cách tạo tài khoản và thứ tự Offboard được chốt lại ở §11.

### 7.1 Điểm cần làm rõ về "Cloud first"
Entra Connect Sync **không đồng bộ user từ Entra xuống AD** (user writeback đã bị bỏ). Các cơ chế có thể đang chạy:

| Cơ chế | Kết quả sau khi "đồng bộ xuống" | Source of authority sau đó |
|---|---|---|
| (a) Script/tool tự viết (PowerShell đọc Graph → `New-ADUser`) rồi Entra Connect **soft-match** theo UPN/proxyAddress | Một object AD được tạo, Entra Connect nối với user cloud | **AD** (`onPremisesSyncEnabled = true`) |
| (b) API-driven inbound provisioning (app/HR gọi `/bulkUpload` → provisioning agent tạo user trong AD) | Thực chất là **On-prem first qua API** | AD |
| (c) Công cụ bên thứ 3 / Cloud Sync cho group | Cloud Sync chỉ provision **group** xuống AD, không phải user | — |
| (d) Không có gì – user cloud-only, AD tạo tay sau | Có thể có 2 object không liên kết | Không xác định |

Adapter sẽ không phụ thuộc cứng: step "Chờ đồng bộ xuống AD" chỉ **poll AD theo `employeeID`/UPN** và tuỳ chọn
kiểm tra `onPremisesSyncEnabled` trên Entra chuyển sang `true` (dấu hiệu đã soft-match). Nếu là (b), app có thể
gọi thẳng API inbound provisioning như một chế độ thứ ba.

**Lưu ý soft-match:** nếu tenant bật `BlockSoftMatch`, hoặc user có role admin, soft-match sẽ không xảy ra → 2 object trùng. Cần biết cấu hình này.

### 7.2 Offboard theo source of authority
Step disable đọc `onPremisesSyncEnabled` của user tại thời điểm chạy:

- **Synced (AD là nguồn):**
  1. `revokeSignInSessions` qua Graph ngay (cắt phiên đăng nhập tức thì, được phép với user synced).
  2. Ghi OU cũ + group membership vào `before_state` + audit.
  3. Disable trên AD + move vào `Ban_Users`.
  4. (Tuỳ chọn) trigger `Start-ADSyncSyncCycle -PolicyType Delta` qua WinRM.
  5. Poll Graph tới khi `accountEnabled = false` (Waiting, có timeout).
  - Không PATCH `accountEnabled` trên Entra cho user synced: Graph từ chối hoặc sync ghi đè.
- **Cloud-only:** PATCH `accountEnabled=false` qua Graph; nếu có object AD tương ứng (không liên kết) thì cũng disable + move.

### 7.3 Rủi ro OU `Ban_Users` ngoài phạm vi sync
Nếu `Ban_Users` không nằm trong phạm vi OU của Entra Connect, khi move vào đó Entra Connect sẽ **xoá** user trên Entra
(vào Deleted users 30 ngày) → mất license, mailbox chuyển soft-deleted, **không còn chuyển sang shared mailbox được**.
Do đó:
- Settings: nút "Kiểm tra phạm vi sync" (đọc cấu hình qua WinRM nếu có, hoặc admin tự khai báo) + cảnh báo đỏ.
- Thứ tự step Offboard: **xử lý mailbox (shared/forward) và license TRƯỚC** bước move OU.
- Preview hiển thị cảnh báo rõ nếu phạm vi sync chưa được xác nhận.

### 7.4 Mailbox shared / forward
Microsoft Graph **không** hỗ trợ chuyển mailbox sang shared hay đặt forwarding cấp mailbox.
Cần **Exchange Online PowerShell** (app-only, certificate, quyền `Exchange.ManageAsApp` + role Exchange):
`Set-Mailbox -Type Shared` / `-ForwardingSmtpAddress`. Đề xuất: worker image cài `pwsh` + module `ExchangeOnlineManagement`,
đóng gói thành connector `exo`. Cần xác nhận có làm bước này trong Phase 5 không (Q9).

### 7.5 Các lưu ý Graph khác
- `usageLocation` phải được set **trước** khi gán license.
- Group-based licensing: kiểm tra `licenseAssignmentStates` để biết license đã thực sự được áp (có thể lỗi do hết license).
- Mailbox provisioned: kiểm tra `GET /users/{id}/mailboxSettings` thành công (thường 5–30 phút sau khi gán license).
- Quyền tối thiểu: có thể dùng `GroupMember.ReadWrite.All` thay `Group.ReadWrite.All` nếu chỉ thêm/bớt thành viên.
- App không thể disable user đang giữ role admin nếu không có quyền đặc quyền cao → step sẽ báo lỗi rõ ràng.

---

## 8. Design direction

> **Nguồn:** `ui-ux-pro-max` (bản đầy đủ từ `nextlevelbuilder/ui-ux-pro-max-skill`, commit `e59ff37`) kết hợp
> `frontend-design`. Kết quả tra cứu và quyết định chấp nhận/loại bỏ ở §8.0.
> Các skill khác dùng ở các phase sau: `modern-web-guidance`, `dataviz`, `design:accessibility-review`,
> `design-skills:accessibility-audit`, `design:ux-copy`, `design-skills:ux-writing`, `design:design-critique`.

### 8.0 Kết quả `ui-ux-pro-max` và quyết định

Lệnh: `--design-system "internal IT operations admin console data-dense" --density 8 --motion 2 --variance 3`,
bổ sung tra cứu theo domain `style`, `typography`, `color`, `chart`, `ux` và `--stack shadcn`.

| Hạng mục | Skill đề xuất | Quyết định | Lý do |
|---|---|---|---|
| Style | **Data-Dense Dashboard** + Minimalism & Swiss Style | ✅ Áp dụng | Đúng loại sản phẩm: bảng dày đặc, sticky header, padding 8–12px, KPI tile, rủi ro accessibility thấp |
| Biến mật độ | Hàng bảng 36px, sidebar 240px, header 56px, gap 8px | ✅ Áp dụng hàng 36px làm mặc định, sidebar 240px; topbar giữ 48px | 36px vẫn dày đặc mà dễ đọc dấu tiếng Việt hơn 32px |
| Typography | **"Vietnamese Friendly": Be Vietnam Pro + Noto Sans** | ✅ Áp dụng; Noto Sans làm font dự phòng | Trùng với lựa chọn ban đầu, nay có xác nhận từ dữ liệu của skill |
| Typography (phương án 2) | Fira Code + Fira Sans ("Dashboard Data") | ❌ Không dùng | Dùng mono cho tiêu đề không hợp UI tiếng Việt; mono chỉ dùng cho giá trị định danh |
| Màu | Navy `#1E40AF` + accent amber `#D97706` | ⚠️ Không dùng nguyên bản, giữ **petrol** (§8.2) | Amber trùng màu trạng thái "Waiting", xanh dương trùng "In Progress": nút bấm sẽ bị nhầm với trạng thái. Em giữ petrol; anh/chị chốt ở Q18 |
| Màu trạng thái | Bảng "Status Page": xanh lá vận hành / đỏ sự cố / amber bảo trì | ✅ Khớp với bảng trạng thái §8.2 | |
| Pattern | "Enterprise Gateway" (landing page: hero, logo khách hàng, Contact Sales) | ❌ Bỏ qua | Pattern cho trang marketing, không áp dụng cho app nội bộ |
| Motion | GSAP scroll reveal | ❌ Bỏ qua | App vận hành không cần hiệu ứng khi cuộn; chỉ dùng transition 150–200ms cho phản hồi thao tác, tôn trọng `prefers-reduced-motion` |
| Chart | **Bullet chart** cho KPI so với ngưỡng | ✅ Dùng cho widget "License còn trống theo SKU" (đã dùng / tổng); luôn kèm số và bảng dự phòng | |
| UX | Xác nhận hành động huỷ/không hoàn tác; toast khi thành công; bulk action (cột checkbox + action bar) | ✅ Áp dụng; bulk action cho Đối soát ("Đánh dấu đã biết" nhiều dòng) | |
| shadcn | `Table` ngữ nghĩa (thead/tbody); DataTable = shadcn Table + TanStack Table | ✅ Áp dụng | |

Checklist trước khi bàn giao (từ skill): không dùng emoji làm icon (dùng Lucide), có `cursor-pointer`, transition hover 150–300ms,
contrast ≥ 4.5:1, focus nhìn thấy rõ, tôn trọng `prefers-reduced-motion`, không vỡ layout ở các mốc 1024/1440px.

### 8.1 Ý tưởng: "Bàn điều phối" — mỗi nhân viên là một **đường ray hệ thống**
Câu hỏi cốt lõi của team mỗi ngày: *"Người này đã khớp ở mọi hệ thống chưa?"*. Vì vậy chi tiết đáng nhớ duy nhất
của giao diện là **System Rail**: một dải 7 ô cố định, luôn cùng thứ tự, cùng vị trí:

```
 SDP   Tài sản   Entra   AD   M365   BioStar   Biên bản
 [✓]    [✓]      [✓]   [◷]   [✓]    [✕]       [–]
```

Rail xuất hiện ở khắp nơi với cùng một ngữ nghĩa: hàng trong bảng Đối soát, tiêu đề trang Chi tiết Job (stepper
gom theo hệ thống), cột thu gọn trong Danh sách Job, và widget Dashboard. Nhìn một lần là đọc được trạng thái.
Mọi thứ còn lại giữ yên lặng, kỷ luật: không gradient, không bóng đổ trang trí, không card chồng card.

### 8.2 Màu (token)

| Token | Light | Dark | Dùng cho |
|---|---|---|---|
| `ink` | `#1C2430` | `#E6EAF0` | Chữ chính |
| `paper` | `#F6F7F9` | `#161B22` | Nền app |
| `surface` | `#FFFFFF` | `#1E242D` | Bảng, panel |
| `line` | `#DDE2E8` | `#2E3642` | Viền, kẻ bảng |
| `petrol` (primary) | `#0F5F6B` | `#4FB3BF` | Nút chính, link, focus ring |
| `muted` | `#5B6676` | `#9AA5B4` | Chữ phụ |

Màu trạng thái (luôn đi kèm icon + nhãn, không bao giờ chỉ dùng màu):

| Trạng thái | Màu | Icon (lucide) |
|---|---|---|
| Done / Khớp | `#1E7B4F` | `check-circle-2` |
| In Progress | `#2459C6` | `loader-circle` |
| Waiting | `#A35F00` | `clock` |
| Failed | `#BF2F2F` | `x-circle` |
| Skipped | `#667085` | `minus-circle` |
| Lệch | `#A3245A` | `alert-triangle` |

Primary dùng **petrol** (xanh dầu) thay cho xanh cobalt mặc định của mọi SaaS, đồng thời để
xanh dương dành riêng cho "In Progress" — tránh nhầm "nút bấm" với "đang chạy". Mọi cặp màu sẽ được
kiểm tra contrast ≥ 4.5:1 (chữ) / 3:1 (icon, viền) ở cả hai chế độ trước khi chốt ở Phase 1.

### 8.3 Chữ
- **Be Vietnam Pro** — font giao diện. Được thiết kế bởi người Việt, dấu tiếng Việt cân đối, không bị chồng dấu
  ở cỡ nhỏ (vấn đề thường gặp với Inter/Roboto ở 13px trong bảng dày đặc). Bật `tabular-nums` cho cột số.
- **JetBrains Mono** — **chỉ** cho giá trị định danh mà người dùng hay so sánh/copy: Mã NV, UPN, serial,
  asset tag, DN, số biên bản. Không dùng cho nhãn.
- Thang chữ: 12 (chú thích tối thiểu) · 13 (ô bảng) · 14 (nội dung) · 16 (tiêu đề panel) · 20 (tiêu đề trang) · 28 (KPI).
  Sentence case, không viết hoa toàn bộ nhãn.
- Font được đóng gói qua `@fontsource` (A8).

### 8.4 Layout & mật độ
- Sidebar 240px (thu gọn còn 56px), nhóm theo module; topbar 48px (tìm kiếm Mã NV toàn cục `Ctrl+K`, theme, user).
- Spacing gốc 4px; bảng có 2 mật độ: **Gọn** (dòng 36px, mặc định – theo `ui-ux-pro-max`) / **Thoáng** (44px).
- Căn trái toàn bộ; số căn phải; cột định danh cố định bên trái khi cuộn ngang.
- Radius phân cấp: 4px (ô, badge), 6px (input, nút), 8px (dialog, panel) — không dùng một radius cho mọi thứ.

### 8.5 Wireframe

**Đối soát theo Mã NV**
```
┌ Sidebar ─┬──────────────────────────────────────────────────────────────────────────┐
│ Tổng quan│ Đối soát › Theo Mã NV                      Lần đồng bộ: 16/11/2026 14:30 │
│          │ [Tìm Mã NV, tên…] [Phòng ban ▾] [Chỉ dòng lệch ☑] [Loại lệch ▾]          │
│ Vòng đời │                                      [Đồng bộ ngay] [Xuất Excel ▾]       │
│  Job     │ ┌──────────┬──────────────┬─SDP─┬Tài sản┬Entra┬─AD─┬M365┬BioStar┬BB─┐ │
│  Đối soát│ │ NV00123  │ Nguyễn Văn An│  ✓  │ ✓ 3  │  ✓  │ ◷  │ ✓  │  ✕    │ –  │ │
│  Mẫu BB  │ │ NV00124  │ Trần Thị Bình│  ✓  │ ⚠ 1  │  ⚠  │ ⚠  │ ⚠  │  ⚠    │ ✓  │ │
│          │ └──────────┴──────────────┴─────┴──────┴─────┴────┴────┴───────┴────┘ │
│ Hệ thống │                                    ┌ Side panel: NV00124 ───────────┐ │
│  Kết nối │                                    │ Đã offboard 10/11/2026         │ │
│  Audit   │                                    │ ⚠ Entra: vẫn enabled           │ │
│  Quyền   │                                    │ ⚠ AD: chưa ở OU Ban_Users      │ │
└──────────┴────────────────────────────────────└ [Mở Job] [Đánh dấu đã biết]  ──┘ │
```

**Chi tiết Job (Onboard – Cloud first)**
```
Job #ONB-000231 · NV00125 Lê Minh Châu · Onboard · Cloud first     [Xem trước] [Thực thi]
Rail:  SDP ✓  Tài sản ✓  Entra ✓  AD ◷  M365 –  BioStar –  Biên bản –
┌ Các bước ───────────────────────────────┬ Nhật ký ──────────────────────────────────┐
│ ✓ 1 Nhận request SDP #45122             │ 14:02 Tạo user le.chau@… (employeeId …)  │
│ ✓ 2 Gán tài sản (3)                     │ 14:03 Bắt đầu chờ đồng bộ xuống AD       │
│ ✓ 3 Tạo tài khoản Entra                 │ 14:08 Chưa thấy trên AD, thử lại lúc 14:16│
│ ◷ 4 Chờ đồng bộ xuống AD  (lần 3/12)    │                                          │
│ – 5 Gán license Office 365              │                                          │
│ – 6 Tạo user BioStar                    │                                          │
│ – 7 Đăng ký vân tay/thẻ (thủ công)      │                                          │
│ – 8 Biên bản bàn giao (in → ký → tải lên)│                                         │
└─────────────────────────────────────────┴──────────────────────────────────────────┘
```

**Kết nối hệ thống**
```
Kết nối hệ thống                                                [Thêm kết nối]
┌──────────────────────────────────────────────────────────────────────────────┐
│ ● Microsoft Entra ID – Prod        Đang hoạt động · Kiểm tra 16/11 14:00      │
│   Read ✓ (secret hết hạn 02/01/2027)   Write ✓ (⚠ hết hạn sau 12 ngày)       │
│   Dùng bởi: Vòng đời nhân sự            [Kiểm tra kết nối] [Sửa]             │
├──────────────────────────────────────────────────────────────────────────────┤
│ ● Active Directory – Prod          ✕ Lỗi: không xác thực được bind account    │
│   Read ✓   Write – chưa cấu hình (các thao tác ghi bị khoá)                  │
└──────────────────────────────────────────────────────────────────────────────┘
```
Danh sách dạng hàng có thanh trạng thái bên trái thay vì lưới card giống nhau — mỗi hệ thống có độ ưu tiên
thông tin khác nhau, và danh sách dễ quét hơn khi có 10+ kết nối.

**Confirm hành động nguy hiểm**
```
┌ Vô hiệu hoá tài khoản và chuyển sang OU Ban_Users ─────────────────────┐
│ Trần Thị Bình (NV00124) sẽ không đăng nhập được Windows, email, Teams. │
│ OU hiện tại: OU=Sales,OU=Users,DC=corp,DC=local → OU=Ban_Users,…       │
│ 7 nhóm sẽ được ghi lại vào nhật ký trước khi thay đổi.                 │
│ Nhập Mã NV để xác nhận: [________]                                     │
│                                   [Huỷ]  [Vô hiệu hoá tài khoản]       │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 9. Câu hỏi mở

### Hybrid identity
- **Q1.** Cơ chế đưa user cloud-first xuống AD on-prem là gì (bảng §7.1: a/b/c/d hay khác)? Mất bao lâu thường lệ?
- **Q2.** User cloud-first xuất hiện ở OU nào trên AD? Có move sang OU phòng ban sau đó không?
- **Q3.** Thuộc tính nào được đồng bộ, đặc biệt `employeeId` (Entra) ↔ `employeeID` (AD)? Có dùng `employeeNumber` hay extensionAttribute nào cho Mã NV không?
- **Q4.** Sau khi đồng bộ, user có chuyển thành `onPremisesSyncEnabled = true` (AD làm nguồn) không? Tenant có bật `BlockSoftMatch` không?
- **Q5.** OU `Ban_Users` có nằm trong phạm vi sync của Entra Connect không? Muốn user đã nghỉ **còn** trên Entra (disabled) hay bị xoá?
- **Q6.** Có server Entra Connect cho phép WinRM từ app không (để trigger delta sync và đọc phạm vi OU)?

### Hệ thống
- **Q7.** SDP: bản On-prem (build mấy?) hay Cloud? Mã NV đang nằm ở field nào (user field / request UDF)? Tên template Onboard/Offboard?
- **Q8.** BioStar 2 hay BioStar X (phiên bản)? Mã NV có chữ cái không (vd. `NV00123`)? Nếu có, BioStar phải bật "alphanumeric user ID".
- **Q9.** Offboard mailbox: cần chuyển shared/forward không? Nếu có, đồng ý dùng Exchange Online PowerShell (app-only certificate) như §7.4?
- **Q10.** Có Exchange on-prem (hybrid) đang quản lý thuộc tính mail không (giả định A6)?
- **Q11.** Mapping "Office 365" / "User Account": dùng SKU nào cụ thể, gán trực tiếp hay group-based licensing?

### Nền tảng
- **Q12.** Phân quyền: đồng ý dùng **App Roles** trên App Registration đăng nhập (gán cho nhóm Entra) để xác định role, còn ma trận role → permission chỉnh trong app? Hay quản lý gán role hoàn toàn trong app?
- **Q13.** Hạ tầng triển khai: K8s có sẵn (on-prem) hay VM + docker-compose? PostgreSQL dùng chung hay dựng riêng?
- **Q14.** Đồng ý **không dùng Redis/Celery**, dùng PostgreSQL làm hàng đợi (§3.3)?
- **Q15.** Có cần thông báo (email/Teams) khi Job lỗi / chờ ký / secret sắp hết hạn không? Kênh nào?
- **Q16.** Chu kỳ poll đối soát mong muốn (đề xuất 30 phút) và thời gian giữ snapshot chi tiết (đề xuất 90 ngày)?
- **Q17.** Quy tắc đặt tên: `ten.ho` (vd. `an.nguyen`) — tên đệm có dùng không (`an.nguyenvan`)? Trùng thì `an.nguyen2` hay `an.nguyen01`? UPN domain là gì?
- **Q18.** Design direction (§8): đồng ý hướng "Bàn điều phối / System Rail", màu petrol, font Be Vietnam Pro?

---

## 10. Phạm vi Phase 1 (sau khi chốt)
1. Khung monorepo, docker-compose, CI (lint, test, import-linter), `CLAUDE.md`, README.
2. Module loader + manifest, permission registry, Alembic branch `core`.
3. SSO Entra (OIDC, session cookie httpOnly) + RBAC + màn hình Quản lý quyền.
4. Secrets (AES-GCM keyring) + connector registry + Settings – Kết nối hệ thống + Test Connection
   (Entra, AD, SDP, BioStar – mức test kết nối và liệt kê quyền).
5. Audit log bất biến + màn hình Audit.
6. Design tokens, layout shell, component dùng chung (DataTable, StatusBadge, SystemRail, Stepper,
   ConfirmDangerDialog, ConnectionRow, EmptyState, Skeleton), `docs/design-system.md`.
7. Accessibility review + design critique cho các màn hình Phase 1.

---

## 11. Phase 0 – vòng 2: quyết định đã chốt & phân tích bổ sung

### 11.1 Quyết định đã chốt

| # | Quyết định |
|---|---|
| Q3 | `employeeId` (Entra) ↔ `employeeID` (AD) **có đồng bộ**. Đây là khoá đối soát chính. |
| Q4 | Sau đồng bộ user là `onPremisesSyncEnabled = true` → **AD là source of authority** cho mọi user. |
| Q5 | OU `Ban_Users` **nằm ngoài** phạm vi sync → user move vào đó sẽ bị **xoá** trên Entra (Deleted users, 30 ngày). |
| Q7 | SDP **On-prem**. Mã NV không nằm trong field riêng mà trong **nội dung mô tả** của request (§11.4). |
| Q8 | **BioStar 2**. Mã NV chỉ gồm chữ số. |
| Q9 | Offboard luôn move sang `Ban_Users`; shared/forward mailbox chỉ làm khi quản lý yêu cầu (tuỳ chọn theo Job). |
| Q12 | SSO Entra ID (OIDC) chỉ để **xác thực**; gán role **hoàn toàn trong app**. Admin đầu tiên khai báo qua env `BOOTSTRAP_ADMIN_UPNS`. |
| Q13 | Triển khai **K8s qua Rancher** → Helm chart. |
| Q14 | **Không dùng Redis**; PostgreSQL làm hàng đợi. |
| Q17 | Quy tắc đặt tên: `<tên>.<chữ cái đầu họ + đệm>` (§11.5). |
| Q18 | Đồng ý design direction "Bàn điều phối / System Rail", màu petrol, Be Vietnam Pro. |

### 11.2 Phát hiện: có Exchange hybrid → cách tạo tài khoản thực tế là "On-prem first"

Ảnh chụp menu **New → User mailbox / Linked mailbox / Office 365 mailbox** là của **Exchange Admin Center on-prem**
(`https://<exchange-server>/ecp`) trong môi trường **Exchange hybrid**. Lựa chọn "Office 365 mailbox" chạy
`New-RemoteMailbox`, thực hiện:
1. Tạo user trên **AD on-prem**, ngay tại OU được chọn trong hộp thoại (khớp với "OU tuỳ theo ticket").
2. Ghi các thuộc tính Exchange hybrid (`msExchRemoteRecipientType`, `targetAddress = …@<tenant>.mail.onmicrosoft.com`, `proxyAddresses`).
3. Entra Connect đồng bộ user lên Entra → `onPremisesSyncEnabled = true` (khớp Q4).
4. Sau đó vào admin.microsoft.com chỉ để **gán license** → mailbox được tạo trên Exchange Online.

Như vậy quy trình hiện tại thực chất là **On-prem first qua Exchange hybrid**, không phải tạo user trên Entra rồi
"chờ đồng bộ xuống". Điều này cũng giải thích vì sao không cần cơ chế Cloud → On-prem nào.

**Hệ quả với thiết kế (đề xuất):**
- Chế độ tạo tài khoản mặc định đổi thành **"Hybrid Exchange (Remote mailbox)"**:
  `New-RemoteMailbox` (OU theo ticket, UPN, sAMAccountName, mật khẩu tạm + `ResetPasswordOnNextLogon`)
  → ghi bổ sung `employeeID`, `department`, `title`, `manager`, `mobile`, `physicalDeliveryOfficeName` qua LDAPS
  → (tuỳ chọn) trigger delta sync → **chờ user xuất hiện trên Entra** (poll Graph theo `employeeId`)
  → set `usageLocation=VN` + gán license qua Graph → chờ mailbox EXO sẵn sàng.
- **Không tạo user AD trần qua LDAP** khi có Exchange hybrid: thiếu thuộc tính remote mailbox → gán license sẽ sinh
  mailbox cloud không được Exchange on-prem quản lý, gây lỗi khi chỉnh địa chỉ email về sau.
- **Không tạo user trên Entra qua Graph `POST /users`**: user cloud-only không có object AD tương ứng; trái với cách đang vận hành.
  Chế độ "Cloud first" vẫn giữ trong code ở dạng tắt, phòng khi sau này bỏ Exchange on-prem.
- Cần connector mới **`exchange`** (Exchange Management Shell từ xa qua WinRM, dùng `pypsrp`, endpoint
  `http(s)://<exchange>/PowerShell`, `ConfigurationName=Microsoft.Exchange`). Đề xuất an toàn hơn: dựng một
  **JEA endpoint** trên server quản trị chỉ cho phép đúng các lệnh cần dùng (`New-RemoteMailbox`, `Get-RemoteMailbox`,
  `Set-RemoteMailbox`, `Enable-RemoteMailbox`) → service account của app không có quyền Exchange admin đầy đủ.
- Shared mailbox trong hybrid: `Set-RemoteMailbox -Type Shared` ở on-prem + `Set-Mailbox -Type Shared` ở Exchange Online
  (cần Exchange 2016 CU21 / 2019 CU10 trở lên). Forward: `Set-Mailbox -ForwardingSmtpAddress` ở EXO.

### 11.3 Offboard: thứ tự bước khi `Ban_Users` nằm ngoài phạm vi sync

Vì move vào `Ban_Users` làm user bị **xoá** trên Entra (mất mailbox, license được trả lại, chỉ khôi phục được trong 30 ngày
bằng cách move lại vào OU có sync), thứ tự Offboard phải là:

| # | Bước | Ghi chú |
|---|---|---|
| 1 | Ghi `before_state`: OU cũ, group membership, license, thuộc tính mailbox | Đủ để khôi phục thủ công |
| 2 | Graph `revokeSignInSessions` | Cắt phiên đăng nhập ngay, không chờ sync |
| 3 | Disable user trên AD | |
| 4 | Trigger delta sync (nếu có WinRM) → chờ Entra `accountEnabled=false` | Bảo đảm user bị chặn trên Entra trước khi bị xoá |
| 5 | (Tuỳ chọn) Shared / forward mailbox | **Xung đột với bước 6**, xem bên dưới |
| 6 | Move vào `Ban_Users` (confirm nhập lại Mã NV) | |
| 7 | Trigger delta sync → chờ user vào Deleted users trên Entra | Xác nhận kết quả |
| 8 | BioStar, tài sản, biên bản… | |

⚠️ **Xung đột cần quyết định (Q19):** shared mailbox và forward đều cần object user **còn tồn tại** trên Entra.
Move vào `Ban_Users` (ngoài sync) sẽ xoá luôn mailbox, kể cả mailbox đã chuyển sang shared. Phương án:
- **(a)** Tạo OU `Ban_Users_Retained` **nằm trong** phạm vi sync, dành cho user nghỉ việc cần giữ mailbox; user vẫn disabled.
  Hết thời hạn giữ (cấu hình được, vd. 90 ngày) app nhắc chuyển tiếp sang `Ban_Users`. **(Đề xuất)**
- (b) Hoãn bước move OU tới ngày hết thời hạn giữ mailbox (Job ở trạng thái Waiting tới ngày đó).
- (c) Export mailbox ra PST trước rồi mới move (thủ công, ngoài phạm vi app).

### 11.4 Request từ SDP: đọc dữ liệu từ nội dung mô tả

Request Onboard/Offboard do hệ thống **RTR (recruit transfer resign)** tạo tự động trên SDP:
- Tiêu đề: `(RTR-<số>) <Loại biến động>/<Họ tên>/<Phòng>`; requester `RTR`.
- Thông tin nhân viên nằm trong mô tả dạng "nhãn: giá trị". Ví dụ (dữ liệu giả):

```
Loại biến động: Chính thức
A. Thông tin nhân viên
1. Họ & tên: Nguyễn Văn A
2. Mã nhân viên: 001234
3. Ngày hiệu lực: 01/12/2026
4. Chức danh nội bộ: …          5. Chức danh bên ngoài: …
6. Khối: …   7. Phòng: …   8. Bộ phận: …   9. Nơi làm việc: …
10. Số điện thoại: …
11. Quản lý trực tiếp: Trần Văn B (001200)
12. Quản lý gián tiếp: …
```

Thiết kế:
- **Parser cấu hình được** (Settings → SDP → "Mapping nội dung request"): mỗi field app cần ↔ nhãn trong mô tả
  (vd. `employee_id` ↔ "Mã nhân viên"), kiểu dữ liệu, bắt buộc hay không. Hỗ trợ mô tả dạng HTML (SDP API trả HTML).
  Đổi mẫu RTR sau này chỉ cần sửa mapping, không sửa code.
- Mã NV là **chuỗi** (giữ số 0 đầu: `003551` ≠ `3551`). Quản lý trực tiếp lấy Mã NV trong ngoặc → tra `manager` trên AD.
- Thiếu field bắt buộc / không parse được → request vào trạng thái "Cần bổ sung", hiện rõ field lỗi, cho Helpdesk sửa tay (ghi audit).
- Ngày hiệu lực → dùng để lên lịch Job (Onboard và Offboard).
- **OU đích**: bảng mapping (Khối, Phòng, Bộ phận) → OU DN trong Settings; app đọc cây OU từ AD để chọn.
  Không khớp mapping → Helpdesk chọn OU trong bước Preview.
- Khuyến nghị dài hạn (ngoài phạm vi app): đề nghị team SDP/RTR thêm các trường riêng (UDF) cho Mã NV, loại tài khoản, ngày hiệu lực.

### 11.5 Quy tắc đặt tên

Ví dụ "Nguyễn Thanh Bình": tên = `binh`, chữ cái đầu họ + đệm = `nt` → `binh.nt`.
- Bỏ dấu tiếng Việt, `Đ/đ → d`, chữ thường, bỏ ký tự không hợp lệ.
- Danh sách ứng viên khi trùng (thứ tự cấu hình được trong Settings):
  `binh.nt` → `binh.nt2` → `binh.nguyen` → `binh.nguyenthanh` → `binh.nt3` …
  App đề xuất ứng viên trống đầu tiên; Helpdesk được chọn ứng viên khác hoặc nhập tay trong bước Preview.
- "Trùng" kiểm tra trên: AD `sAMAccountName`, `userPrincipalName`, `mail`, `proxyAddresses`; Entra `userPrincipalName`,
  `mail`, `proxyAddresses`, **kể cả user đã xoá (Deleted users) và user trong `Ban_Users`** (không tái sử dụng username của người đã nghỉ).
- Giới hạn `sAMAccountName` 20 ký tự → nếu vượt, chuyển sang ứng viên kế tiếp.

### 11.6 Câu hỏi còn mở (vòng 2)

- **Q1'.** Xác nhận: Helpdesk tạo user bằng **Exchange Admin Center on-prem** (`https://<exchange>/ecp`, đăng nhập `DOMAIN\user`),
  New → **Office 365 mailbox**, chọn OU trong hộp thoại, rồi mới vào admin.microsoft.com để gán license — đúng không?
  Phiên bản Exchange Server (2016 / 2019 / SE)?
- **Q2'.** Đồng ý đổi chế độ mặc định sang **"Hybrid Exchange (Remote mailbox)"** như §11.2? Có thể dựng JEA endpoint
  (hoặc cho phép WinRM tới Exchange server bằng service account) không?
- **Q6.** Có cho phép WinRM tới server Entra Connect để trigger delta sync không? Nếu không, mỗi bước "chờ sync" sẽ chờ chu kỳ mặc định (~30 phút).
- **Q11.** SKU cụ thể cho "Office 365" và "User Account"; gán trực tiếp hay theo group?
  Loại tài khoản (Office 365 / User Account) nằm ở đâu trong request RTR (không thấy trong ảnh)?
- **Q19.** Xung đột shared mailbox ↔ `Ban_Users` (§11.3): chọn (a), (b) hay (c)?
- **Q20.** Danh sách giá trị "Loại biến động" của RTR và ý nghĩa: "Chính thức" là **nhân viên mới** hay **chuyển từ thử việc
  sang chính thức** (không cần tạo tài khoản)? Có các loại Thử việc, Thực tập, Điều chuyển, Nghỉ việc…? "Điều chuyển"
  (đổi phòng → move OU, đổi group) có cần làm trong Module 1 không?
- **Q21.** Trên BioStar 2, `user_id` đang lưu `003551` hay `3551`? Phiên bản BioStar 2?
- **Q22.** Phiên bản/build SDP on-prem? Tài sản (PC, Laptop, Màn hình…) đang gán cho user theo cách nào: field "User" của asset hay qua "Assign to request"?
- **Q23.** Rancher/K8s: ingress controller nào? Chứng chỉ TLS (CA nội bộ)? StorageClass cho PVC? PostgreSQL chạy trong cluster
  (vd. CloudNativePG) hay DB server có sẵn? Container registry nào (Harbor…)? Cluster có tới được DC (636), Exchange, BioStar,
  SDP và ra internet (Graph) không?
- **Q15/Q16** (chưa trả lời): kênh thông báo (email/Teams)? Chu kỳ poll đối soát (đề xuất 30 phút), giữ snapshot 90 ngày?

---

## 12. Điều chỉnh ưu tiên (16/11/2026) & phân tích mẫu biên bản

### 12.1 Quyết định
- **Tạm hoãn** mọi tính năng/thông tin liên quan tài khoản Microsoft (Entra ID, AD, Exchange, Entra Connect).
- **Ưu tiên** kết nối **ServiceDesk Plus** và **Suprema BioStar** để lấy dữ liệu, và xây dựng **Biên bản Bàn giao / Thu hồi** theo mẫu thật.
- Đăng nhập app: dùng **tài khoản nội bộ** (`INFRAOPS_AUTH_MODE=local`) cho tới khi có App Registration; SSO Entra đã có sẵn trong code, bật bằng cấu hình.
- PR của từng phase được merge thẳng vào `main`.

### 12.2 Kế hoạch phase cập nhật

| Phase | Nội dung |
|---|---|
| 1 ✅ | Platform Core; connector SDP + BioStar (test kết nối, quyền thực tế) |
| 2 | Adapter đọc SDP (request RTR + parser mô tả, tài sản, người dùng) và BioStar (user, nhóm, access group); trang tra cứu theo Mã NV; đối soát SDP ↔ tài sản ↔ BioStar; export Excel/CSV |
| 3 | Core template engine (docxtpl + LibreOffice) + Biên bản Bàn giao / Thu hồi từ 2 mẫu thật; số biên bản; upload bản ký |
| 4 | Workflow Onboard không có bước Microsoft: gán tài sản SDP → user BioStar → đăng ký vân tay/thẻ (thủ công) → biên bản → worklog + đóng request |
| 5 | Workflow Offboard: thu hồi tài sản → In Store → vô hiệu hoá/xoá BioStar → biên bản thu hồi; lên lịch theo ngày nghỉ việc |
| sau | Bổ sung bước Microsoft vào workflow khi đã chốt |

### 12.3 Phân tích mẫu ITD-FRM-AST-001 (Bàn giao) và ITD-FRM-AST-002 (Thu hồi)

Cấu trúc chung: header (logo, tiêu đề, *Effected date*, *Document ID* `IT/OP/FRM/2026-06/01|02`, *Page*),
**Nội dung A** (thông tin + danh mục thiết bị + cam kết + ký) và **Nội dung B** (checklist + ký). Song ngữ Việt/Anh.

Placeholder đề xuất (Jinja2 trong DOCX):

| Vùng | Placeholder | Nguồn dữ liệu |
|---|---|---|
| Ngày bàn giao / thu hồi | `{{ handover_date }}` / `{{ return_date }}` | Ngày thực hiện Job |
| Người nhận / Người bàn giao | `{{ employee.full_name }}` | Request RTR (SDP) |
| Mã nhân viên | `{{ employee.id }}` | Request RTR (giữ số 0 đầu) |
| Phòng ban | `{{ employee.department }}` | RTR: Phòng / Bộ phận (mapping cấu hình được) |
| Chức danh | `{{ employee.job_title }}` | RTR: Chức danh nội bộ |
| Địa điểm làm việc | `{{ employee.work_location }}` | RTR: Nơi làm việc |
| Bảng thiết bị (dòng lặp) | `{% for a in assets %}{{ loop.index }} · {{ a.name }} · {{ a.tag }} · {{ a.date }} · {{ a.note }}{% endfor %}` | Tài sản SDP gán/thu hồi trong Job |
| Ký – Đại diện IT | `{{ it_rep.full_name }}`, `{{ signed_date }}` | Người thực hiện Job |
| Ký – Người nhận / bàn giao | `{{ employee.full_name }}` | |
| Ký – Người kiểm tra (Nội dung B) | `{{ reviewer.full_name }}` | Chọn khi lập biên bản |
| Checklist (B) | `{{ '☑' if c.ok else '☐' }}` | Để trống (đánh tay trên giấy) hoặc tick trong app (Q24) |
| Phần mềm đã cài (B – Bàn giao) | như trên | Như trên |

Cần chỉnh nhẹ trong file mẫu khi làm Phase 3: bảng thiết bị hiện cố định 4 dòng → chuyển thành 1 dòng lặp
(không giới hạn số thiết bị, tự sang trang).

### 12.4 Câu hỏi về biên bản

- **Q24.** Checklist Nội dung B (8 mục cấu hình + 10 phần mềm khi bàn giao, 3 mục khi thu hồi): để trống cho IT
  đánh dấu tay trên bản in, hay IT tick trong app rồi in sẵn kết quả?
- **Q25.** Mẫu không có ô **Số biên bản**. Có thêm số tự sinh (`BG-YYYYMM-####` / `TH-YYYYMM-####`) vào header không
  (cạnh Document ID)? Số này dùng để tra cứu và đính kèm vào request SDP.
- **Q26.** Biên bản Thu hồi không có cột **Tình trạng** (tốt / hỏng / thiếu phụ kiện) và mục tài sản **thiếu**.
  Ghi vào cột *Ghi chú*, hay thêm cột *Tình trạng* và một dòng tổng hợp "Thiết bị chưa thu hồi"?
- **Q27.** "Tên tài sản" lấy theo **Product** (vd. "Dell Latitude 5440") hay **tên tài sản** trong SDP (vd. "HSC-LT-0123")?
  "Mã tài sản" là **Asset Tag** hay **Serial**?
- **Q28.** Ai là "Người kiểm tra / Reviewer" ở Nội dung B: trưởng nhóm IT cố định, hay chọn theo từng biên bản?

---

## 13. Quyết định vòng 3 (16/11/2026) & phạm vi Phase 2

### 13.1 Câu trả lời

| # | Quyết định | Ảnh hưởng thiết kế |
|---|---|---|
| Q20 | RTR có các loại biến động: **nhân viên mới**, **chuyển từ thử việc sang chính thức**, **thuyên chuyển** | Mapping "Loại biến động" → loại sự kiện (`onboard`, `probation_to_official`, `transfer`, `offboard`) cấu hình được; giá trị lạ hiển thị để Admin gán |
| Q21 | BioStar `user_id` = Mã NV dạng chuỗi, giữ số 0 đầu (`003551`) | So khớp trực tiếp, không chuẩn hoá số |
| Q22 | SDP on-prem build **16020**; tài sản gán cho user trong màn hình Asset, user SDP đồng bộ từ AD qua LDAP | Chủ sở hữu tài sản = user SDP; nối với Mã NV qua trường `employee_id` của user SDP (cấu hình được), dự phòng theo họ tên khi duy nhất |
| Q24 | Checklist Nội dung B được **tick trong app** rồi in sẵn | Phase 3: lưu checklist theo từng biên bản |
| Q25 | **Thêm số biên bản tự sinh** | `BG-YYYYMM-####` / `TH-YYYYMM-####` |
| Q26 | Biên bản Thu hồi **thêm cột mới** (Tình trạng) | Phase 3 chỉnh mẫu: cột Tình trạng + dòng tài sản chưa thu hồi |
| Q27 | Tên tài sản = **tên tài sản trong SDP**; Mã tài sản = **Asset Tag** | |
| Q28 | Người kiểm tra (Nội dung B) là **người cố định** | Cấu hình trong Settings của module |

### 13.2 Phạm vi Phase 2
- Core: lưu cấu hình theo module (`core_module_setting`) và bộ lập lịch nền chạy trên PostgreSQL (`core_scheduled_task` + tiến trình `worker`).
- Đọc dữ liệu bằng credential **Read**: request RTR (kèm parser nội dung mô tả), user và tài sản SDP; user BioStar (nhóm, nhóm quyền ra vào, thời hạn, số thẻ/vân tay/khuôn mặt).
- Lưu snapshot mỗi lần đồng bộ (thủ công + định kỳ) để so sánh và xem lịch sử.
- Màn hình **Đối soát theo Mã NV** (SDP request · Tài sản · BioStar) với quy tắc phát hiện lệch, bộ lọc, chi tiết, export Excel/CSV.
- Màn hình **Request RTR** (đã parse, lỗi parse), **Đồng bộ dữ liệu**, **Cấu hình module**.

---

## 14. Phase 3 – ghi chú triển khai (17/11/2026)

- Mẫu Bàn giao / Thu hồi được chuyển từ file Word của công ty (giữ nguyên bố cục) bằng
  `backend/scripts/build_form_templates.py`: số biên bản dưới tiêu đề header, bảng thiết bị 1 dòng lặp
  (không giới hạn số dòng), cột **Tình trạng** trên Biên bản Thu hồi (Tốt / Hỏng / Thiếu phụ kiện / Chưa thu hồi),
  checklist Nội dung B và phần mềm in sẵn ☑ / ☐, bảng cố định độ rộng, dòng không bị tách giữa 2 trang.
- Số biên bản cấp khi **chốt** (không cấp cho bản nháp) → không có số bị bỏ trống do nháp bị huỷ.
- Mẫu dùng font **Aptos** (Microsoft). Trên container, PDF dùng font thay thế; để giống hệt bản Word cần cung cấp
  file font Aptos (Helm `fontsSecret` / thư mục `fonts` trong compose).
- **Cần kiểm tra với SDP 16020 thật**: API đính kèm file vào request. Mặc định dùng
  `POST /api/v3/requests/{request_id}/_uploads` với field `filename`; đổi được trong Cấu hình module
  nếu bản SDP dùng đường dẫn/field khác.

---

## 15. Phase 4 – Workflow Onboard / Offboard (18/11/2026)

- Yêu cầu: cấu hình API key SDP trên giao diện (đã có từ Phase 1), lấy dữ liệu Onboard/Offboard từ SDP
  (Phase 2) và **chạy quy trình** Onboard/Offboard (phase này). Bước Microsoft vẫn tạm hoãn.
- Job nháp tự tạo sau mỗi lần đồng bộ cho request loại `onboard` / `offboard` (tắt được trong Cấu hình module).
  Request loại *Thử việc → chính thức* và *Thuyên chuyển* chưa có quy trình.
- Onboard chờ user SDP xuất hiện (tài khoản AD do Helpdesk tạo, LDAP import vào SDP), kiểm tra lại mỗi 15 phút,
  tối đa 72 giờ.
- **Cần kiểm tra với hệ thống thật (nên làm trên môi trường Test):**
  - SDP 16020: `PUT /api/v3/assets/{id}` với `input_data` `{"asset":{"state":{"name":…},"user":{"id":…}}}`;
    ghi chú `POST /api/v3/requests/{id}/notes`; đổi trạng thái `PUT /api/v3/requests/{id}`; tìm user theo trường
    Mã NV; tìm tài sản theo `user.id`; đính kèm file (đường dẫn/field chỉnh trong Cấu hình module).
  - BioStar 2: `GET/POST/PUT /api/users`, `DELETE /api/users?id=…`, nhóm người dùng / nhóm quyền ra vào.

---

## 16. Phase 5 – Vai trò & module Công việc Helpdesk (23/11/2026)

**Yêu cầu:** SSO Entra ID; vai trò Manager / Operator / Viewer; đồng bộ task Helpdesk/Support trên SDP theo từng
Operator (đã thực hiện, đang chờ, quá hạn); Manager giao/chuyển task khi Operator nghỉ phép; thống kê theo tuần,
tháng, quý, 6 tháng, 1 năm hoặc theo lịch. Nguồn dữ liệu của app: SDP (task, user, tài sản của user cho offboard)
và BioStar (user ra vào). Không có nguồn Microsoft.

**Quyết định đã chốt:**

| Câu hỏi | Trả lời |
|---|---|
| Chuyển task có ghi sang SDP? | **Có** – đổi Technician của request trên SDP (credential Write), chạy trong worker, đọc trước khi ghi. |
| Nguồn vai trò khi SSO | **Gán trong app** (như Q12). Đăng nhập SSO lần đầu = Chỉ xem. SSO Entra đã có từ Phase 1 (`INFRAOPS_AUTH_MODE=oidc`). |
| Người backup khi nghỉ phép | **Chuyển thủ công**: Manager chọn nhiều task rồi chuyển hàng loạt. Không quản lý lịch nghỉ. |
| Giao diện | Hướng **B · Phòng điều khiển** (mockup `docs/design/redesign-mockup.html`) – áp dụng ở Phase 7. |

**Triển khai:**
- Vai trò `helpdesk` đổi tên thành `operator` (migration `0005_core`, giữ nguyên quyền đã chỉnh); thêm `manager`
  = quyền Operator + đóng Job bắt buộc + xem nhật ký + quyền module Công việc. Quản trị (toàn quyền) giữ nguyên.
- Module `workload` (bảng `workload_technician`, `workload_ticket`): đồng bộ tăng dần theo `last_updated_time`
  (chồng lấn 1 giờ). Trạng thái task suy từ tên trạng thái SDP theo cấu hình; quá hạn = đang mở và quá `due_by`,
  hoặc hoàn tất sau `due_by`. Thống kê nhóm theo ngày/tuần/tháng tuỳ độ dài kỳ, tính theo giờ Việt Nam.
- Chuyển việc = workflow `workload.reassign` (1 bước tự động, `before_state` lưu Technician cũ).

**Cần kiểm tra với SDP 16020 thật:**
- `GET /api/v3/technicians` (trường `email_id`), danh sách request có `technician`, `due_by_time`,
  `completed_time` (hoặc `resolved_time`); điều kiện tìm `last_updated_time greater than` và `group.name` nhiều giá trị.
- `PUT /api/v3/requests/{id}` với `{"request":{"technician":{"id":…}}}`: SDP có thể từ chối nếu technician
  không thuộc Group của request → lỗi hiện ở banner chuyển việc.

**Phase 6 (yêu cầu mới, chưa làm):** lưu đồ các bước Onboard/Offboard, checklist từng bước, mỗi bước cần Operator
kiểm tra + xác nhận hoàn tất **kèm bằng chứng** mới hợp lệ. Câu hỏi cần chốt trước khi làm: loại bằng chứng
(ảnh chụp màn hình, file PDF, ghi chú, liên kết) và bắt buộc ở mọi bước hay chỉ bước được đánh dấu; ai sửa
checklist (Manager trên giao diện hay cố định trong code); bước tự động (đã ghi qua API) có cần Operator xác nhận lại không.

**Bổ sung phân quyền (23/11/2026):**
- Operator **chỉ thấy task và thống kê của mình** (API ép bộ lọc theo technician đã liên kết; quyền
  `workload.tickets.view_all` mở xem tất cả – mặc định Manager, Supervisor, Chỉ xem).
- Vai trò mới **Supervisor** (giữa Operator và Manager): quyền Operator + xem task mọi Operator + điều phối/chuyển task.
  Không cấu hình hệ thống/module, không quản lý người dùng. Migration `0006_core` tạo vai trò cho DB đang chạy.
- Manager thêm quyền cấu hình module Vòng đời và mẫu biên bản. Kết nối hệ thống và quản lý người dùng vẫn chỉ
  Quản trị (cấp `core.rbac.manage` cho Manager sẽ cho phép tự gán vai trò Quản trị).
- Job chuyển việc chỉ hiện với người có quyền điều phối.

**Phase 6 – câu trả lời (23/11/2026):**
- Bằng chứng: ảnh chụp màn hình, file PDF/tài liệu, ghi chú, liên kết (một bước có thể nhận nhiều loại).
- Chỉ **bước được đánh dấu** trong checklist mới bắt buộc bằng chứng; bước tự động hợp lệ nhờ nhật ký API.
- **Manager sửa checklist trên giao diện** (có phiên bản + nhật ký; Job đang chạy giữ checklist lúc bắt đầu).
- Operator xác nhận là đủ, **không** cần Manager duyệt lại.

---

## 17. Phase 6 – Lưu đồ, checklist và xác nhận kèm bằng chứng (23/11/2026)

Theo câu trả lời ở §16:
- **Trạng thái bước mới `verify` (Chờ kiểm tra).** Với quy trình bật `verify_steps` (Onboard, Offboard), mỗi bước
  tự động hoặc thủ công sau khi làm xong sẽ dừng ở `verify`. Bước sau chỉ chạy khi Operator xác nhận: tick đủ mục
  checklist, và có ≥ 1 bằng chứng nếu bước được đánh dấu. *Báo không đạt* (bắt buộc lý do) chuyển bước sang lỗi →
  sửa → *Chạy lại* (bước đọc trạng thái hiện tại trước khi ghi). Bước đang chờ kiểm tra không bỏ qua được.
- **Bằng chứng:** ảnh PNG/JPG (dán ảnh chụp màn hình), PDF/DOCX (kiểm tra magic bytes, lưu qua core storage),
  liên kết http(s), ghi chú. Sửa/xoá được đến khi bước được xác nhận; sau đó cố định. Mọi thay đổi ghi nhật ký.
- **Checklist có phiên bản** theo quy trình (`core_workflow_checklist`): phiên bản 0 = mặc định trong code,
  Manager (`core.workflow.checklist.manage`) lưu phiên bản mới trên trang *Lưu đồ quy trình*. Job chụp checklist khi
  bắt đầu (`core_job.checklist_version`), Job đang chạy không bị ảnh hưởng khi sửa. Job bắt đầu trước khi nâng cấp
  không yêu cầu kiểm tra.
- **Lưu đồ:** trang *Lưu đồ quy trình* và nút *Lưu đồ* trên Job (trạng thái từng bước + checklist đã tick).
- Checklist mặc định: bước ghi SDP/BioStar và bước thu hồi/đăng ký vân tay **bắt buộc bằng chứng**; kiểm tra
  request, xác định user SDP, biên bản, đóng request chỉ cần tick checklist. Manager chỉnh lại được.

---

## 18. Phase 7 – Giao diện “Phòng điều khiển” (23/11/2026)

- Áp dụng hướng **B** đã chọn (mockup `docs/design/redesign-mockup.html`) cho toàn app; chi tiết trong
  `docs/design-system.md`.
- Khung mới: **rail phân hệ** (Tổng quan · Vòng đời · Công việc · Hệ thống ở dưới cùng) + **menu con** của phân hệ
  đang mở; màn hình hẹp hiện menu con thành thanh cuộn ngang. Thêm mục *Job onboard / offboard* vào menu
  (trước đây chỉ vào được từ request/dashboard).
- Token: slate + cobalt, `rail`, `shadow-card`, bo góc 10px cho panel, badge trạng thái dạng viên thuốc; font Inter
  (bỏ Be Vietnam Pro). Mọi cặp chữ/nền ≥ 4,5:1 và viền điều khiển/viền focus ≥ 3:1 ở cả hai giao diện (đã tính).
- Ô KPI chỉ tô màu khi số lỗi/cần chú ý > 0.
- axe-core: 0 lỗi trên 16 trang + trang đăng nhập, sáng và tối.

---

## 19. Sửa theo critique giao diện (23/11/2026)

Critique (`/impeccable critique`, 25/40) → đã sửa toàn bộ:
- **An toàn thao tác:** hộp thoại *Chuyển việc* liệt kê các request sẽ chuyển và người đang xử lý, nút ghi rõ
  "Chuyển N task cho {tên}". Xác nhận bước tự lưu liên kết/ghi chú đang gõ dở (trước đây bị mất); lỗi hiện ngay
  cạnh checklist và khung bằng chứng; *Huỷ Job* và *Buộc đóng Job* tách vào mục "Kết thúc Job sớm" kèm giải thích.
- **Ngôn ngữ:** một tên cho trạng thái chờ ("Chờ Operator kiểm tra bước N"); tiêu đề/danh sách Job nói rõ đang chờ
  gì; nhãn tiếng Việt cho mọi hành động trong Nhật ký kiểm tra; bỏ chữ hoa toàn bộ; lưu đồ định nghĩa dùng gạch
  đầu dòng thay cho ô tick.
- **Tổng quan theo vai trò:** widget *Công việc Helpdesk* (Operator: task của mình; Manager/Supervisor: quá hạn,
  chưa giao) và *Cần xử lý tiếp* cho Job; lần đầu (chưa có kết nối) hiện 4 bước bắt đầu thay cho các ô số 0.
  Màn trống Đối soát dẫn tới *Thêm kết nối* khi chưa có kết nối.
- **Điện thoại:** bước hiện tại lên trước danh sách bước, hết tràn ngang, nút *Chụp ảnh* mở camera làm bằng chứng.

**Critique lần 2 (28/40) → đã sửa:** Ctrl K (và mọi hộp thoại có ô nhập) focus đúng ô nhập; trên điện thoại rail
thành thanh tab ở đáy, thanh *Xác nhận / Báo không đạt* dính đáy, dòng checklist cao 44px, đầu trang Job có
"Bước N/T"; danh sách Job gộp cột tiến độ, chip lọc cùng kiểu trang Công việc (chip 0 làm mờ); nút *Huỷ Job* /
*Buộc đóng Job* cùng kiểu nguy hiểm; số 0 không tô màu; ticket quá hạn ghi "Trễ N ngày" (đỏ từ 7 ngày), chỉ hiện
trạng thái SDP khi khác thường; biểu đồ ghi "(0 trong kỳ)" cho chuỗi trống.

## 20. Phase 8 – Việc của tôi, người phụ trách Job, đề xuất mua thiết bị (23/11/2026)

Quyết định (theo trả lời của product owner):
- **Người phụ trách Job = technician của request RTR trên SDP.** Sync đọc technician của request và cập nhật
  `assignee` của Job (`source=sdp`). *Chuyển Job* trong app chạy workflow `lifecycle.assign` ở worker: tìm
  technician theo e-mail, đọc request, chỉ PUT khi khác, rồi ghi `core_job_assignment` (`source=app`, người
  chuyển, lý do, bước đang chạy). Quyền `lifecycle.job.assign` (manager, supervisor).
- **Tài khoản Operator tự tạo** cho technician có e-mail chưa có tài khoản (`auto_create_users`, mặc định bật;
  bỏ qua technician đã map tay hoặc trùng UPN/e-mail), ghi audit `workload.user_created` (actor `system`).
- **Trạng thái task:** `phase` = `pending` / `in_progress` / `on_hold` từ trạng thái SDP (cấu hình được);
  đổi cấu hình thì phân loại lại toàn bộ.
- **Đề xuất mua thiết bị chỉ trong app** (`workload_purchase_request`): gợi ý theo từ khoá (thay thế / nâng cấp /
  sửa chữa) trên tiêu đề + category; luồng `proposed → approved → ordered → received`, `rejected` (cần lý do) có
  thể mở lại; xuất Excel. Không ghi gì lên SDP.
- **Lưu đồ swimlane theo người** (core `Swimlane`): mỗi người phụ trách một làn, mũi tên nét đứt nhảy làn tại
  điểm chuyển giao, bước hiện tại nhấp nháy (tắt khi giảm chuyển động); bản checklist cũ nằm trong mục mở rộng.
- **Portal `/me/work`** là trang core; module khai báo `portal` section (lifecycle: Job của tôi; workload: task
  và gợi ý mua). `GET /api/core/jobs?assignee=me&workflows=…` cho danh sách Job theo người.

## 21. Phase 9 – PO tổng, bảng giá, engine kho & cấp phát (23/11/2026)

Quyết định (theo trả lời của product owner):
- **Band lấy từ request RTR** (nhãn cấu hình được, mặc định “Band”); nhập tay trên app khi thiếu/sai
  (`lifecycle_request.band_override`, audit `lifecycle.band_set`).
- **Đơn giá từ bảng giá** (`workload_catalog_item`) do Supervisor/Manager cập nhật sau khi đối tác báo giá
  (`workload.catalog.manage`). Giá đổi → PO nháp được gom lại; PO đã chốt giữ giá lúc chốt (`unit_price` đóng băng).
- **Gom PO**: chỉ đề xuất **đã duyệt**; duyệt cần ≥1 bằng chứng Function Head (`workload_purchase_evidence`, file
  qua core storage, magic-byte) và thiết bị có giá. Thuật toán first-fit theo thời điểm duyệt (`po.pack`, có unit
  test); hạng mục đơn lẻ vượt hạn mức nằm riêng một PO và được cảnh báo. `repack` chạy sau duyệt/từ chối, đổi giá,
  đổi hạn mức, dưới advisory lock. PO nháp chưa có số; số `PO-<năm>-<STT>` cấp khi chốt.
- **Chốt PO** (`workload.po.close`, Supervisor/Manager): kiểm tra tổng tiền người dùng đã thấy (`po_changed` nếu
  vừa đổi), chuyển đề xuất sang `ordered`, audit `workload.po_closed`. **Email nháp = file .eml** (`X-Unsent: 1`,
  mở bằng Outlook), mẫu tiêu đề/nội dung Jinja sandbox trong cấu hình (kiểm tra cú pháp khi lưu), đính kèm Excel
  chi tiết và bằng chứng. Không dùng Exchange (tích hợp Microsoft vẫn tạm hoãn).
- **Engine kho & cấp phát** (`lifecycle/allocation.py`, hàm thuần có test): band → tiêu chuẩn → tài sản In Store
  từ snapshot đồng bộ gần nhất; ưu tiên ngày hiệu lực sớm; tài sản đã chọn trên Job nháp được giữ. Thiếu → gợi ý
  lập đề xuất mua (liên kết sang module workload qua URL, không import chéo module).
- **Tooltip hướng dẫn**: core `HelpTip` (nút “?” mở ghi chú, chạm/bàn phím được, Esc đóng) trên các phần mới.

## 22. Phase 10 – Nhận hàng → nhập kho SDP (24/11/2026)

Product owner chọn khép vòng mua sắm của phase 9:
- Bảng giá có thêm **Sản phẩm trên SDP** (`workload_catalog_item.sdp_product`). Có giá trị → thiết bị được quản lý
  tài sản; trống → linh kiện/sửa chữa, nhận hàng chỉ đổi trạng thái.
- `ordered → received` không còn là thao tác tay: `POST /api/workload/purchases/{id}/receive` (quyền
  `workload.purchase.manage`). Thiết bị có sản phẩm SDP cần đủ serial (không trùng) = số lượng; API tạo Job
  `workload.receive` (worker). Bước ghi đọc trước theo `serial_number`, chỉ tạo tài sản còn thiếu (trạng thái
  `asset_state_in_store`, mặc định “In Store”, tên = asset tag hoặc serial), `before_state` ghi serial đã có, lỗi
  thì không đổi trạng thái đề xuất và bấm Thử lại an toàn. Xong: đề xuất `received` + `received_assets`, audit,
  và `request_run("lifecycle.sync")` để Kho & cấp phát thấy hàng mới (bỏ qua nếu module lifecycle không cài).
- Không tự gán tài sản mới cho onboard: engine cấp phát phase 9 đã gợi ý tận dụng sau khi đồng bộ; Operator vẫn
  xác nhận bằng “Chọn tài sản tận dụng vào Job”.

## 23. Phase 11 – Báo giá: 3 báo giá PC/Laptop, giá từ PDF, Operator không thấy giá (24/11/2026)

Quyết định (theo trả lời của product owner):
- **Operator chỉ đề xuất thiết bị.** Quyền mới `workload.price.view` (manager, supervisor): đơn giá, thành tiền,
  báo giá, PO (`/pos`, cột PO), Bảng giá có giá và cột giá trong Excel chỉ dành cho người có quyền này; API ẩn ở
  serializer (`_full(..., user)`), danh sách Bảng giá của Operator chỉ còn tên/nhóm/quy cách.
- **3 báo giá theo từng đề xuất**: nhóm `quote_categories` (mặc định PC, Laptop, Desktop, Workstation) được định giá
  bằng `workload_purchase_quote` (đối tác, đơn giá, file PDF magic-byte). `quote_price` = giá thấp nhất, dùng cho
  PO/gom PO. Duyệt cần ≥1 báo giá; giá thấp nhất > `quote_threshold_vnd` (20 triệu) cần ≥ `quotes_required` (3).
  Báo giá chỉ sửa khi đề xuất chưa duyệt; file đính kèm email chốt PO. Quy tắc là hàm thuần `quote_problem`.
- **Giá từ PDF** cho thiết bị khác: `POST /catalog/quote-pdf` đọc lớp chữ bằng pypdf (PDF scan → báo lỗi
  `pdf_no_text`), `match_prices` (hàm thuần, có test) khớp tên thiết bị (bỏ dấu, ≥60% từ) và lấy số tiền nhỏ nhất
  trên dòng (hoặc dòng kế tiếp). Chỉ là gợi ý: Supervisor xác nhận qua `POST /catalog/apply-quote` (file phải do
  chính người đó tải lên), giá + đối tác + ngày + file lưu vào Bảng giá, audit từng dòng, gom lại PO nháp.

## 24. Phase 12 – Nhận diện báo giá nhà cung cấp, không có hàng, email trình duyệt PO (24/11/2026)

- **Nhà cung cấp** (`workload_supplier`, quyền sửa `workload.catalog.manage`, xem `workload.price.view`): tên,
  từ khoá nhận diện (mã số thuế, tên miền…, so khớp không dấu), `price_position` (0 = số tiền nhỏ nhất trên dòng,
  N = số tiền thứ N từ trái theo mẫu của họ), website. Chỉ 4–5 nhà cung cấp nên chọn cấu hình theo mẫu thay vì
  học máy. `detect_supplier` / `pick_price` là hàm thuần có test.
- Đọc PDF: Bảng giá (`/catalog/quote-pdf`) và báo giá từng đề xuất (`/purchases/{id}/quotes/read`, gợi ý nhà cung
  cấp + đơn giá; file được lưu và dùng lại bằng `file_id` khi thêm báo giá, chỉ người tải lên mới dùng được).
- **Không có hàng**: `workload_purchase_quote.out_of_stock` + ảnh/PDF chụp website, `unit_price` rỗng. Tính vào số
  báo giá bắt buộc (`quote_problem(prices, out_of_stock, …)`), vẫn cần ≥1 báo giá có giá.
- **Email trình phê duyệt PO** (Head of IT, Finance): `.eml` có bản text và HTML; biến mới `{{ items_table }}`
  (bản HTML là bảng so sánh báo giá, giá được chọn, không có hàng – mọi giá trị người dùng đều escape); đính kèm
  thêm PDF báo giá và ảnh không có hàng. Mẫu mặc định đổi sang lời trình duyệt; hệ thống đã lưu mẫu cũ giữ nguyên
  (`items_text` cũng hiện thành bảng trong bản HTML).

## 25. Sửa theo critique lần 3 (24/11/2026)

Critique 27/40 (sau phase 8–12) → đã sửa:
- **Job đứng yên**: `job_out.stalled_minutes` (Job `running` không được worker cập nhật quá 10 phút). Trang Job báo
  “Bước tự động chưa chạy sau X – worker có thể đang dừng… không cần bỏ qua bước”, bước tự động đang chạy có
  thông báo tiến độ; badge “Đứng yên X ở bước N” ở danh sách Job, Tổng quan (“Cần xử lý tiếp”). Bộ đếm thống nhất:
  “Đang ở bước N/T · xong M”.
- **Đề xuất mua**: hộp thoại Duyệt có bối cảnh (người đề xuất, người dùng, nguồn, lý do) và cảnh báo trùng (cùng
  thiết bị + người dùng đang chờ/đã duyệt); tên người đề xuất thay email (`created_by_name`); mã PO/nguồn không
  xuống dòng; **duyệt/từ chối hàng loạt** (`POST /purchases/bulk`, từng đề xuất kiểm tra như duyệt lẻ trong
  savepoint, cái không đạt giữ nguyên và báo lý do); lý do nút Duyệt bị khoá gắn `aria-describedby`; dạng thẻ trên
  điện thoại.
- **Ghi ra ngoài**: Nhập kho SDP nêu kết nối đích (`GET /purchases/receive-target`), PO, “không tự xoá được”;
  Enter chuyển sang serial kế tiếp (máy quét mã vạch); Chốt PO hiện người nhận email trình duyệt.
- **Tổng quan**: thẻ bắt đầu không còn nói “số liệu trống”; “Đang mở” cùng định nghĩa với trang Job; số 0 trung
  tính; “0 nhân viên” là cảnh báo.
- Điện thoại: menu con tự cuộn tới mục đang chọn, tab không xuống dòng, trang Kho đưa nhân viên lên trước KPI.
- Câu chữ: Việc của tôi “Job đang giao cho bạn phụ trách”, gợi ý mua có HelpTip “Không cần”, mô tả trang Đề xuất
  mua rút gọn, thanh hạn mức PO ≥90% cho biết đề xuất nào sẽ sang PO mới.
- (Phát hiện “Job chuyển giao không hiện ở Việc của tôi” là lỗi dữ liệu demo sửa tay bằng SQL, không phải lỗi.)

## 26. Phase 13 – Hướng tối giản: làm từng bước (24/11/2026)

Product owner chọn hướng **wizard tối giản cho Operator** (app cung cấp thông tin chính xác, Operator xác nhận thay vì
nhập), triển khai lần lượt: Onboard/Offboard (phase 13) → đề xuất mua (14) → “Việc tiếp theo” (15) → nhận hàng (16).
Quyết định:
- Wizard cho Operator, màn đầy đủ cho Supervisor/Manager (giám sát, ngoại lệ); chuyển qua lại bằng `?view=`.
  Mặc định theo quyền `lifecycle.job.assign` (người điều phối).
- **Điền sẵn, Operator bấm xác nhận** – không bước ghi nào chạy mà chưa có người xem. Mỗi giá trị biết trước có
  nhãn nguồn (“khớp Mã NV …”, “gợi ý từ kho”).
- Core `Wizard` / `WizardProgress` (`core/ui/wizard.tsx`): một câu hỏi mỗi màn, một nút chính, focus vào tiêu đề
  khi đổi bước, lý do nút bị khoá gắn `aria-describedby`, thanh hành động dính đáy trên điện thoại; quy trình > 5
  bước hiển thị “Bước N/M · tiếp theo: …”.
- `GET /api/lifecycle/jobs/{id}/prepare`: thông tin RTR, user SDP khớp Mã NV (snapshot), kế hoạch cấp phát của
  request (`build_plan` dùng chung với Kho & cấp phát).

## 27. Phase 14 – Đề xuất mua từng bước (24/11/2026)

- Trang `/workload/purchases/new` (core `Wizard`) thay hộp thoại đề xuất: Thiết bị → Người dùng & lý do → Bằng chứng
  Function Head → Xem lại & gửi; màn “Đã gửi” chỉ việc tiếp theo. Không có giá (Supervisor định giá khi duyệt).
- Điền sẵn qua URL (không import chéo module): `ticket`, `ref`, `item` (tiêu đề request), `kind`, `employee`
  (người yêu cầu), `reason`; từ Kho & cấp phát: `source=onboard`, `ref`, `item`, `catalog`, `qty`, `employee`.
  Link cũ `?new=1&…` chuyển hướng sang trang mới.
- Bằng chứng: nút chính bị khoá đến khi có file (lý do gắn vào nút); lối phụ “Chưa có – bổ sung sau” vẫn gửi được
  và màn xem lại/đã gửi nhắc bổ sung. Hàm hỗ trợ bằng chứng chuyển sang `workload/evidence.tsx`.
- Sửa lỗi: danh sách file đọc sau khi đã xoá giá trị input (file chọn bị mất) – sao chép trước khi xoá.

## 28. Phase 15 – Việc tiếp theo (24/11/2026)

- Hook mới trong manifest `NextActionSource(key, permission, load(session, user))` – cùng kiểu dashboard widget,
  core không import module. `GET /api/core/me/next` gộp mọi nguồn người dùng có quyền, sắp theo `priority`
  (0 làm ngay · 1 quá hạn/gấp · 2 sắp đến hạn · 3 cần biết · 4 gợi ý) rồi theo hạn; nguồn lỗi được bỏ qua và báo tên.
- Lifecycle (`next_actions.job_item`, hàm thuần có test): Job giao cho người đó – bước chờ kiểm tra / nhập Mã NV /
  thủ công và bước lỗi (0), nháp cần chuẩn bị (1 nếu hiệu lực ≤ 3 ngày, 2 nếu xa hơn), đứng yên (3); link mở wizard.
- Workload: task quá hạn (1) / đến hạn trong ngày (2), đề xuất của mình chưa có bằng chứng (2, mở thẳng đề xuất qua
  `?open=`), gợi ý mua (4, mở wizard điền sẵn); Supervisor thấy một mục “N đề xuất chờ duyệt” (1).
- Việc của tôi: thẻ “Việc tiếp theo” + nút *Làm việc tiếp theo*, danh sách theo nhóm ưu tiên, nhóm cũ trong
  “Xem theo nhóm”; wizard Job và màn “Đã gửi” đề xuất có lối “Việc tiếp theo” quay lại hàng chờ.

## 29. Phase 16 – Nhận hàng từng bước (24/11/2026)

- Wizard `/workload/purchases/receive` (quyền `workload.purchase.manage`): Chọn PO (PO đã chốt còn hạng mục đã đặt
  chưa nhận) → Serial từng máy (Enter sang ô kế tiếp, kiểm tra thiếu/trùng trong cả PO) → Xác nhận (số tài sản,
  kết nối SDP, không tự xoá được, đồng bộ Kho sau đó) → Kết quả (theo dõi Job nhận hàng, Job onboard còn thiếu máy).
- Mỗi hạng mục vẫn gọi `POST /purchases/{id}/receive` (workflow `workload.receive` – idempotent, giữ serial đã có).
  Tab PO có nút *Nhận hàng* mở wizard đúng PO; dialog nhận hàng cũ giữ cho màn Supervisor.
- Việc tiếp theo: “N hạng mục đã đặt mua chờ nhận hàng” (ưu tiên 3) cho người có quyền quản lý đề xuất.
- Core `Field` giữ `id` do control tự đặt (để chuyển focus), chỉ sinh id khi không có.

## 30. Phase 17 – Tổng quan, nhận hàng nhanh, critique luồng Operator (24/11/2026)

- Critique luồng Operator (Việc của tôi, Job wizard, Đề xuất mua, Nhận hàng): 24/40. PO chọn sửa: hàng chờ ưu tiên
  Job, thiếu máy → lập đề xuất, bước Job đang chạy, đề xuất điền sẵn; Operator được nhận hàng; mã tài sản năm 4 số.
- **Tổng quan** đầu Việc của tôi: `NextActionSource.summary` (tuỳ chọn) trả `{key, group, label, count, href}`,
  `GET /api/core/me/summary` gộp theo nhóm trễ hạn / đến hạn 3 ngày / đang mở / đã xong 7 ngày (task SDP + Job).
- Hàng chờ: task SDP quá hạn / đến hạn trong ngày gộp thành **một** mục mỗi nhóm (không có hạn → xếp sau Job cùng mức).
- Nhận hàng: quyền mới `workload.purchase.receive` (Operator, Supervisor, Manager); `GET /purchases/receivable` – PO đã
  chốt còn hàng chờ nhận, **không có giá**. `POST /purchases/receive/extract` đọc serial từ biên bản bàn giao: Excel
  (cột tiêu đề Serial/S/N/Số serial, kèm cột Asset tag/Mã tài sản), PDF có lớp chữ (nhãn “S/N:” hoặc bảng có cột
  Serial – token lặp nhiều dòng là model, bị bỏ). File chỉ đọc, không lưu; serial điền vào ô trống, khớp theo tên thiết bị.
- Mã tài sản gợi ý `<prefix>-<năm>-<mã loại>-<4 ký tự cuối serial>` (mặc định `HCM-2026-LT-1234`); prefix và bảng mã
  theo nhóm bảng giá trong cấu hình (`asset_tag_prefix`, `asset_tag_codes`, nhóm khác lấy chữ cái đầu); sửa tay thì
  không bị ghi đè; mã trùng trong PO bị chặn. Serial đang nhập được giữ khi tải lại trang (sessionStorage).
- Job wizard: dòng “Bạn cần: …” / “Không cần làm gì …” thay trạng thái; bước chưa chạy không hiện checklist, đứng yên
  không hiện “Bỏ qua bước”; thiếu thiết bị → nút *Lập đề xuất mua* điền sẵn (hiện “Đã đề xuất” khi có), gửi xong quay lại Job.
- Đề xuất từ request: tiêu đề request hiện làm ngữ cảnh, thiết bị chỉ điền khi khớp rõ bảng giá; `Wizard` focus ô
  `[data-autofocus]` của bước nếu có.

## 31. Phase 18 – Đăng nhập khi chưa có HTTPS (25/11/2026)

- Sự cố khi triển khai: tạo admin xong đăng nhập không được – `POST /auth/login` trả 204 nhưng `GET /me` vẫn 401 vì
  trang mở bằng `http://<ip>:8080`, cookie phiên có cờ `Secure` nên trình duyệt bỏ.
- `GET /api/core/auth/config` trả thêm `cookie_secure`; trang đăng nhập (trên http://, trừ localhost) hiện cảnh báo
  *Cần mở trang bằng HTTPS* kèm liên kết https://, và sau khi đăng nhập kiểm tra lại `/me` để báo lỗi rõ ràng thay vì
  quay về trang đăng nhập. Không đổi cơ chế bảo mật: môi trường thật vẫn cần HTTPS; chỉ khi thử nghiệm mới đặt
  `INFRAOPS_SESSION_COOKIE_SECURE=false`.
- Cổng mặc định của docker compose đổi từ 8080 sang **80 (HTTP) / 443 (HTTPS)**: container `web` tự phục vụ HTTPS khi có
  `./certs/tls.crt` + `tls.key` (script `docker-tls.sh` lúc khởi động bật `listen 8443 ssl` và chuyển HTTP sang HTTPS),
  không cần nginx trên máy chủ; không có chứng chỉ thì chỉ HTTP. Kubernetes không đổi (ingress lo TLS, không gắn
  chứng chỉ). Máy chủ đã cài theo cách cũ: sửa `INFRAOPS_HTTP_BIND` trong `.env` (bỏ `8080` hoặc giữ
  `127.0.0.1:8080` nếu vẫn dùng nginx máy chủ) và thêm `INFRAOPS_HTTPS_BIND`.

## 32. Audit toàn repo và sửa lỗi (25/11/2026)

- Audit (ponytail-audit) 3 phần: core (auth, kết nối, triển khai), Công việc Helpdesk (đề xuất, PO, nhận hàng),
  workflow + Vòng đời nhân sự. Đã sửa toàn bộ 28 phát hiện, mỗi phát hiện có test.
- Đáng chú ý: worker gắn volume `files` (bước đóng request đọc được biên bản đã ký); pump workflow không còn giới hạn
  20 Job (Job mới không bị kẹt sau Job chờ người); tổng quan Việc của tôi không lỗi khi có Job hoàn tất; PO không chốt
  được khi còn hạng mục chưa có giá và phải đúng danh sách hạng mục đã xem; Operator chạy lại được Job nhận hàng;
  serial không dùng cho hai đề xuất; đổi máy chủ của kết nối thì xoá credential; SSO không chiếm tài khoản đã gắn
  danh tính Microsoft khác; khoá tài khoản đếm đúng khi đăng nhập sai song song; đổi mật khẩu đăng xuất các phiên khác;
  IP trong nhật ký không giả mạo được; đóng request SDP không đính kèm/ghi chú trùng khi chạy lại; dữ liệu thô của
  đồng bộ chỉ giữ cho vài lần gần nhất.

## 33. API key SDP cá nhân (25/11/2026)

- Yêu cầu: quyền đọc/ghi SDP khi thực hiện onboard, offboard, cấp phát/nhận hàng, chuyển việc phải do tài khoản của
  chính người thực hiện chịu trách nhiệm (SDP ghi nhận đúng người), không dùng key Write chung.
- Quyết định (đã hỏi chủ sản phẩm): thiếu key thì **chặn** – bước chờ, không dùng tạm key chung; phạm vi: Job
  onboard/offboard (đọc + ghi, theo người phụ trách Job, chưa giao thì người tạo), nhận hàng (người bấm), chuyển việc
  (Manager/Supervisor bấm), đính kèm biên bản đã ký (người bấm); đồng bộ nền giữ credential Read chung.
- Core: bảng `core_user_credential` (mã hoá AES-GCM, AAD gắn user + kết nối), `open_connection(..., as_user=)`,
  `PersonalCredentialMissing` (engine chuyển bước sang chờ 2 phút/lần), API `/api/core/me/credentials` (không bao giờ
  trả secret; kiểm tra dùng `test_connection` – không ghi dữ liệu), audit đặt/xoá/kiểm tra key. Connector khai báo
  `personal_credentials` (SDP).
- UI: trang **Khoá API của tôi** (menu tài khoản), "Việc của tôi" có việc "Nhập API key cá nhân" khi người có quyền
  thực hiện Job/nhận hàng/chuyển việc chưa có key.
- Tiếp theo: trang tồn kho mới (Mới / Thu hồi / Chờ thanh lý theo state SDP, thanh lý = state Disposed, chỉ Manager và
  Administrator được ghi Disposed lên SDP).

## 34. Tồn kho: mới / thu hồi / chờ thanh lý (25/11/2026)

- Yêu cầu: trang quản lý tồn kho trực quan; phân biệt hàng mới, hàng thu hồi, hàng chờ thanh lý; mã tài sản và serial
  bắt buộc; chọn nhanh / chọn nhiều để chuyển chờ thanh lý và loại khỏi quản lý tài sản.
- Quyết định (chủ sản phẩm): trạng thái theo **state SDP** (In Store, state "Chờ thanh lý" cấu hình được); "loại bỏ" =
  đổi state sang **Disposed** (không xoá asset); chỉ **Manager / Administrator** được ghi Disposed lên SDP
  (`lifecycle.stock.dispose`); Manager / Supervisor chuyển chờ thanh lý, trả về kho, đánh dấu thu hồi
  (`lifecycle.stock.manage`).
- SDP chỉ lưu người dùng hiện tại, nên "thu hồi" được ghi trong infra-ops (`lifecycle_asset_return`): đồng bộ so với lần
  trước (từng gán → nay In Store), hoặc đánh dấu tay; xoá khi tài sản được gán lại hoặc đã thanh lý.
- Đổi state chạy trong worker (Job `lifecycle.asset_state` / `lifecycle.asset_dispose`, đọc trước khi ghi, chỉ đổi state –
  không đụng người dùng), bằng API key cá nhân của người yêu cầu (§33); thanh lý chỉ nhận tài sản đang Chờ thanh lý.

## 35. Gộp "Kho & cấp phát" và "Tồn kho" thành "Kho thiết bị" (25/11/2026)

- Vấn đề (critique): hai trang cùng đọc tồn kho In Store, hai cách đếm, hai danh sách tài sản; người dùng phải đoán
  trang nào để chuẩn bị máy cho nhân viên mới và trang nào để thanh lý.
- Quyết định (chủ sản phẩm): một mục menu **Kho thiết bị** (`/lifecycle/stock`) với ô tổng theo loại và hai tab
  *Nhân viên mới* / *Tài sản trong kho*; `/lifecycle/inventory` chuyển hướng sang tab *Nhân viên mới*. Không đổi API.
- Cấp phát gợi ý **hàng thu hồi trước hàng mới** (`allocation.returned_first`, có unit test) để dùng lại thiết bị cũ
  trước khi khui hàng mới.
- Sửa kèm: nhóm nhân viên theo ngày bắt đầu (quá hạn nổi lên đầu), chip "Lấy từ kho" dẫn thẳng tới tài sản, tiến độ Job
  đổi state hiện ngay trên dòng tài sản, xác nhận trước khi chuyển Chờ thanh lý, danh sách dạng thẻ trên điện thoại.

## 36. Kho thiết bị: chuẩn hoá tên trạng thái (25/11/2026)

- Vấn đề (critique 26/40): "Còn trống / Đang giữ / Cần mua" khó hiểu – trộn trạng thái SDP, nguồn và phân bổ; "Đang giữ"
  gồm cả gợi ý chưa khoá; "Cần mua 0 … không cần" trong khi nhân viên chưa có band không được tính.
- Quyết định (chủ sản phẩm): ô theo loại dùng 3 nhãn **Sẵn sàng cấp / Đã phân bổ / Thiếu** kèm "N trong kho"
  (Trong kho = Sẵn sàng cấp + Đã phân bổ, đúng tuyệt đối: chỉ đếm tài sản còn trong kho); Đã phân bổ tách
  **Đã chọn cho X** (trên Job nháp) và **Dự kiến cho X** (gợi ý). "Thiếu" chỉ dùng cho số lượng; thiếu dữ liệu là
  "Chưa có …". Bộ lọc tách hai nhóm: Phân bổ (cộng lại bằng Tất cả) và Nguồn (Mới / Thu hồi). "Trả về kho" → "Bỏ chờ
  thanh lý". Trang ghi rõ số nhân viên chưa có band (chưa tính vào Thiếu). Link cũ `status=returned|missing` vẫn chạy.

## 37. SDP là nguồn chính của đối soát nhân sự (26/11/2026)

- Yêu cầu (chủ sản phẩm): thông tin chính lấy từ SDP (chuẩn xác, đầy đủ); BioStar chỉ bổ sung và đối soát.
- Quyết định: danh sách nhân viên = user SDP ∪ request RTR (bỏ user nghỉ việc trên BioStar như trước); họ tên, phòng
  ban theo thứ tự SDP → RTR → BioStar. User BioStar không khớp SDP/RTR thành ghi chú `biostar_unknown_employee`
  (Mã NV, tên, còn quyền ra vào hay không, nhóm, nguồn), hiện ở mục riêng "BioStar không có trên SDP", không thành
  dòng nhân viên. Khi không đọc được SDP thì không phán xét: user BioStar vẫn hiện như trước.
- Kèm theo: tra thêm user SDP theo Mã NV khi danh sách bỏ sót, phân trang SDP theo id (§ trước), nhóm BioStar loại trừ
  khỏi đối soát (vendor…).

## 38. Job thuyên chuyển / đổi cấp trên (26/11/2026)

- Yêu cầu: đổi cấp trên trực tiếp hoặc thuyên chuyển bộ phận thì IT gỡ user khỏi nhóm AD cũ và thêm vào nhóm mới
  (quyền thư mục share của phòng ban, nhóm email).
- Quyết định (chủ sản phẩm): Job thủ công `lifecycle.transfer` – kiểm tra request, xác định user SDP, *Gỡ khỏi nhóm
  cũ*, *Thêm vào nhóm mới* (manual, checklist + bằng chứng, hiện "Từ: phòng cũ (SDP) → Đến: phòng mới (RTR)"), đóng
  request SDP. Không tự động sửa AD/Exchange (tích hợp Microsoft vẫn hoãn). RTR "Thay đổi cấp trên trực tiếp" phân
  loại là Thuyên chuyển; Job nháp được tạo tự động như onboard/offboard.

## 39. Người dùng do Administrator quản lý; chọn nhóm BioStar loại trừ (26/11/2026)

- Yêu cầu: "Người dùng & quyền" chỉ gồm người Administrator thêm hoặc xác nhận, không phải mọi technician SDP;
  Administrator được xoá tài khoản; chọn nhóm BioStar loại trừ từ danh sách đọc từ BioStar 2.
- Quyết định: bỏ tự tạo tài khoản Operator khi đồng bộ (`auto_create_users` bỏ khỏi cấu hình) bằng
  nút **Tạo tài khoản** trên từng technician (`POST /api/workload/technicians/{id}/account`, audit). Xoá tài khoản:
  `DELETE /api/core/users/{id}` (quyền `core.rbac.manage` – mặc định chỉ Administrator; không tự xoá mình; luôn còn ít
  nhất một admin; audit `rbac.user_deleted`; vai trò, phiên, API key cá nhân xoá theo; Job/biên bản/nhật ký giữ tên).
  Không tự động xoá tài khoản cũ – Administrator tự chọn.
- Nhóm loại trừ / nghỉ việc: `GET /api/lifecycle/biostar/user-groups` đọc nhóm người dùng trực tiếp từ mọi BioStar
  (chính + đọc thêm) kèm số user của lần đồng bộ gần nhất; hệ thống nào không đọc được thì dùng nhóm của lần đồng bộ.


## 40. Gộp nhóm loại trừ BioStar; báo cáo chấm công (26/11/2026)

- Yêu cầu: gộp *Nhóm nghỉ việc* và *Nhóm loại trừ khỏi đối soát* thành một mục; xuất báo cáo chấm công khi HR yêu cầu
  rà soát chấm công / Overtime (danh sách Mã NV + khung thời gian).
- Quyết định: chỉ còn `biostar_excluded_groups`. User trong nhóm được đọc nhưng coi như không còn quyền ra vào (ẩn,
  không báo “còn hoạt động” / “không có trên SDP”; vẫn hiện nếu còn request RTR, nhãn *Nhóm loại trừ*). Cấu hình cũ
  `biostar_retired_groups` được gộp tự động khi đọc.
- Chấm công: `POST /api/lifecycle/attendance/export` (quyền `lifecycle.attendance.export`: Manager, Supervisor,
  Operator; audit `lifecycle.attendance_exported`). Đọc trực tiếp mọi BioStar bằng credential Read: user khớp Mã NV
  theo 5 số cuối, `POST /api/events/search` (BETWEEN theo giờ Việt Nam, IN user), chỉ tính quẹt thành công (mã sự
  kiện 4096–4351, 4864–5119). Giới hạn 500 Mã NV, 62 ngày mỗi lần. Giờ vào/ra = lần đầu/cuối trong ngày; ca qua đêm
  chưa gộp (chờ quy tắc ca từ HR). Chạy trong request vì là thao tác đọc theo yêu cầu, không ghi gì.

## 41. Rà soát nhân sự nghỉ việc hằng tháng gửi HR (ISO 27001) (26/11/2026)

- Yêu cầu: thống kê nhân sự nghỉ việc trong tháng và soạn email gửi HR rà soát theo quy trình ISO 27001 định kỳ.
- Quyết định: trang *Rà soát nghỉ việc (ISO)* trong module Vòng đời nhân sự (quyền `lifecycle.offboard_review.export`:
  Manager, Supervisor). Danh sách = request RTR `offboard` có ngày hiệu lực trong tháng; mỗi người kèm Job offboard mới
  nhất, số tài sản đang dùng và trạng thái BioStar của lần đối soát gần nhất; kết luận *Đã thu hồi đủ* khi Job hoàn
  tất, 0 tài sản và BioStar không còn hoạt động (Annex A 5.18 / 6.5).
- `GET /api/lifecycle/offboard-review?month=yyyy-MM` (mặc định tháng trước) và `/export?format=eml|xlsx`: `.eml` nháp
  (`X-Unsent`) tới `hr_review_to` / `hr_review_cc`, nội dung đề nghị HR xác nhận danh sách đầy đủ, đúng, kèm Excel có
  cột *HR xác nhận* / *Ghi chú HR*. Mỗi lần xuất ghi audit `lifecycle.offboard_review_exported` (target = tháng).
- Nhắc định kỳ: nguồn “Việc tiếp theo” `lifecycle.offboard_review` hiện mục cho tháng trước đến khi có người tải email
  nháp của tháng đó. App không tự gửi email (chưa có SMTP; tích hợp Exchange vẫn hoãn).

## 42. Critique module Vòng đời nhân sự – sửa 5 vấn đề (26/11/2026)

- Critique (26/40): menu theo nguồn dữ liệu, nút chính trang Job ngược quy trình từng bước, Rà soát ISO cho gửi
  danh sách chưa xong, lỗi kỹ thuật thô, bảng trên điện thoại giấu cột quyết định.
- Quyết định (chủ sản phẩm: sửa cả 5, khoá BioStar đầu tiên):
  - `NavItem.group` (core) – sub-nav có tiêu đề nhóm: Việc cần làm / Hồ sơ & báo cáo / Dữ liệu nguồn / Quy trình &
    cấu hình; module mở vào *Job onboard / offboard*. Nút lọc trạng thái có 0 Job bị ẩn.
  - Trang Job: một nút chính (*Nhận Job* khi chưa có người phụ trách – `POST /api/lifecycle/jobs/{id}/claim`, quyền
    execute, cùng đường đổi Technician trên SDP như chuyển Job; sau đó *Làm từng bước*); Lưu đồ, Xem trước, Lên lịch,
    *Bắt đầu ngay…* (hộp xác nhận) vào menu *Thêm*. Điện thoại: bước hiện tại → danh sách bước → nhật ký.
  - Offboard: bước *Vô hiệu hoá / xoá user BioStar* chạy ngay sau kiểm tra request, trước thu hồi tài sản. Job đã
    tạo giữ thứ tự cũ.
  - Rà soát ISO: cảnh báo khi còn ca chưa xong / chưa có người nhận; email là nút chính chỉ khi sẵn sàng; chip
    trạng thái; liên kết Mở/Tạo Job offboard; trạng thái SDP tiếng Việt (cả trong Excel/email).
  - Lỗi: Đồng bộ hiện một dòng mỗi nguồn lỗi (chi tiết khi mở), gợi ý worker chỉ cho admin; Request RTR hiện lý do lỗi
    đầu tiên ngay trên dòng.
  - `DataTable.card` (core): dưới 640px mỗi dòng là một thẻ (Đối soát, Job).

## 43. Hàng đợi request RTR của team (26/11/2026)

- Yêu cầu: chia request RTR công bằng cho 3 Technician; ai nghỉ thì Supervisor/Manager điều phối.
- Quyết định (chủ sản phẩm): **không tự chia**. Widget *Hàng đợi request RTR của team* trên trang Tổng quan
  (`lifecycle_team_queue`, quyền `lifecycle.job.execute`): *Chờ nhận* (Job onboard/offboard/thuyên chuyển chưa có
  người phụ trách; offboard quá hạn xếp đầu, nhãn *Trễ N ngày*) với nút **Nhận**, và *Đang xử lý* theo từng người (ít
  việc trước) kèm bước hiện tại. Nhận = `POST /api/lifecycle/jobs/{id}/claim`: khoá dòng Job, từ chối khi đã có người
  phụ trách hoặc đang có lệnh giao chưa xong (`job_being_assigned`), rồi ghi Technician lên SDP bằng khoá API của người
  nhận (job `lifecycle.assign`, như *Chuyển Job*). Job đã nhận hiện ở *Việc của tôi*. Điều phối khi có người nghỉ:
  *Chuyển Job* (quyền `lifecycle.job.assign`).

## 44. Báo cáo chấm công: nhập file / dán bảng từ email (26/11/2026)

- Yêu cầu: nhập file Excel hoặc dán bảng dữ liệu trong email, nhận diện hàng loạt rồi chạy báo cáo.
- Quyết định: `POST /api/lifecycle/attendance/parse` (multipart `file` .xlsx/.xlsm/.csv/.txt ≤ 5 MB, hoặc `text`; không
  lưu gì) → `{items: [{employee_id, name}], total, skipped, column}`. Bộ nhận diện thuần (`attendance_input.py`): tìm dòng
  tiêu đề trong 10 dòng đầu (Mã NV, MSNV, Mã (số) nhân viên, Employee ID…) và cột họ tên; không có tiêu đề thì lấy mọi ô
  4–8 chữ số (STT, ngày, số điện thoại không bị nhầm); mã số ngắn hơn 6 chữ số được bù 0 đầu; đọc mọi sheet. File `.xls`
  cũ: báo lưu lại dạng .xlsx. Xuất báo cáo dùng cùng bộ nhận diện cho nội dung ô nhập. Giao diện: dán bảng (có tab /
  chữ) được gửi nhận diện ngay, ô chỉ còn danh sách mã, kèm bản xem trước Mã NV · họ tên.

## 45. Infra Handbook (26/11/2026)

- Yêu cầu: sổ tay quy định và hướng dẫn cho IT Support, dạng lưu đồ rẽ nhánh mindmap, mỗi bước có mô tả/ghi chú,
  để Manager tự xây dựng. Tên hiển thị *Infra Handbook* (rail: *Handbook*).
- Quyết định (chủ sản phẩm): chỉ sơ đồ mindmap (không có chế độ đi từng bước); ghi chú = văn bản + liên kết + ảnh;
  Manager xuất bản, có phiên bản; cấu trúc cây + nhánh nhảy tới bước có sẵn.
- Module mới `handbook` (nhánh Alembic riêng): `handbook_guide` (bản nháp JSONB), `handbook_guide_version` (bản xuất
  bản bất biến), `handbook_image` (ảnh trong core storage, PNG/JPEG kiểm tra magic bytes). Quyền: `handbook.guides.view`
  (mọi vai trò), `.edit` (Manager, Supervisor), `.publish` (Manager: xuất bản, xoá). Lưu nháp có kiểm tra xung đột
  (`stale_draft`); xuất bản từ chối khi có bước không nối với gốc. Ghi chú là markdown nhẹ, hiển thị bằng React (không
  HTML thô; liên kết chỉ http(s), mailto, đường dẫn trong app; ảnh chỉ từ kho Handbook hoặc https).
- Sơ đồ: bố cục trái → phải, mỗi bước vẽ một lần dưới nhánh tới nó sớm nhất (BFS), nhánh khác là ô “Đi tới …”.

## 46. Đổi tên thành Infra Playbook; hướng nâng cấp kiểm tra yêu cầu theo policy (26/11/2026)

- Tên hiển thị *Infra Handbook* → **Infra Playbook** (rail: *Playbook*): hợp cả hướng dẫn dạng sơ đồ lẫn hướng nâng
  cấp sau. Mã nội bộ giữ nguyên (`handbook`: module, quyền `handbook.guides.*`, bảng, URL `/handbook`) để không phải
  đổi dữ liệu và phân quyền đã cấp.
- Hướng nâng cấp (chưa làm): thêm *bước kiểm tra* (điều kiện không cần code trên dữ liệu do module khai báo: band, tài
  sản đang dùng theo loại, tiêu chuẩn cấp phát, đề xuất mua đang mở…) và *bước kết luận* (Tiêu chuẩn / Adhoc /
  Exception → cấp duyệt, luồng xử lý). Giai đoạn 1: chạy thử theo Mã NV kèm vết từng điều kiện; 2: gắn với nhóm
  request SDP, tự kiểm tra khi đồng bộ; 3: kết luận mở đúng luồng (đề xuất mua, Job, sổ ngoại lệ). Chỉ đọc dữ liệu,
  không tự từ chối, thiếu dữ liệu thì báo “Chưa đủ dữ liệu”.

## 47. Mã nội bộ handbook → playbook (26/11/2026)

- Chuẩn hoá theo tên hiển thị: module `playbook`, quyền `playbook.guides.*`, bảng `playbook_*`, API `/api/playbook`,
  trang `/playbook` (đường dẫn `/handbook…` cũ tự chuyển hướng). Migration `0002_playbook` đổi tên bảng/khoá/chỉ mục,
  sửa link ảnh trong sơ đồ đã lưu và chuyển quyền đã cấp cho vai trò – không mất dữ liệu. `INFRAOPS_ENABLED_MODULES` cũ
  có `handbook` vẫn hiểu là `playbook`. Nhật ký cũ giữ tên hành động `handbook.*`.

## 48. Tái thiết kế xoay quanh Playbook (26/11/2026)

- Yêu cầu: giao diện tối giản, mọi thứ xoay quanh Playbook; chỉ Administrator / Manager / Supervisor được thiết kế
  (thêm, sửa, thay thế, xoá) Playbook. Chủ sản phẩm chọn: Playbook là cửa vào duy nhất; trắng sáng, một màu nhấn; làm
  một lượt; các việc dở (sửa critique trang Vòng đời, Playbook giai đoạn 1) gộp vào thiết kế mới.
- Quyết định:
  - Trang chính `/` = module có `home` (Playbook): “Bạn cần xử lý việc gì?”, tìm tình huống, danh sách theo nhóm, “Đang
    chờ bạn” và hàng đợi RTR của team. Tổng quan số liệu cũ ở `/overview`. Thanh trái: Playbook · Việc của tôi ·
    Công cụ (`/tools`, mọi trang module gom theo module) · Hệ thống.
  - Bước Playbook có loại: *hướng dẫn*, *kiểm tra* (điều kiện: dữ liệu hoặc giá trị, so sánh ≥ > ≤ < bằng khác; nhánh 1
    Đúng, nhánh 2 Sai), *kết luận* (Tiêu chuẩn / Adhoc / Exception + người duyệt); mỗi bước mở tối đa 6 *công cụ* (khoá
    = đường dẫn trang). Dữ liệu cho bước kiểm tra do module khai báo (`ModuleManifest.facts`): Vòng đời nhân sự cung
    cấp band, phòng ban, số tài sản đang dùng theo loại, số lượng theo tiêu chuẩn band – đọc từ lần đối soát gần nhất.
  - `POST /api/playbook/guides/{id}/run`: đi theo sơ đồ cho một Mã NV, kiểm tra tự quyết kèm giá trị và nguồn; dừng ở
    bước cần người chọn hoặc thiếu dữ liệu (“Chưa đủ dữ liệu”, không đoán). Chỉ đọc.
  - Quyền `playbook.guides.publish` (xuất bản, xoá) thêm Supervisor (migration `0003_playbook` cho bản đã cài).
  - Sửa lỗi khởi động sau khi đổi tên quyền: migration `0002_playbook` đổi cả `core_permission`; đồng bộ quyền lúc khởi
    động bỏ qua quyền đã được cấp.
  - Màu: nền trắng, đường kẻ mảnh, bóng gần như không có; cobalt là màu nhấn duy nhất.

## 49. Mẫu Playbook “Onboard nhân viên mới” (26/11/2026)

- Yêu cầu: thiết kế đủ luồng Onboard từ tiếp nhận request RTR trên SDP, đối soát, tạo tài khoản AD, mailbox và mapping,
  license M365, Office Tools theo chuẩn, đến in biên bản bàn giao.
- Quyết định:
  - Playbook có *mẫu dựng sẵn* (`modules/playbook/templates.py`, `GET /api/playbook/templates`); “Tạo hướng dẫn” →
    “Bắt đầu từ” tạo bản nháp từ mẫu, sau đó sửa như mọi bản nháp. Mẫu không tự xuất bản.
  - Luồng: tiếp nhận RTR → đủ thông tin? (thiếu → HR bổ sung, quay lại) → đối soát → *kiểm tra* đã có laptop (tái tuyển /
    trùng Mã NV → exception) → tài khoản AD → mailbox → *kiểm tra* band ≥ B5 (gói đầy đủ / chọn theo vị trí) → Office
    Tools → *kiểm tra* laptop đủ tiêu chuẩn band (kho / đề xuất mua) → BioStar → biên bản → bàn giao → đóng request.
  - AD / Exchange / M365 vẫn là hướng dẫn thủ công (tích hợp Microsoft tạm hoãn). Quy ước đặt tên, OU, gói license,
    danh mục phần mềm và ngưỡng band là ví dụ đánh dấu “Điều chỉnh theo quy định công ty” – Manager sửa trước khi xuất bản.

## 50. Menu Báo cáo, Kiểm kê tài sản IT cuối năm, Org Serial Number (26/11/2026)

- **Menu.** Thanh trái có mục **Báo cáo** (Thống kê; Báo cáo rà soát). Công cụ gom theo việc, không theo module. Lõi
  định nghĩa tiêu đề nhóm (`NAV_*`) và thứ tự; module chỉ gán `NavItem.group`.
- **Kiểm kê tài sản IT** (`/lifecycle/stocktake`, trong Báo cáo rà soát) – đối chiếu cuối năm với Hành chánh và Kế toán:
  - *Mở kỳ* (Supervisor/Manager): chốt sổ = tài sản IT của lần đồng bộ SDP gần nhất (trừ trạng thái đã thanh lý).
  - *Kiểm thực tế* (Operator trở lên): quét/gõ serial, asset tag hoặc Mã TSCĐ, hoặc bấm “Có” trong danh sách; ghi
    tình trạng và nơi thấy. Máy không có trên SDP → *Thêm tài sản ngoài sổ*.
  - *Kết thúc kiểm*: máy chưa thấy thành “Không tìm thấy” (vẫn sửa được). Chênh lệch = không tìm thấy, ngoài sổ, hoặc
    có nhưng hỏng. *Đóng kỳ* chỉ khi mọi chênh lệch có hướng xử lý (cập nhật SDP, ghi tăng, sửa, đề nghị thanh lý,
    tiếp tục tìm – bắt buộc ghi chú, không cần xử lý). Mọi thay đổi có audit.
  - *Xuất Excel*: Tổng hợp · Sổ SDP (HC/KT tự đối chiếu với sổ của mình) · Chênh lệch · Ngoài sổ SDP.
  - Mã TSCĐ lấy từ trường tuỳ chỉnh SDP chọn ở Cấu hình module (`asset_fa_code_field`, vd. `udf_char1`).
  - Chưa làm (phase sau): biên bản kiểm kê DOCX/PDF có chữ ký IT – Hành chánh – Kế toán (DocumentKind).
- **Org Serial Number.** Serial trong app là trường *Org Serial Number* của SDP cho mọi loại tài sản (tài sản cũ chưa có
  thì dùng Serial Number / service tag). Nhận hàng tìm theo Org Serial Number rồi Serial Number, và ghi cả hai khi tạo.
  Giả định tên trường API là `org_serial_number` – cần xác nhận trên SDP thật.

## 51. Kiểm kê: chia việc theo khu (tầng) cho Helpdesk (26/11/2026)

- **Khu kiểm kê** (`lifecycle_stocktake_area`, dùng lại hằng năm): tên (thường là tầng) + phòng ban SDP + Mã NV gõ thêm.
  Một tài sản thuộc khu của người đang dùng: Mã NV gõ thêm được ưu tiên, rồi đến phòng ban. Tài sản không có người
  dùng → khu kho (“Kho IT”, chỉ một khu). Mỗi phòng ban / Mã NV / vai trò kho thuộc một khu. Trang Kiểm kê cảnh báo
  nhân viên đang giữ tài sản mà chưa thuộc khu nào (theo lần đồng bộ gần nhất).
- **Mở kỳ**: khu lúc đó được chốt thành *zone* của kỳ (`lifecycle_stocktake_zone`); tài sản mang Mã NV, phòng ban, khu.
  Administrator/Manager (quyền `lifecycle.stocktake.assign`) giao mỗi khu cho một Operator có quyền kiểm, chuyển tài
  sản sang khu khác khi cần.
- **Người kiểm** mở trang thấy *Khu của tôi*, tài sản gom theo nhân viên (đi từng bàn). Được kiểm cả tài sản khu khác.
- Excel thêm sheet *Theo khu* và cột Khu / Mã NV / Phòng ban.
- Phase sau: hàng chờ “Việc tiếp theo” cho người được giao khu; biên bản kiểm kê có chữ ký.

## 52. Kiểm kê: file thành phần / file tổng, biên bản IT – Kế toán, quyền giao khu (26/11/2026)

- **Giao khu** chỉ Administrator / Manager (`lifecycle.stocktake.assign`); Supervisor vẫn mở / kết thúc / đóng kỳ.
- **File thành phần / file tổng**: Helpdesk kiểm trên app; mỗi khu tải được file Excel riêng (`export?zone_id=`), nút
  *File tổng* gộp mọi khu (sheet Theo khu). Không cần gộp tay.
- **Biên bản kiểm kê** (`lifecycle.stocktake`, số KK-yyyyMM-####): lập từ kỳ đã đóng – số liệu tổng hợp, kết quả theo
  khu, chênh lệch và hướng xử lý; hai bên ký: IT và Kế toán (họ tên, chức danh nhập khi lập). Bản nháp cập nhật lại
  được; chốt → PDF in ký → tải bản đã ký lên. Mẫu mặc định `ITD-FRM-AST-003-stocktake.docx`
  (`scripts/build_stocktake_template.py`); Admin sửa trong Word và tải lên ở Mẫu biên bản.

## 53. Logo báo cáo; phụ lục tài sản trong biên bản kiểm kê (26/11/2026)

- **Hệ thống › Logo báo cáo** (`core.branding.manage`, mặc định chỉ Administrator): tải PNG/JPG ≤ 1 MB (kiểm magic bytes,
  Pillow đọc được, 16–4000 px), lưu qua `core.storage`, id file trong core settings `branding` (audit).
  - Excel: logo ở đầu sheet đầu của Báo cáo chấm công, Rà soát nghỉ việc (ISO), Kiểm kê (helper lõi `xlsx_logo`,
    dời dòng tiêu đề cố định và bộ lọc theo).
  - DOCX/PDF: lõi luôn có biến `{{ logo }}` (ảnh hoặc rỗng) cho mọi mẫu; mẫu biên bản kiểm kê có sẵn. Mẫu bàn giao /
    thu hồi (form công ty) thêm `{{ logo }}` trong Word nếu muốn.
  - Phụ thuộc mới: Pillow (openpyxl cần để chèn ảnh; dùng luôn để kiểm tra file ảnh).
- **Biên bản kiểm kê** thêm *Phụ lục: danh sách tài sản chi tiết* (trang riêng): khu, tài sản, loại, asset tag/serial,
  Mã TSCĐ, người dùng, kết quả, tình trạng. Khối chữ ký không bị tách trang.

## 54. Kiểm kê: chế độ “Đi kiểm” cho Helpdesk (26/11/2026)

Sau `/impeccable critique` (23/40: màn hình quản lý dùng chung cho cả người đi kiểm):
- Trang kỳ đang kiểm có hai chế độ: **Đi kiểm** (mặc định cho người được giao khu / Operator) và **Tổng hợp & xử lý**
  (Manager/Supervisor: chia khu, tiến độ, danh sách đầy đủ, xuất file, kết thúc / đóng kỳ, biên bản).
- Đi kiểm: một khu một lúc (nút chọn khu của tôi + “Khu khác…”), **thanh quét dính** dưới thanh trên cùng với kết quả
  ngay dưới (máy của người khác / khu khác được nói rõ; mã quét thiếu → gợi ý máy khớp thay vì “ngoài sổ”), danh sách
  **theo bàn** (người chưa xong lên trước), mỗi thiết bị “Loại · tem” với nút **Có** lớn, **Hỏng…** mở tình trạng + mô tả,
  **Có đủ N máy** cho cả bàn, hoàn tác ngay. Nơi thấy tự ghi là khu đang kiểm; máy ngoài sổ điền sẵn khu.
  Hết máy ở khu → “Tầng 5 xong”.
- **Việc tiếp theo**: người được giao khu thấy “Kiểm kê Tầng 5, Tầng 7 – còn N tài sản”.
- Tổng hợp & xử lý: đếm ở các tab theo khu / tìm kiếm đang lọc; **Kết thúc kiểm** hỏi xác nhận, nêu khu chưa xong; xoá dòng ngoài
  sổ / xoá khu bấm hai lần.
- **Phân quyền tối thiểu** (`lifecycle.stocktake.view_all`: Manager, Supervisor, Viewer): chế độ Tổng hợp & xử lý, file
  tổng, file khu bất kỳ, danh mục khu. Operator chỉ có Đi kiểm và **file Excel của khu mình được giao** (API kiểm
  `assignee_user_id`); không thấy tên người kiểm khu khác.

## 55. Phân quyền tối thiểu toàn app (26/11/2026)

Nguyên tắc (product owner): user quyền nào chỉ thấy nội dung và chức năng trong phạm vi cho phép; ẩn ở UI và chặn ở API.
- **Job**: `WorkflowDefinition.view_all_permission`; onboard/offboard/transfer dùng `lifecycle.job.view_all`
  (Manager, Supervisor, Viewer). Không có quyền này: chỉ thấy / mở Job của mình và Job chưa ai nhận (danh sách, số đếm,
  chi tiết). Widget tổng Job chỉ cho người có quyền đó.
- Job **chuyển người phụ trách** chỉ hiện với `lifecycle.job.assign`; Job **đổi trạng thái / thanh lý tồn kho** chỉ với
  `lifecycle.stock.manage` / `lifecycle.stock.dispose`. Lưu đồ quy trình chỉ liệt kê quy trình mình chạy được; lịch sử
  checklist chỉ cho `core.workflow.checklist.manage`.
- **Kết nối**: người chỉ xem không nhận tài khoản dịch vụ, 4 ký tự cuối của secret hay credential Write; không kiểm
  tra được credential Write. Widget trạng thái kết nối / secret sắp hết hạn chỉ cho `core.connections.manage`.
- UI: nút “Thử lại” chuyển Job, nhãn “Xem Job của mọi người”, liên kết PO tổng, gợi ý cấu hình kết nối, mô tả trang
  Đề xuất mua, bảng “Theo Operator”, chọn phiên bản Playbook cũ – chỉ hiện với đúng quyền.

## 56. Không lập trùng đề xuất mua cho người mới (26/11/2026)

- Trước: trang Kho và Job wizard chỉ đọc đề xuất **của chính Operator** (phạm vi dòng), nên Operator B không biết A đã
  đề xuất cùng thiết bị cho cùng request → lập trùng.
- `GET /api/workload/purchases/onboard-proposed` (`workload.tickets.view`): mọi đề xuất onboard chưa bị từ chối, chỉ
  gồm (request, thiết bị, trạng thái) – không giá, không người lập, không lý do. Trang Kho và Job wizard dùng endpoint
  này để hiện “Đã đề xuất”.
- API chặn tạo trùng: đề xuất onboard cùng request + cùng thiết bị (không phân biệt hoa thường) khi bản cũ chưa bị từ
  chối → 409 `purchase_duplicate`, báo người lập bản cũ. Bị từ chối thì lập lại được.

## 57. Logo trên thanh điều hướng, màu chủ đạo theo logo, Playbook chưa bật (27/11/2026)

- Góc trái trên cùng hiện logo đã tải ở Hệ thống › Logo báo cáo (chưa có thì giữ biểu tượng app); đổi logo là đổi ngay.
- Màu `primary` lấy theo xanh logo công ty: `#074B9B` (nền sáng, 8,4:1 với chữ trắng), `#79AEF0` (nền tối).
- Lỗi 404 ở trang đầu Playbook: máy chủ chạy với `INFRAOPS_ENABLED_MODULES` thiếu `playbook` (hướng dẫn cài Ubuntu và
  Helm values cũ ghi `lifecycle,workload`). Đã sửa hai chỗ đó; trang đầu báo rõ “module Playbook chưa bật” (Administrator
  thấy cách sửa) thay vì lỗi 404 chung.

## 58. Mẫu Playbook: Offboard, Cấp phát bổ sung, Thu hồi thiết bị (27/11/2026)

- Thư viện Playbook › Tạo Playbook › “Bắt đầu từ” có thêm 3 mẫu (cùng cách viết với mẫu Onboard: bước theo quy định
  công ty ghi “Điều chỉnh”, AD / Exchange / M365 là hướng dẫn làm tay):
  - **Offboard nhân viên nghỉ việc**: đối soát → khoá BioStar → AD, mailbox, license → kiểm tra laptop đang giữ →
    thu hồi, về kho, biên bản thu hồi → đóng request → rà soát ISO cuối tháng.
  - **Cấp phát bổ sung thiết bị**: loại thiết bị → so số màn hình đang dùng với tiêu chuẩn band → vượt thì Function
    Head duyệt → kho hoặc đề xuất mua → gán SDP → biên bản bàn giao.
  - **Thu hồi thiết bị**: lý do (nghỉ việc chuyển sang Job offboard) → sao lưu dữ liệu / kiểm tra dư tiêu chuẩn → nhận
    lại, tình trạng Tốt / Hỏng / Thiếu phụ kiện → kho → biên bản thu hồi.
- Trình soạn Playbook: cảnh báo “bước không nối với sơ đồ” ghi tên bước và có nút xoá các bước đó.

## 59. Soạn Playbook: xoá bước giữa giữ các bước sau, kéo thả trên sơ đồ (27/11/2026)

- **Xoá và nối thẳng**: xoá một bước có đúng một bước tiếp theo – mọi nhánh trỏ tới nó chuyển sang bước tiếp theo
  (giữ nhãn nhánh), các bước phía sau giữ nguyên. Vẫn có “Xoá cả nhánh”. Bước rẽ nhiều nhánh không nối thẳng được
  (không biết bước trước nên đi nhánh nào) – hộp thoại hướng dẫn đổi “Tới bước” trước.
- **Kéo thả**: kéo một bước thả lên bước khác → bước đó cùng các bước phía sau chuyển sang nối sau bước được thả lên
  (bỏ nhánh từ bước cha đang vẽ; các nhánh “Đi tới” khác giữ nguyên). Từ chối: bước gốc, thả vào chính các bước phía
  sau nó, bước kết luận, bước kiểm tra đã đủ Đúng/Sai. Bàn phím: dùng “Tới bước” trong khung bên phải.
- “Chạy với Mã NV” chỉ đọc dữ liệu đã đồng bộ (đối soát gần nhất, request RTR) để quyết định bước kiểm tra – không ghi
  vào SDP / BioStar / AD, không tạo Job (dry run).
- Mẫu **Onboard** gọn lại (23 → 19 bước) theo quy tắc công ty: mỗi lần onboard – kể cả người từng làm – là **Mã NV
  mới, tài khoản mới**, không dùng lại tài khoản / mailbox / thiết bị cũ. Bỏ nhánh kiểm tra tái tuyển / trùng Mã NV và
  bước kiểm tra laptop đã đủ (Mã NV mới chưa có thiết bị): đối soát → tài khoản AD → … → lấy thiết bị trong kho.
  Playbook đã tạo từ mẫu cũ không đổi – sửa tay hoặc tạo lại từ mẫu.

## 60. Ma trận cấp phát thiết bị theo chức danh và cấu hình tham chiếu (27/11/2026)

- HR không cung cấp band – IT căn cứ **chức danh** trong request RTR. Cấu hình module › **Ma trận cấp phát thiết bị**
  thay danh sách dòng: hàng = cấp bậc, cột = thiết bị (loại tài sản SDP, model chứa, tên bảng giá, ghi chú chính sách),
  ô = tích cấp + số lượng + cấu hình tham chiếu (PC / Laptop).
- Mỗi nhân viên mới vào **một** hàng (`AllocationMatrix.level_for`):
  1. Hàng IT chọn tay trên trang Kho thiết bị (lưu ở `band_override` – tên hàng ≤ 32 ký tự).
  2. Từ khoá chức danh khớp (nguyên từ, bỏ dấu, không phân biệt hoa thường); khớp nhiều hàng thì từ khoá dài hơn thắng
     (“Senior Director” hơn “Director”), hàng giới hạn phòng ban thắng hàng chung. Band (nếu HR có ghi) khớp như từ khoá.
  3. Hàng chỉ có phòng ban (vd. Nhân viên kỹ thuật IT / DTI / DATA).
  4. Hàng mặc định (không từ khoá, band, phòng ban) – mọi chức danh còn lại; không có hàng mặc định thì nhân viên
     “Chưa xác định cấp bậc” cho tới khi IT chọn.
- Lưu ma trận → `allocation_standard` suy ra (mỗi ô tích một dòng, gắn `level`); Kho thiết bị, đề xuất mua và fact
  Playbook `standard_quantity` dùng hàng theo chức danh. Trang Kho ghi “Cấp bậc X (chức danh có “Manager”)”, bút chì để
  chọn tay. Fact mới: `lifecycle.job_title`, `lifecycle.level`. Chưa lưu ma trận: dựng từ danh sách band cũ.
- “Nạp ma trận mẫu”: 5 hàng theo file Ma trận cấp phát Office Tools V2 – Intern / Vendor, Nhân viên (mặc định), Nhân viên
  kỹ thuật (IT / DTI / DATA), Quản lý (Manager, Director, Trưởng phòng…), Lãnh đạo cấp cao (Senior Director, C-level,
  Giám đốc điều hành…) × 8 thiết bị. Từ khoá là ví dụ – sửa theo chức danh HR ghi.
- **Cấu hình thiết bị tham chiếu**: PC / Laptop Standard / Performance (CPU tối thiểu, RAM, ổ cứng, mục đích, tên bảng
  giá – ưu tiên khi đề xuất mua). Đổi tên thì ma trận đổi theo; cấu hình đang dùng không xoá được.
- Mẫu Playbook: Onboard bỏ bước kiểm tra “Band từ B5” (luôn thiếu dữ liệu khi HR không ghi band) – thay bằng bước chọn
  license theo cấp bậc; các mẫu khác ghi “tiêu chuẩn cấp phát” thay cho “tiêu chuẩn band”. Bảng “Loại cấp phát” trong
  file (Onboarding / Adhoc / Utilization / Exception) chưa đưa vào app.
- **Chỉ máy cũ** (ô ma trận, cột có cấu hình PC / Laptop): dòng đó chỉ lấy máy **thu hồi** còn trong kho; không có thì
  “Chờ máy cũ” – không tính vào số Thiếu, không đề xuất mua (dòng mang hậu tố “(máy cũ)”). Trang Kho: nhãn “Chờ máy cũ
  N”, thẻ thiết bị ghi số người chờ; Job wizard nhắc “Thêm từ kho” khi có máy thu hồi. Mẫu ma trận: Nhân viên kỹ thuật
  được Laptop chỉ máy cũ.

## 61. Trạng thái tài sản SDP ↔ app (27/11/2026)

| SDP | Vai trò trong app (Cấu hình module) | Ảnh hưởng |
|---|---|---|
| In Use | đang sử dụng | đếm tài sản đang dùng; Job onboard gán |
| In Store | trong kho | Kho thiết bị, gợi ý cấp, máy cũ; Job offboard trả về |
| Inventory | mới nhập – chưa kiểm (mới) | hiện ở Kho (“Mới nhập – chưa kiểm”), **không gợi ý cấp**; “Đã kiểm – nhập kho” → In Store |
| In Repair | đang sửa / bảo hành (mới) | hiện ở Kho (“Đang sửa”), không gợi ý cấp; “Gửi sửa” từ hàng trong kho, “Sửa xong – về kho”; đang gán người thì đối soát không báo lệch |
| To Be Returned | chờ trả lại (mới) | đang gán người thì đối soát không báo lệch |
| Expired | chờ thanh lý (mặc định mới; giá trị cũ “Chờ thanh lý” – không có trên SDP – tự đổi thành Expired) | tab Chờ thanh lý; chỉ thanh lý từ trạng thái này |
| Disposed | đã thanh lý | rời kho, ra khỏi sổ kiểm kê |

Kho thiết bị chỉ liệt kê tài sản chưa gán người. Mọi trạng thái trừ Disposed vẫn nằm trong sổ kiểm kê.

## 62. Playbook và Lưu đồ quy trình: một nguồn cho mỗi việc (27/11/2026)

- **Vai trò:** Playbook = nơi người làm đọc để biết làm gì (gồm việc tay: AD, mailbox, license, xin duyệt). Lưu đồ quy
  trình = cấu hình các Job app chạy và checklist (ISO).
- **Giai đoạn 1:** Lưu đồ quy trình chỉ hiện với quyền sửa checklist (`core.workflow.checklist.manage`, mặc định
  Manager / Administrator); Operator xem checklist ngay trong Job và hướng dẫn trong Playbook.
- **Giai đoạn 2:** loại bước Playbook **“Bước của Job”** (`kind: job`, `{workflow, step}`): người đọc thấy tên bước, mô tả
  và checklist **hiện hành** đọc trực tiếp từ quy trình (không chép), kèm link “Mở Job”. Xuất bản từ chối bước Job không
  còn tồn tại (`unknown_job_step`). Mẫu Onboard (BioStar, biên bản, đóng request) và Offboard (BioStar, thu hồi, về kho,
  biên bản, đóng request) dùng bước Job; ghi chú chỉ giữ điều Job không nói.
- **Giai đoạn 3:** mỗi bước trong trang Job có link “Hướng dẫn trong Playbook” → `/playbook/for-step?workflow&step` mở
  Playbook đã xuất bản tại đúng bước (`GET /api/playbook/step-guide`); chưa có thì báo “Chưa có Playbook hướng dẫn”.
- Mẫu Playbook **Thay thế thiết bị (Green Policy)**: loại thiết bị → PC / Laptop: đánh giá Green Policy (sửa / nâng cấp
  trước, thay là lựa chọn cuối) → Function Head tự đề xuất thì đi tiếp, người khác đề xuất thì cần Function Head duyệt;
  thiết bị khác: IT kiểm tra, có ảnh / ghi tình trạng trên request là hợp lệ → ưu tiên máy thu hồi, kho không có thì đề
  xuất mua → đổi máy, chuyển dữ liệu, biên bản → thiết bị cũ về kho / sửa / chờ thanh lý → đóng request.

## 63. Rà soát nghỉ việc (ISO 27001): gọn cho HR, email không vỡ (27/11/2026)

- Trang, file Excel và email chỉ còn thông tin HR cần để đối chiếu với hệ thống nhân sự: **Mã NV, Họ tên, Phòng ban,
  Ngày nghỉ việc, Request ITSM** (đổi từ “Request RTR”), **Trạng thái xử lý** (“Đã thu hồi” / “Đang xử lý (còn N tài sản,
  thẻ / vân tay ra vào còn hiệu lực)”) và **Ngày IT hoàn tất** (ngày Job offboard hoàn tất – bằng chứng thu hồi kịp thời).
  Excel thêm “HR xác nhận (Đúng / Sai)” và “Ghi chú HR”. Chi tiết kỹ thuật (Job, tài sản, BioStar) chỉ còn ở trang của IT,
  dưới trạng thái, kèm liên kết mở / tạo Job.
- Email nháp viết lại ngắn: mục đích, tình trạng một câu, 2 điểm cần xác nhận, cách phản hồi, bảng. Mã hoá base64 + CRLF
  (trước đây quoted-printable dòng dài làm Outlook vỡ dấu, lộ “=C3”, “<td …”).
- **Rẽ nhánh theo dữ liệu** (`kind: switch`, `switch: {fact, param}`): app đọc một dữ liệu (vd. Cấp bậc theo ma trận cấp
  phát) và đi vào nhánh có **tên trùng giá trị** (không phân biệt hoa thường) – không giới hạn 2 nhánh; nhánh “Khác” nhận
  mọi giá trị còn lại; thiếu dữ liệu → “Chưa đủ dữ liệu”, không có nhánh khớp → `no_branch`. Xuất bản từ chối nhánh chưa
  đặt tên (`unnamed_switch_branch`). Bước hướng dẫn (người chọn) vẫn rẽ được tới 20 nhánh; bước Kiểm tra giữ Đúng / Sai.

## 64. Request đã đóng trên SDP tiếng Việt (27/11/2026)

- SDP hiển thị trạng thái theo ngôn ngữ giao diện (“Đã đóng”, “Đã xử lý”); danh sách “Trạng thái được coi là đã đóng” cũ chỉ
  có tên tiếng Anh nên app coi các request đó vẫn mở. Mặc định mới thêm Đã đóng / Đã xử lý / Đã huỷ / Đã hủy; cấu hình
  còn đúng mặc định cũ được nâng cấp tự động; so khớp không phân biệt hoa thường và dấu (`LifecycleSettings.is_closed`).
- Sau mỗi lần đồng bộ, **Job nháp** (chưa bắt đầu, chưa ghi gì) của request đã đóng **tự huỷ** kèm lý do
  (“Request #… đã đóng trên SDP”), có nhật ký kiểm tra, mở lại được nếu request mở lại. Job đã bắt đầu không bị đụng tới –
  bước kiểm tra request dừng như trước.
- Đồng bộ dữ liệu (`lifecycle.sync`) chạy **mỗi 4 giờ** thay vì 30 phút; migration `0008_lifecycle` chuyển máy đã cài
  đang ở 30 phút sang 4 giờ (chu kỳ đã chỉnh khác giữ nguyên). Cần sớm hơn thì bấm “Đồng bộ ngay”. Đồng bộ công việc
  (`workload.sync`, 10 phút) không đổi.

## 65. Hiệu năng và liên kết giữa các màn hình (27/11/2026)

- **Worker (mỗi 15 s):** chỉ khoá và chạy Job thật sự có việc. Job đang chờ người (bước thủ công, chờ xác nhận, chờ
  kiểm tra) được lọc bằng một truy vấn cột, không còn bị khoá/commit mỗi lượt. Sau khi khoá, Job đã bị huỷ hoặc mở lại
  về nháp trong lúc worker đang chạy sẽ **không** chạy tiếp bước nào (trước đây có thể chạy – lỗi có sẵn, đã sửa).
- **Danh sách Job gọn:** `GET /api/core/jobs?lean=1` bỏ dữ liệu nặng của bước (before_state, output, checklist, bằng chứng,
  lịch sử giao việc). Trang Job, Hàng việc của team, Việc của tôi và widget dùng bản gọn; trang chi tiết giữ bản đầy đủ.
- **Đi kiểm:** mỗi lần quét chỉ đọc 4 cột mã rồi nạp đúng tài sản trúng; khoá kỳ kiểm kê giữ nguyên để "Kết thúc kiểm" không
  ghi đè lần quét vừa ghi nhận. Ô tìm user SDP chờ 250 ms sau khi ngừng gõ mới tìm.
- **Index:** `core_job(external_ref)` (`0010_core`), `lifecycle_stocktake_item(zone_id)` (`0009_lifecycle`).
- **Liên kết (ẩn khi thiếu quyền):** Mã NV trên Job onboard/offboard/thuyên chuyển và trên biên bản → bảng nhân viên ở Đối soát;
  asset tag (bảng nhân viên, kiểm kê) → Kho; Mã NV dòng kiểm kê → bảng nhân viên; nguồn của đề xuất mua → ticket SDP.
- Chưa làm (đo trước): phân trang SQL cho Request/Đối soát, đếm đối soát lưu sẵn, cache PDF xem trước, xuất chấm công trong
  worker, đọc SDP song song, tách bundle theo route, Nhận hàng → lập biên bản bàn giao.

## 66. Trạng thái RTR tiếng Việt: bớt nhiễu (27/11/2026)

- **Luôn coi là đã đóng** (không phân biệt hoa thường, dấu, kiểu gõ Unicode): Closed, Resolved, Completed, Đã đóng, Đã xử lý,
  Đã xong, Hoàn tất, Đã hoàn tất, Hoàn thành, Đã hoàn thành – cộng thêm danh sách đã lưu ở Cấu hình. Công việc Infra Support
  (workload) nhận thêm Đã xong / Hoàn tất / Đã hoàn tất / Huỷ / Đã từ chối và so khớp không dấu.
- **Trạng thái đã huỷ** là danh sách riêng, sửa được ở Cấu hình (mặc định Cancelled, Rejected, Đã huỷ/hủy, Huỷ/Hủy, Từ chối,
  Đã từ chối). Request đã huỷ vẫn được liệt kê nhưng **không quyết định loại onboard/offboard** khi đối soát (một offboard bị huỷ
  không còn báo "đã nghỉ nhưng BioStar còn hoạt động"), không vào Rà soát nghỉ việc gửi HR; nhân viên chỉ có request đã huỷ hiện
  "RTR đã huỷ". Nếu đội IT dùng "Đã huỷ" để đóng việc đã xử lý tay, bỏ trạng thái đó khỏi danh sách.
- Request đã đóng (xong hoặc huỷ) không còn báo **Request RTR thiếu/sai thông tin**. Request đã xong vẫn quyết định loại
  (offboard xong vẫn phải kiểm BioStar và tài sản).
- **Job:** sau mỗi lần đồng bộ, Job nháp của request đã đóng, và Job lỗi **chưa ghi gì ra hệ thống** của request đã huỷ (hoặc
  hỏng ngay ở bước kiểm tra request), tự huỷ (có lý do, nhật ký kiểm tra). Request mở lại thì đúng Job đó tự mở lại về nháp – Job
  do người huỷ không bao giờ bị mở lại. Job lỗi của request "đã xử lý" vẫn ở hàng việc (ví dụ offboard hỏng ở bước BioStar).
  Không tạo được Job cho request đã đóng (`request_closed`).
- Chưa làm: rule riêng cho onboard bị huỷ mà BioStar/tài sản đã cấp (cần chủ sản phẩm quyết).

## 67. Cảnh báo onboard đã huỷ nhưng còn quyền / tài sản (27/11/2026)

- Chủ sản phẩm: đội IT **không** dùng "Đã huỷ" để đóng offboard đã xử lý tay → giữ danh sách trạng thái huỷ mặc định.
- Rule đối soát mới (nhân viên mà **mọi** request RTR đều đã huỷ, có ít nhất một onboard):
  - `onboard_cancelled_biostar_active` (cao): user BioStar còn hoạt động – khoá hoặc xoá trên BioStar.
  - `onboard_cancelled_assets_in_use` (trung bình): còn tài sản đang gán – thu hồi trên SDP.
- Chống báo nhầm: họ tên trên request phải khớp tên BioStar / user SDP (gõ nhầm Mã NV không "tố" người khác); chỉ một user SDP
  mang mã; user BioStar ở nhóm loại trừ không tính. Chưa có user SDP thì tìm user BioStar chưa thuộc ai cùng 5 số cuối Mã NV
  (duy nhất sau khi lọc còn hoạt động + khớp tên); user đó không còn bị báo thêm "Mã NV trên BioStar không có trong SDP".
- Thông báo nêu số request và ngày tạo (giờ Việt Nam). Giới hạn: tài sản của user SDP chưa có Mã NV không được xét; onboard
  trùng của nhân viên cũ (vào trước khi có tool) vẫn có thể bị báo – xác nhận đã xem. Sau rollback phiên bản, bấm "Đồng bộ ngay".

## 68. Gợi ý Mã NV cho user SDP thiếu mã; xem trước tên khi lập báo cáo chấm công (27/11/2026)

- **Trang "User SDP thiếu Mã NV"** (Dữ liệu nguồn, quyền xem đối soát): user SDP không có Mã NV (hoặc giá trị rác như "N/A",
  "-", "000000") đối chiếu tên với user BioStar 2 của lần đồng bộ gần nhất. Mã đề xuất = **5 số cuối** Mã NV BioStar (theo chủ
  sản phẩm, không chuẩn hoá 6 số), hiện kèm mã gốc trên BioStar. Mức khớp: Khớp tên (cùng tên, khác thứ tự/viết hoa/không dấu),
  Gần đúng (thiếu tên đệm, khác dấu, hoặc ứng viên đã khoá/đã nghỉ), Nhiều ứng viên (kể cả hai user SDP cùng một ứng viên),
  Mã đã thuộc user khác, Không tìm thấy. Không dùng điểm tương đồng: thay một từ trong tên là người khác. Xuất Excel (Mã NV dạng
  chữ, có nhật ký kiểm tra). App **không ghi** vào SDP – sửa Mã NV trên SDP/AD. Lần đồng bộ đọc lỗi SDP → không có danh sách;
  lỗi BioStar → liệt kê nhưng không gợi ý.
- **Báo cáo chấm công:** sau khi dán/nhận diện Mã NV, ô kiểm tra hiện tên SDP + BioStar theo từng mã (5 số cuối, giống lúc xuất),
  tên HR nếu có, và trạng thái (đúng, lệch tên, chỉ SDP, chỉ BioStar, chưa thấy, BioStar đã khoá, chưa rõ khi nguồn lỗi) theo dữ
  liệu đồng bộ gần nhất. Chỉ để kiểm tra – không chặn xuất file.

## 69. Onboard/Offboard tự động với Microsoft hybrid (28/11/2026)

Gỡ quy tắc "tích hợp Microsoft tạm hoãn" theo yêu cầu của chủ sản phẩm (U1–U3 ngày 27/11/2026). Thiết kế gốc §11–12.

- **Kết nối (D1, U1):** 3 connector mới trong core, credentials qua `open_connection` (Read/Write tách bạch): `active_directory`
  (ldap3, LDAPS bắt buộc kiểm chứng chứng chỉ), `exchange` (pypsrp WinRM HTTPS, lệnh dựng bằng cmdlet + tham số, không ghép
  chuỗi), `msgraph` (client credentials / certificate, httpx). `test_connection` chỉ đọc. Dùng tài khoản dịch vụ – không có khoá
  cá nhân; chỉ các bước SDP vẫn dùng `as_user`.
- **Cấu hình (D2, D9):** công tắc `microsoft_enabled` (**mặc định tắt**): khi tắt, bước Microsoft tự bỏ qua (`params.microsoft`,
  C-24) nên hành vi hiện tại không đổi. Cài đặt: UPN domain, thứ tự quy tắc đặt tên §11.5 (vd. `binh.nt`, sAM ≤ 20), ánh xạ
  phòng ban → OU, OU `Ban_Users`, OU giữ mailbox, usageLocation, thời gian chờ. Ma trận cấp phát thêm `license_skus` và
  `software` theo hàng (cấp/chức danh).
- **Onboard (D4):** check_request → `account_plan` (IT xác nhận, ghim sAM/UPN/OU/manager đã kiểm trùng – C-01) → `ad_account`
  (confirm; LDAP add có `employeeID` = Mã NV nguyên chuỗi – C-12; đọc trước nên retry không tạo trùng; Enable-RemoteMailbox) →
  `m365_license` (chờ Entra → còn license? → usageLocation + gán → chờ Exchange Enabled qua provisionedPlans – C-28) → SDP,
  tài sản, BioStar → `it_handover` → biên bản → `rtr_checklist` → đóng request.
- **Offboard (D5):** check_request → BioStar → `account_disable` (confirm; hàng rào nhận diện, disable AD độc lập với Graph, chờ
  Entra rồi revoke – C-38) → `mailbox_handover` (thủ công khi Job chọn giữ) → `ad_move_ban` (confirm; giữ mailbox → OU giữ +
  Job `lifecycle.mailbox_release`; không giữ → Ban_Users – C-39, C-42) → thu hồi tài sản → biên bản → `rtr_checklist` → đóng.
- **An toàn:** bước ghi đọc trạng thái trước, trả `before_state`, không tự rollback; chỉ làm việc khi đúng **một** tài khoản
  theo employeeID, từ chối adminCount=1 và DN ngoài base OU (C-05, C-25, C-40); UPN Entra phải khớp UPN AD (C-27, C-41);
  tái tuyển luôn cấp Mã NV mới (C-44). **Không lưu/hiển thị mật khẩu** (C-02, D6): IT đặt mật khẩu tạm trên ADUC. Audit không
  chứa mật khẩu (C-45, có test quét).
- **HR (U2):** không tích hợp RTR; bước thủ công `rtr_checklist` có checklist và thông tin sẵn để chép sang hệ thống RTR.
- **Playbook:** mẫu onboard/offboard dùng `job` step cho các bước Microsoft mới (không chép checklist); sửa lệch: tên đăng nhập
  `binh.nt` (không `ten.hodem`), OU `Ban_Users` (không "Disabled Users"), thu hồi phiên sau khi disable.
- **Tuỳ chọn giữ mailbox (C-46..C-49):** `options.mailbox_handover` chỉ có khi Job có bước Microsoft (`params.microsoft`); PUT
  params và GET prepare kiểm phạm vi assignee/`view_all` như API core (`check_job_scope`). Người được làm Job đổi được tuỳ chọn
  tới khi `ad_move_ban` được xác nhận (409 `option_locked` sau đó); wizard offboard có bước "Giữ mailbox", cảnh báo khi bật mà
  chưa cấu hình `ad_retained_ou`. Khi tắt tuỳ chọn, bước `mailbox_handover` chỉ còn "Bỏ qua bước" (không có nút Hoàn tất).
- **Bổ sung review:** C-03 (hàng rào nhận diện trước mọi ghi), C-33 (kiểm Ban_Users/OU giữ trước khi chạm AD), C-36 (disable AD
  độc lập với Graph). Guide Playbook đã xuất bản từ mẫu cũ **không tự đổi**: muốn có các bước Job mới, tạo lại guide từ mẫu.
- **Giới hạn:** Kerberos/GSSAPI chưa làm (LDAPS + tài khoản dịch vụ); chỉ **test bằng fake** (Graph mock `respx`, WinRM/LDAP
  fake ở lớp client) – chưa chạy trên tenant thật. Cần kiểm trên tenant thật: `employeeId` có đồng bộ lên Entra không;
  `usageLocation` của user đồng bộ; `RemoteRoutingAddress`; LDAPS phải trỏ **một** DC cố định (tránh trễ nhân bản); thời gian
  `provisionedPlans` lên Enabled. Thuyên chuyển (TRANSFER) và shared/forward mailbox tự động để sau.
- Phase 70 (sau review): kiểm kê và sổ TSCĐ theo TT200/TT133.

## 70. Thuyên chuyển tự động với Microsoft hybrid (28/11/2026)

Phase 70a: bỏ "Transfer stays manual" khi bật `microsoft_enabled`; khi tắt, Job thuyên chuyển giữ nguyên luồng làm tay cũ
(`groups_remove`, `groups_add`). Phase kiểm kê và sổ TSCĐ (TT200/TT133) đổi số sang 71.

- **Quyết định của chủ sản phẩm:** (1) nhãn trong request thuyên chuyển **cấu hình được** (`transfer_new_labels`,
  `transfer_old_labels` theo từng trường; mặc định = nhãn thường), vì chưa có mẫu request chuẩn; (2) mọi thay đổi quyền chạy
  **đúng ngày hiệu lực** – thêm và gỡ cùng lúc, không gỡ sớm; (3) nhóm quyền ra vào BioStar **theo phòng ban**, áp dụng cả
  onboard.
- **Luồng:** check_request → find_sdp_user → `transfer_plan` (IT xác nhận, ghim) → `ad_transfer` (confirm; thêm nhóm → thuộc
  tính → chuyển OU → gỡ nhóm cũ sau cùng) → `m365_relicense` (một lần gọi thêm + gỡ SKU) → `biostar_transfer` →
  `transfer_assets` (thiết bị theo cấp mới) → `rtr_checklist` → đóng request.
- **Kế hoạch (C-01, C-03, C-09):** trường trống / không có trong request = **không đổi** (không bao giờ ghi rỗng); nhóm đích
  = hợp mọi rule khớp (Khối, Phòng, Bộ phận); nhóm gỡ = nhóm hiện tại ∩ nhóm trong ánh xạ − nhóm đích; manager không tìm thấy
  → cảnh báo, giữ nguyên. Plan hiển thị nguồn từng giá trị: *Request mới / Request cũ / AD hiện tại*.
- **Phân quyền (C-07):** chỉ người có `lifecycle.job.assign` được bỏ chọn nhóm gỡ hoặc đổi OU (API kiểm lại, 403 `forbidden`);
  UI khoá ô và ẩn chọn OU với người khác. Nhóm kiểm lúc chạy: là group, `adminCount`≠1, nằm trong `ad_group_base` nếu đặt; OU
  đích không gồm Ban_Users và OU giữ mailbox.
- **Giao diện:** form `transfer_plan` (bảng Trước → Sau, nhóm thêm / gỡ, OU đích, ngày áp dụng), panel `transfer_assets`
  (Cần bổ sung kèm liên kết đề xuất mua, Vượt chuẩn, xác nhận). Cấu hình module: mỗi dòng ánh xạ OU thêm *Nhóm AD* và
  *Nhóm quyền ra vào BioStar*; thêm `ad_group_base`; nhãn mới / cũ cho từng trường.
- **Playbook:** mẫu mới "Thuyên chuyển nhân viên" dùng `job` step cho từng bước của Job (không chép checklist); khi tắt
  Microsoft đi nhánh `groups_remove` / `groups_add`. Guide đã xuất bản không tự đổi – muốn có mẫu mới, tạo lại từ mẫu.
- **Giới hạn:** chỉ **test bằng fake** (không chạy trên tenant thật); chưa có mẫu request thuyên chuyển thật nên nhãn cần
  cấu hình và kiểm bằng request đầu tiên; liên kết đề xuất mua dùng form onboard (chỉ đổi lý do).
- Trước khi bật cho thuyên chuyển: lấy 3–5 request thuyên chuyển thật để cấu hình nhãn mới/cũ. Thay đổi quyền (AD, license,
  BioStar) chạy **đúng ngày hiệu lực**; request thiếu ngày thì IT phải nhập ngày ở bước Kế hoạch. Kế hoạch đọc lỗi → nút
  "Chuẩn bị lại".

## 71. Kiểm kê: gọn luồng + đối chiếu sổ TSCĐ / CCDC Kế toán (TT200/TT133) (28/11/2026)

- **Phạm vi khu (một luật):** người không có quyền xem toàn bộ chỉ thấy và thao tác tài sản thuộc khu được giao; quét/thêm máy
  ngoài sổ luôn kèm khu đang đi; quét được máy của khu khác (đang chờ kiểm) thì máy chuyển về khu đó (có nhật ký kiểm tra);
  biên bản kiểm kê chỉ người xem toàn bộ mới mở được.
- **Gọn luồng:** "Hư hỏng nhẹ" không còn là chênh lệch (áp cho kỳ đang mở; kỳ đã đóng giữ quy tắc cũ – `rules_version`);
  hướng xử lý chỉ cho phép theo loại chênh lệch, nhãn nói đúng việc ("Sửa SDP (làm tay)", "Đề nghị KT ghi tăng"…); nút
  "Áp hướng xử lý gợi ý" (vẫn phải xác nhận từng dòng trước khi đóng kỳ); ghi nhận cả bàn một lần; xác nhận trước khi đóng
  kỳ; gợi ý người ký kỳ trước; Supervisor được giao khu (migration cấp cho bản cài cũ); màn đi kiểm dùng tốt trên điện thoại.
- **Sổ Kế toán:** nhập sổ **TSCĐ** và sổ **CCDC** (xlsx, theo từng kỳ) – nhận cột theo tên cột TT200/TT133 (có chọn cột tay),
  header 1–2 tầng, số kiểu Việt Nam (1.234.567 · (1.234.567) · 1.234- · "-" = 0); bỏ dòng đánh số cột, dòng nhóm/Cộng/Tổng,
  dòng chữ ký; ô tiền không đọc được → **chặn nhập** và chỉ rõ ô; xem trước rồi mới nhập (phải đúng file đã xem); app không
  lưu file sổ (chỉ giữ mã băm).
- **Đối chiếu 3 chiều** (Sổ KT ↔ SDP ↔ Thực tế) theo Mã TSCĐ (serial dự phòng khi sổ có cột serial): đủ / mất hết / **thiếu
  một phần → ghi chú, Kế toán xác định giá trị (app không tự chia tiền)** / chưa kiểm / có trong sổ KT nhưng không có trên SDP /
  có trên thực tế nhưng không có trong sổ KT. Nhiều dòng cùng mã mà không ghi số lượng = một tài sản (có ghi chú).
- **Xuất:** file tổng thêm sheet **Mẫu 05-TSCĐ** (giấy làm việc gửi Kế toán, "Số liệu tạm" khi kỳ chưa kết thúc kiểm), "Đối
  chiếu CCDC" và hai sheet ngoại lệ. **Số tiền** (nguyên giá, giá trị còn lại) chỉ người có quyền *Số liệu tài chính kiểm kê*
  (Manager, Supervisor) và xem toàn bộ thấy; biên bản ký chỉ có **số lượng** đối chiếu sổ.
- **Bản cài đang chạy:** mẫu biên bản kiểm kê (DOCX) đổi (thêm "Hư hỏng nhẹ" và bảng đối chiếu sổ) – app chỉ nạp mẫu mặc định
  khi chưa có mẫu, nên vào "Mẫu biên bản" tải bản mới.
- **Giới hạn:** chưa thử với file sổ thật từ phần mềm kế toán (MISA/Fast…) – nhập thử file thật và kiểm tổng nguyên giá ở bước
  xem trước; xử lý chênh lệch không ghi ngược SDP.

## 72. Rà soát tổng thể: bảo mật, đúng đắn, hiệu năng, UI/UX (28/11/2026)

Sửa các điểm tìm được ở 3 lượt khảo sát (UI/UX, backend, tính năng vận hành). Mọi mục **chỉ thử với fake/respx và test, chưa
chạy với hệ thống thật**.

- **Lỗi không nuốt quyền cá nhân (Q-01a):** `prepare_collect` chỉ bắt lỗi mạng rồi dùng giá trị dự phòng; `PersonalCredentialMissing`
  được ném lại để bước chờ khoá cá nhân (đúng quy tắc *không rơi về khoá dùng chung*). Ngày biên bản kiểm kê tính theo giờ VN
  (`today_vn`). Upload ảnh Playbook đọc có giới hạn (`max_upload_mb`) và dùng `safe_filename`.
- **Xuất Excel dùng chung (Q-01b):** `core.xlsx` (`safe`, `header`) thay 6–7 bản chép tay. `safe` thêm dấu `'` trước ô chuỗi bắt đầu
  bằng `= + - @` TAB CR (chống formula injection). Xuất đề xuất mua giờ cũng escape, **ghi audit** `workload.purchases_exported`
  và giới hạn 20.000 dòng (quá → `export_too_large`).
- **Không trả lỗi kỹ thuật thô (Q-01c):** lỗi lạ trong bước workflow và bước chuẩn bị chỉ hiện "mã tham chiếu: <ref>" (cùng
  `ref` ghi trong log, lấy từ correlation id); `AppError` vẫn hiện message tiếng Việt của nó. `last_error` của tác vụ lập lịch
  chỉ người có quyền sync/quản lý (`workload.sync.run`, `lifecycle.reconciliation.sync`) thấy nguyên văn; người khác chỉ thấy
  "Lần chạy gần nhất lỗi – xem nhật ký hệ thống."
- **Phạm vi biên bản (Q-02, Q-02b; quyết định U1, C-01, C-02, C-11–C-14):**
  - `core_document.job_id` (nullable, FK có tên, migration `0011_core` + backfill từ output bước). `DocumentKind.view_all_permission`:
    biên bản kiểm kê (STOCKTAKE) = `None` (giữ như cũ); bàn giao / thu hồi = `lifecycle.job.view_all`.
  - Không có quyền xem toàn bộ (và không có `manage_permission`) → chỉ thấy biên bản do mình lập **hoặc** gắn Job mình được xem
    (Job chưa giao hoặc giao cho mình – cùng quy tắc `check_job_scope`, viết bằng SQL ở `scope_clause`). Áp cho list, get, tải
    file/PDF, xem trước, `attach-sdp`; ngoài phạm vi trả **404** (không lộ có tồn tại).
  - Sửa / chốt / huỷ **bản nháp** (`can_edit_draft`): người lập, người có `manage_permission`, hoặc người đang chạy Job chứa biên
    bản (cần `create_permission` + trong phạm vi) – vì bản nháp do worker lập. Tải bản ký (`upload_signed`, bản đã chốt) = phạm vi
    xem + `create_permission`, giống `attach-sdp` (C-13). API trả cờ `can_edit`, `can_upload_signed`; UI dùng cờ, không đoán bằng `can()`.
  - **Hệ quả chấp nhận:** (1) *Job chưa giao → mọi Operator xem được* biên bản của Job đó (thống nhất với `check_job_scope`);
    (2) **tái phân công → người cũ mất quyền xem** biên bản đã chốt của Job; (3) biên bản không gắn Job: chỉ người lập + người
    có view_all; (4) **giới hạn backfill (C-14):** `job_id` chỉ suy ra được từ output bước nên bản đã huỷ rồi lập lại, hoặc Job mở
    lại, có thể không có `job_id` → chỉ người lập và người có view_all thấy (đóng, không lộ thêm). Muốn gắn lại thì lập lại biên bản.
- **Hiệu năng (Q-03):** `list_requests` phân trang trong SQL; danh sách người được giao bỏ N+1 (1 truy vấn). `core.text`
  (`fold`, `fold_sql`) là một bản chung cho lifecycle / workload (hai module giữ alias gọi lại); có test đặc tả.
- **Core UI & a11y (Q-04a):** `Field` gộp `aria-describedby` (gợi ý + lỗi); thân `Dialog` là `role=region`; toaster và scroll-padding
  trên điện thoại; một tên cho một khái niệm ("Trang chủ", "Trễ hạn"); màu mức ưu tiên đúng; trạng thái "đang mở" không quay;
  nhãn nút nói đúng việc; `ConfirmDialog` đơn giản (không mã) cho xoá.
- **Trang (Q-04b):** Nhận hàng có mục điều hướng cho Operator; Kiểm kê sang nhóm công việc; trạng thái lỗi (`ErrorState`) cho Receive,
  JobWizard, JobsPage; thông báo cắt "Đang hiện N / tổng" (`TruncationNotice`); ngày theo giờ VN; hiện lý do nút bị khoá; bỏ polling khi
  không mở; huy hiệu số việc trên rail; tìm kiếm Job lưu trên URL (`?q=`).
- **Deferred (không làm ở phase này):**
  - Xác nhận trước khi xoá ở `StepVerification`, `StocktakeAreas`, `GuideEditor`… (mới có cho bằng chứng / báo giá).
  - Widget còn poll vô điều kiện 30–60 s (ví dụ `MyJobs`, `MyTickets`).
  - Tên hàng đợi vẫn là "Việc của tôi" (chưa đổi sang "Việc tiếp theo").
  - `_reassign` / `_receive` (workload) còn đưa `str(exc)` thô vào message của bước – chưa dùng mã tham chiếu.
  - `sla_due_soon_hours` chưa có ô trong SettingsPage (đặt qua API cấu hình).

## 73. IT Support: bảng SLA, tìm kiếm toàn cục, thư tóm tắt, thao tác nhanh trên ticket (28/11/2026)

Bốn tính năng người dùng chọn. Mỗi tính năng: **chỉ thử với fake/respx, chưa chạy với hệ thống thật** (SDP, relay SMTP, Teams).

### SLA & tuổi ticket (F-01) – `GET /api/workload/sla`, trang `SlaPage`

- Dùng dữ liệu ticket đã đồng bộ (`priority`, `due_by`, `created_at`, `phase`); đếm trong SQL, chỉ ticket đang mở của app.
- **Thứ tự phân loại** (cái đầu khớp là thắng): `on_hold` ("tạm dừng", theo `phase`) → `due_by` rỗng = "không có hạn" → `due_by` < bây giờ =
  "trễ hạn" → `due_by` < bây giờ + `sla_due_soon_hours` (mặc định 24, 1–168) = "sắp đến hạn" → "đúng hạn". Ticket không có `created_at` không vào cột tuổi.
- Tuổi theo nhóm 0–1 ngày, 1–3, 3–7, 7–14, >14. Chia theo nhóm, danh mục, mức ưu tiên; chia theo kỹ thuật viên chỉ khi có `workload.tickets.view_all`
  (người khác chỉ thấy ticket của mình qua `_scope`). Danh sách khẩn: tối đa 50 ticket trễ / sắp đến hạn, `due_by` tăng dần.
- **Danh mục:** thêm cột `category`, `subcategory` (migration `0007_workload`). Ticket mở đã lưu trước đó (`category` NULL) được **đọc lại** sau mỗi
  lần đồng bộ, từng đợt 100 id; đợt SDP trả lỗi giữ NULL và thử lại lần sau.
- **Chưa kiểm với SDP thật:** cú pháp tìm `{"field":"id","condition":"is","values":[…]}` của lần đọc lại.
- Deferred: ô `sla_due_soon_hours` trong SettingsPage.

### Tìm kiếm toàn cục (F-02) – `GET /api/search?q=`, Ctrl+K

- **Hook `SearchSource(key, permission, label, search)`** trong manifest (`ModuleManifest.search_sources`), giống `NextActionSource`: mỗi nguồn
  tự áp **quyền + phạm vi hàng** y như endpoint danh sách của thực thể đó và **chỉ khớp trường danh sách hiển thị cho người đó** (không mô tả task,
  không giá, không lý do). Nguồn: Job và Biên bản (core, `core/search/sources.py`; Job theo `view_permission` + `view_all_permission` từng workflow, biên
  bản theo `scope_clause` từng loại), Request SDP (lifecycle), Task + Đề xuất mua (workload), Playbook (người không sửa chỉ thấy guide đã xuất bản).
- **Giới hạn:** endpoint cần `core.dashboard.view`; `q` đã `strip`, tối đa 100 ký tự; sau `fold` phải ≥ 2 ký tự, nếu không trả rỗng và **không
  truy vấn**; mỗi nguồn tối đa 5 dòng; các nguồn chạy **tuần tự** trên một session (AsyncSession không an toàn khi song song).
- **Timeout 2 giây mỗi nguồn** (`asyncio.wait_for`). Nguồn lỗi / quá hạn: ghi log, `rollback` session, thêm **tên module** vào `failed`
  (không trả lỗi thô); các nguồn khác vẫn trả. Palette ghi chú "không tìm được ở …".
- **Không dấu:** so khớp `fold_sql(cột).contains(fold(q), autoescape=True)` (`translate`, không cần extension): "nguyen" khớp "Nguyễn".
- Palette: mục menu trước; từ 2 ký tự, debounce 250 ms, huỷ request cũ; phím mũi tên đi qua mọi dòng; trạng thái đang tải / "Không tìm thấy".
- Nguồn của module mới: khai `SearchSource` trong manifest (xem `docs/adding-a-module.md`).
- **Deferred (Gate 2):** C-36 core gắn cứng route lifecycle cho Job workload / biên bản kiểm kê (role mặc định đều có `lifecycle.job.view`; lỗi biên
  bản kiểm kê vẫn mở được từ danh sách "Tất cả"; sau này khai href trên `WorkflowDefinition` / `DocumentKind`). C-37 `?open=` của đề xuất mua chỉ tìm trong
  1000 dòng đầu; quét tuần tự, khoảng trắng kép / NFD chưa chuẩn hoá; hiệu năng (Q1) chờ spike `EXPLAIN` khi có số liệu production.
- **Q2:** Job chưa giao lộ tiêu đề ticket cho mọi Operator qua tìm kiếm, nhất quán với danh sách Job (Operator thấy Job chưa giao).
- Đã sửa ở Gate 2: href ticket `?state=all&q=` (ticket đã đóng vẫn mở được; `display_id or id`), bỏ trạng thái thô khỏi detail Job / biên bản, guide nháp
  trỏ `/playbook/{id}/edit`.

### Thư tóm tắt "Việc tiếp theo" (F-03, F-03b) – `core/notifications`, tác vụ `core.notifications`

- **Tuỳ chọn:** mỗi người tự bật ở trang cá nhân (`/me/notifications`, mặc định **tắt**); quản trị đặt công tắc tổng `enabled` (mặc định tắt) cùng giờ
  gửi, hồ sơ SMTP / Teams, `max_per_run` (quyền `core.notifications.manage`). Người không có email hoặc bị khoá bị bỏ qua; UI cảnh báo khi chưa có email.
- **Lịch:** giờ theo giờ VN (mặc định 08:00 và 13:30; tối đa 6 giờ). Tác vụ chạy mỗi 5 phút; một "slot" (`YYYY-MM-DDTHH:MM`) được phục vụ bởi lần chạy
  nào bắt đầu trong **90 phút** sau giờ đó (cửa sổ `WINDOW`); phục vụ muộn hơn 15 phút thì ghi cảnh báo `notification_slot_late`.
- **Nội dung:** đúng "Việc tiếp theo" của người nhận, tính lại bằng **quyền của chính họ lúc gửi** (`NextActionSource.load`), nên không lộ gì ngoài những gì
  họ vốn thấy. Chỉ gồm người có `core.dashboard.view`. HTML được escape; link ghép từ `app_base_url`.
- **Chống trùng (`core_notification_item`):** một mục chỉ gửi lại khi **mức ưu tiên khẩn hơn** (số nhỏ hơn) lần gửi trước **hoặc tiêu đề đổi** (Job sang
  bước khác, số ticket trễ đổi). Mục biến mất rồi quay lại được coi là tin mới (chỉ quên khi mọi nguồn trả lời đủ, tránh quên nhầm lúc một nguồn lỗi).
- **Ghi nhận trước khi gửi (C-06):** dòng `core_notification_sent` (duy nhất theo người + kênh + slot) được **claim và commit trước khi gửi**. Trạng thái:
  - `sent` – đã giao cho relay.
  - `failed` – relay từ chối rõ ràng (`smtp_refused`, `smtp_invalid_message`, `smtp_error`…): **không gửi lại trong slot đó**; các mục chưa được "nhớ"
    nên sẽ là tin mới ở slot sau.
  - `aborted` – chắc chắn chưa gửi do hệ thống (`smtp_auth`, `smtp_connect`, `smtp_tls`, `smtp_insecure_auth`): **dừng cả lượt ngay** (không đập
    relay / khoá tài khoản), người kế tiếp chưa bị claim; lần chạy sau trong cửa sổ 90 phút **claim lại** dòng `aborted`.
  - `pending` – crash hoặc **timeout giữa lúc gửi** (`smtp_unknown`, không biết thư đã đi chưa): lượt chạy dừng, dòng giữ `pending` và **không bao giờ tự
    gửi lại** (claim chỉ lấy lại dòng `aborted`). Thà mất một thư còn hơn trùng; người đó nhận lại ở slot sau nếu mục còn đó, và các mục của họ chưa được ghi nhớ.
- **Giới hạn lượt:** duyệt mọi người đã bật theo thứ tự id; `max_per_run` (mặc định 200) chỉ đếm thư gửi, phần còn lại xét ở lần chạy sau (claim giữ idempotent).
  Lỗi đọc của một người chỉ cô lập người đó (`begin_nested`).
- **Teams:** một tin mỗi slot, đăng sau khi đã duyệt hết người của slot (không đăng khi bị `max_per_run` chặn dở). Nội dung = **tồn đọng hiện tại**: số mục theo
  mức ưu tiên của mọi người nhận trong slot, **khử trùng theo key**, **không tên / tiêu đề / số tiền**. Không đăng số liệu thiếu (một người đọc lỗi → bỏ).
- **SMTP (`core/connectors/smtp.py`):** thư viện chuẩn `smtplib` chạy qua `to_thread`; `tls_mode` = `starttls` | `ssl` (cổng 465) | `none` (chỉ khi không đăng
  nhập – từ chối AUTH trên kênh không mã hoá). `test_connection()` = EHLO / STARTTLS / AUTH / NOOP, không gửi thư. **Credential bị xoá khi đổi `base_url`
  origin hoặc `host` / `port` / `tls_mode`** (`credential_bound_config`; cả khi nhập cấu hình) để mật khẩu không bị gửi tới máy khác.
- **Webhook Teams là bí mật:** URL webhook nằm ở credential, **không có hint** (không lưu 4 ký tự cuối), không vào log / audit; `httpx` / `httpcore` ép mức
  WARNING vì INFO in cả URL. `test_connection()` chỉ DNS + TLS (không đăng tin). URL sai → `teams_invalid_webhook`.
- **Deferred:** CA nội bộ tuỳ chỉnh cho relay (hiện dùng kho CA hệ thống; relay dùng CA riêng cần cài vào kho của container). Gửi lại khi timeout: xem mục
  `pending` ở trên – chủ ý không tự gửi lại.

### Thao tác nhanh trên ticket (F-04, F-04b) – `POST /api/workload/tickets/{id}/note` và `/close`, `TicketActions`

- **Quyền:** `workload.tickets.update` (manager, supervisor, operator). Không có `tickets.assign` thì chỉ thao tác ticket **của mình** (technician SDP gắn với người
  dùng); ticket của người khác hoặc không tồn tại đều trả 404; ticket không còn mở → `ticket_not_open`.
- **Chạy như Job trong worker** (workflow `workload.ticket_note`, `workload.ticket_close`), `as_user` = người tạo → ghi SDP bằng **khoá API cá nhân**; thiếu khoá thì
  bước chờ, không dùng khoá chung. `view_all_permission` = `tickets.assign` (người khác không thấy Job của bạn). Có `audit.record` khi yêu cầu (`ticket_note_requested`…).
- **Ghi chú:** nội dung `html.escape`, thêm hậu tố `(infra-ops #<8 ký tự id Job>)`; trước khi ghi đọc `request_notes`, thấy hậu tố thì bỏ qua (idempotent khi thử lại).
- **Đóng:** ghi chú kết quả bắt buộc (≥ 5 ký tự), rồi đổi trạng thái sang `close_status` (cấu hình, mặc định "Resolved"). Bước đổi trạng thái `confirm=True`: người dùng
  **nhập số request** để xác nhận ngay trong dialog (không cần sang trang lifecycle). Lúc chạy **đọc lại request trước**: nếu không còn "mở" trên SDP (đã Closed /
  Cancelled…) thì **không ghi**, báo "đã ở trạng thái …" và cập nhật Ticket cục bộ theo trạng thái hiện tại (không hạ Closed về Resolved). Kiểm lại quyền lúc chạy: người
  tạo không còn là technician của request và không có `tickets.assign` → bước `failed`.
- **Chặn khi có Job đang mở (C-03, C-16, C-17):** Job chưa `completed`/`cancelled` (**kể cả `failed`**) có `external_ref` hoặc `params.request_id` = ticket → `ticket_has_open_job`
  kèm id Job (UI chỉ link khi `can(lifecycle.job.view)`); kiểm lúc tạo (dưới `SELECT … FOR UPDATE` ticket, chống bấm đúp) **và lại lúc chạy**. Ghi chú đã gửi không bị rollback.
- **Rủi ro chưa kiểm:** quy tắc đóng của SDP thật có thể **bắt buộc Resolution** (hoặc trường khác) khi chuyển sang Resolved/Closed – chưa thử với SDP thật; nếu SDP
  từ chối, bước `failed` và người dùng thử lại / đóng tay. `close_status` đổi được trong cấu hình workload.
- **Bỏ:** nút "Mở Playbook" (Playbook chưa nhận `?q=`); liên kết đề xuất mua dùng URL có sẵn.
- Ghi chú trước khi xác nhận đóng: đã chấp nhận (ghi chú là bước 1, trạng thái là bước 2 có xác nhận).

- **Sau Phase 73 – gỡ vòng import trong core (28/11/2026):** graphify phát hiện vòng `core/search/sources.py →
  core/documents/service.py → core/modules/registry.py → core/permissions.py`. Gốc: `core/permissions.py` vừa chứa hằng
  số quyền (nhiều module core import) vừa chứa `CORE_MANIFEST` (kéo theo search, thông báo, pump, widget). Sửa:
  `core/permissions.py` chỉ còn hằng số (module lá), `CORE_MANIFEST` sang `core/core_manifest.py`,
  `build_registry(core, enabled)` nhận manifest từ `main` / `worker` / `cli`. `tests/test_import_cycles.py` phân tích
  AST mọi import trong `app/core` (kể cả trong hàm) và chặn mọi vòng, trừ cụm connector tự đăng ký có chủ ý.

## 74. Playbook trong Job (28/11/2026)

Operator nhận Job Onboard / Offboard / Thuyên chuyển thì trang Job tự hiện Playbook tương ứng, chạy cho Mã NV của Job: bước Job hiện trạng thái thật,
bước tay Operator tick, bước rẽ nhánh chọn tại chỗ. Tiến độ lưu theo Job và có audit. Mã: `modules/playbook/{run,jobs_api,next_actions,models,settings}.py`,
migration `0004_playbook`, slot `FrontendModule.jobPanels` (core) + `JobPlaybookPanel` (module playbook). **Chỉ thử với dữ liệu giả** (chưa thử với Job / SDP thật).

### Quyết định của người dùng (28/11/2026)

| # | Quyết định |
|---|---|
| U1 | Playbook nằm **trong trang Job** (khung trên trang Job); tiến độ lưu **theo Job** và có audit. |
| U2 | Bước tay **được lưu nhưng không chặn đóng Job**; khi Job đã hoàn tất mà còn bước tay chưa xong thì panel cảnh báo và "Việc tiếp theo" nhắc. |
| U3 | Chọn Playbook: người có `playbook.guides.publish` **gán** Playbook đã xuất bản cho từng quy trình (setting `workflow_guides`); chưa gán thì tự lấy Playbook đã xuất bản có bước `job` của quy trình đó; nhiều ứng viên thì yêu cầu gán. |

### Ranh giới module

- `lifecycle` **không import** `playbook` (BE + FE). Core FE thêm slot `FrontendModule.jobPanels` (giống `portal`); `JobPage` của lifecycle render panel lấy từ `useModules()`
  (lọc theo `can(permission)`), `playbook` đăng ký `JobPlaybookPanel`. BE: `playbook` đọc `app.core.workflow.models.Job` và dùng phạm vi Job của core (`check_job_scope`).
- Core `WorkflowDefinition.subject_is_employee: bool = False`; lifecycle đặt `True` cho onboard / offboard / transfer / mailbox_release. Là cơ chế chung cho mọi workflow,
  nhưng chỉ kiểm thử với các quy trình lifecycle.

### Chọn Playbook cho Job (`resolve`)

Thứ tự: **đã ghim** (Job đã có run) → **đã gán** (`workflow_guides[workflow_key]`, phải còn tồn tại và đã xuất bản; id mồ côi / chưa xuất bản bị bỏ qua) →
**đúng một** Playbook đã xuất bản có bước `job` của quy trình → **nhiều ứng viên** (chỉ người có `playbook.guides.publish` nhận danh sách `ambiguous` để vào gán;
người khác chỉ thấy "không có") → **không có** = `GET` trả 200 `{guide: null}` và panel **không hiện** (trang Job của workflow khác không bị ảnh hưởng).
Gán qua `GET/PUT /api/playbook/settings/job-guides` (audit qua `core.settings`), UI nằm trong trang Playbook; chỉ gán được Playbook đã xuất bản và quy trình có thật.
`step_guide` (liên kết từ bước Job sang Playbook) ưu tiên Playbook đã gán cho quy trình.

### Cách chạy trên Job (`run_for_job`, hàm thuần)

| Loại node | Quy tắc |
|---|---|
| **Bước tay** | `step` có **≤ 1 con** (kể cả node gốc). Tick được; không chặn đi tiếp. |
| **Lựa chọn** | mọi node **không phải** `check` / `switch` / `outcome` có **≥ 2 con** (kể cả node `job` như `collect`, `transfer_plan` của Offboard / Thuyên chuyển). Nhãn nhánh rỗng hiện "Nhánh N". |
| **Bước `job`** | hiện **trạng thái thật** của `JobStep` (tiêu đề lấy từ Job); quy trình của Job này không có bước đó thì "Không áp dụng cho Job này". Không tick được; nếu có ≥ 2 con thì vẫn là lựa chọn. |
| **`check` / `switch`** | tự quyết bằng fact (xem "Đóng băng" dưới đây). |

- **Vòng lặp:** gặp lại node đã thăm thì dừng `needs_choice` tại **node lựa chọn gần nhất trong vòng** và **hỏi lại**; lựa chọn cũ bị bỏ qua ở lần thăm sau, UI không hiện lại nhánh đã chọn ở
  lần trước; chọn lại đúng nhánh cũ là no-op. Vòng không có node lựa chọn thì trạng thái `loop`. Đổi nhánh làm mark của nhánh bỏ thành "đã làm ở nhánh khác".
- **Đánh dấu:** *xong* (`done`), *Không áp dụng* (`na`, **bắt buộc lý do** 3–500 ký tự; không áp dụng cho node lựa chọn), hoặc **bỏ tick** (xoá mark). Lưu `done_by` / `done_at`, giữ nguyên khi Job chuyển người.
  Tick node ngoài nhánh đang đi vẫn được nhưng không tính vào số bước còn lại (N chỉ đếm bước tay trên nhánh đang đi chưa `done` / `na`); chưa tới `outcome` / hết nhánh thì panel báo "chưa đi hết nhánh".
- **Đóng băng quyết định:** mỗi lần ghi, các `check` / `switch` mới đi tới trên nhánh hiện tại được lưu vào `decisions` (`{branch, left, right, op, result, frozen_at}`, giá trị fact đã chuyển thành JSON an toàn);
  các lần chạy sau dùng quyết định đã lưu nên **fact đổi không làm lật nhánh**. Không đóng băng khi `missing_data` / `no_branch`. Nút **"Kiểm tra lại"** (`DELETE …/decisions/{node}`, quyền execute + audit)
  bỏ quyết định để tính lại từ fact sống. Job chưa có run thì fact sống, không tính N / next action.
- **Facts** chỉ nạp khi `workflow.subject_is_employee` là `True` (Mã NV = `job.subject_key`, chuỗi, zero-fill 6 như `run_guide`, vd `003551`); workflow khác: check không có dữ liệu = "chưa biết".

### Ghim phiên bản và ghi (API)

- `GET /api/playbook/jobs/{job_id}` – không ghi gì. Trả `guide {id,title,version}`, `pinned`, `run` (cây đã chạy), `can_edit`, `employee_id`.
- `PUT|DELETE /api/playbook/jobs/{job_id}/marks/{node_id}`, `PUT|DELETE …/choices/{node_id}`, `DELETE …/decisions/{node_id}`. Client luôn gửi `guide_id` + `version` **đang hiển thị** (body với PUT, query với DELETE).
- **Ghim ở lần ghi đầu:** tạo `playbook_job_run` (khoá Job `FOR UPDATE`) với đúng `guide_id` + `version` client gửi; nếu khác kết quả `resolve` hiện hành → **409 `playbook_changed`** ("Playbook vừa đổi, tải lại trang").
  Job đã ghim thì mọi lần ghi phải khớp bản đã ghim, nếu không 409; xuất bản v2 sau khi ghim vẫn chạy v1. Xoá guide chen giữa lúc ghim (IntegrityError) cũng thành 409. Lần ghim ghi audit `playbook.job_pinned`.
  Thao tác **gỡ** (`DELETE`) trên Job chưa ghim **không ghim**, trả payload hiện tại.
- Mọi thay đổi có `audit.record` cùng transaction (`job_mark_set` / `job_mark_cleared`, `job_choice_set` / `job_choice_cleared`, `job_decision_dropped`). Không ghi `JobEvent`.
- **`job_busy`:** ghi chờ khoá dòng Job tối đa **3 giây** (`SET LOCAL lock_timeout`); quá hạn (worker đang chạy một bước) → 409 `job_busy` "Job đang chạy một bước – thử lại sau ít giây."

### Quyền (least privilege)

- Đọc: `playbook.guides.view` **và** quyền xem của workflow **và** phạm vi Job của core (`check_job_scope`: Operator chỉ thấy Job của mình, ngoài phạm vi 403/404 như core). Ghi: thêm quyền **execute** của workflow
  (viewer không tick được; nút tick ẩn bằng `can_edit` / `can()`). Panel ẩn khi module playbook tắt hoặc thiếu `playbook.guides.view`.
- Danh sách ứng viên khi mơ hồ, link gán và API `settings/job-guides` chỉ cho `playbook.guides.publish` (Administrator / Manager / Supervisor).
- Job **đã hoàn tất vẫn tick được** (để dọn bước tay sau khi đóng Job); Job **đã huỷ thì không** (409 `job_cancelled`, panel chỉ xem). Wizard và màn đầy đủ đều có khung (wizard: thu gọn dưới bước hiện tại, mọi trạng thái Job).

### "Việc tiếp theo" và xoá Playbook

- `NextActionSource` playbook (priority 3, key `playbook:job:{id}`): cho **assignee hiện tại** của Job `completed` trong **≤ 30 ngày**, **chỉ Job đã có run**, workflow người đó có quyền xem, khi còn bước tay
  trên nhánh hoặc chưa đi hết nhánh (`needs_choice`); **không** nhắc vì thiếu dữ liệu / không có nhánh (người dùng không sửa được). Chỉ dùng quyết định đã lưu, không gọi `FactSource`. Link `/{module}/jobs/{id}`.
- **Xoá Playbook bị chặn** (`Conflict`, tiếng Việt) khi còn Job **chưa huỷ** đang dùng nó; `playbook_job_run` / `playbook_job_mark` cascade theo guide và Job. Hệ quả **chấp nhận**: Playbook đã ghim bởi Job `completed`
  **không bao giờ xoá được** (chỉ huỷ xuất bản / thay bản mới).

### Dữ liệu (`0004_playbook`)

`playbook_job_run(job_id PK → core_job ON DELETE CASCADE, guide_id → playbook_guide ON DELETE CASCADE, version, choices JSONB, decisions JSONB, pinned_at, pinned_by)`;
`playbook_job_mark(job_id → playbook_job_run CASCADE, node_id, status done|na, reason, done_by, done_at, PK(job_id,node_id))`. Setting `workflow_guides: {workflow_key: guide_id}` ở `core.settings`.

### Chấp nhận / Deferred

- Panel **hiện bản cũ** của Playbook tới khi Job đổi (`version` của Job đổi thì refetch) hoặc tới khi ghi lần đầu bị 409 (Job chưa ghim mà Playbook vừa đổi); sau 409 tải lại là đủ.
- Chưa có trigger riêng khi "nhận Job"; không chặn đóng Job; không sửa sơ đồ Playbook trong Job; cơ chế chung cho mọi workflow nhưng chỉ kiểm thử 3 quy trình lifecycle (reassign / receive / ticket_* ngoài phạm vi).
- Job chưa giao ai thì ai có quyền execute + phạm vi cũng tick được (nhất quán với core).
- **Chưa thử với Job / SDP thật; chỉ thử với dữ liệu giả.**

## 75. UI/UX theo critique: nhận Job trong wizard, trạng thái trung thực (28/11/2026)

- **Đầu vào:** `/impeccable critique` toàn app, 28/40 Nielsen. Đánh giá A là review thiết kế, B là detector chạy trên 180 file và 15 trang đã đăng nhập; kết quả quét rỗng, mà detector không chấm bố cục, nên rỗng không có nghĩa là sạch.
- **Nhận Job ngay trong wizard (P1):**
  - Job chưa có người phụ trách (`assignee_name` rỗng) thì thẻ "Nhận Job" là hành động chính ở đầu wizard. Các bước chuẩn bị bên dưới không bị chặn.
  - Lệnh nhận và lệnh gán kiểm khoá API cá nhân ngay khi bấm (409 `personal_credential_missing` kèm link "Khoá API của tôi"), rồi yêu cầu pump chạy ngay.
  - `GET /api/lifecycle/jobs/{id}/assignment` trả trạng thái gán đang chờ cho người xem được Job đích: của mình hay người khác, đang chờ khoá API, hay lỗi (chỉ câu chung).
  - Job chỉ có tên phụ trách trên SDP (không khớp tài khoản app) hiện "Job do <tên> phụ trách trên SDP".
  - **Quyết định có chủ ý:** API chưa bắt buộc phải nhận Job trước khi bắt đầu. Chặn ở API sẽ khoá cứng người không xem được lệnh gán, Job nháp và Job chỉ có tên (Gate 1 C-01), nên app chỉ nhắc ở UI.
- **Trạng thái trung thực (P1):**
  - Bảng SLA và widget "Công việc Infra Support" lấy mốc "Đồng bộ lần cuối" từ audit `workload.sync`, tức lần đồng bộ thành công, không dùng thời điểm ticket thay đổi gần nhất.
  - Chưa có lần đồng bộ thành công nào thì hiện "Chưa có dữ liệu từ ServiceDesk Plus", không vẽ bảng. Người có quyền cấu hình thấy link, người chỉ có quyền đồng bộ thấy nút "Đồng bộ ngay".
  - Lần chạy kết thúc gần nhất bị lỗi thì hiện cảnh báo kèm mốc thành công trước đó.
- **Khung Playbook trong wizard (P2):** gập mặc định, chỉ một dòng tóm tắt. Job nháp hoặc đã lên lịch dùng tông trung tính. `aria-live` chỉ đọc câu đếm; nút cao 44px trên điện thoại.
- **"Việc của tôi" không báo hết việc giả (P2):**
  - Có thông báo `jobs:unclaimed` ("Có Job đang chờ nhận", priority 4, loại notice, không vào huy hiệu), hiển thị kiểu thông tin.
  - Khi chỉ còn thông báo loại thông tin, trang ghi "Bạn chưa nhận việc nào" thay cho "Không còn việc nào cần bạn làm".
  - Digest gửi một thư khi hàng đợi từ 0 lên lớn hơn 0 (key biến mất rồi xuất hiện lại là tin mới) – chấp nhận.
- **Wizard tập trung (P3):** core `useFocusLayout` (`core/layout/focus.tsx`) ẩn thanh Công cụ. Rail chỉ tô "Việc của tôi" khi Job là của người đang xem. Thanh Công cụ cuộn ngang trên điện thoại có mép mờ; mã request không xuống dòng.
- **Đề xuất (ngoài phạm vi):**
  - nhận và chuyển việc hàng loạt;
  - System Rail trên header Job;
  - mẫu Playbook "Tiếp nhận request" thành bước Job;
  - tab bar theo vai trò, tên trang trên thanh mobile, nhớ vị trí bước wizard;
  - kiểm technician SDP ngay lúc nhận (hiện chưa có technician thì lệnh gán lỗi với câu chung);
  - kiểm accessibility tự động bằng axe.
- Chỉ thử với dữ liệu giả.

## 76. Đổi chức danh (Thăng chức / Thay đổi chức danh) (28/11/2026)

- **Bối cảnh:** request RTR "Thăng chức" và "Thay đổi chức danh" trước đây hiện "Chưa phân loại" kèm 1 lỗi. Người dùng chọn tách thành loại riêng **"Đổi chức danh"** (`title_change`).
- **Nhận diện:**
  - Từ khoá "thăng chức" và "chức danh" được xét ở **cuối** `classify_change_type`, nên các loại đang chạy giữ nguyên. Ví dụ: "Thay đổi chức danh và cấp trên trực tiếp" vẫn là Thuyên chuyển, "Bổ nhiệm chính thức" vẫn là Thử việc → chính thức.
  - Gán tay ở Cấu hình module (Loại biến động) vẫn được ưu tiên.
  - Mỗi lần đồng bộ, request đã lưu mà chưa có loại được parse lại ngay trong DB, không gọi SDP. Vì vậy các request cũ tự được phân loại lại mà không cần sửa trên SDP.
- **Job `lifecycle.title_change`:**
  - Các bước: kiểm request → tìm user SDP → kế hoạch → cập nhật chức danh AD → license M365 → thiết bị → checklist RTR → đóng request.
  - Khi Microsoft tắt, các bước AD, license và thiết bị được thay bằng bước tay "Cập nhật chức danh trên AD", có bằng chứng và không được bỏ qua.
  - Job dùng lại các bước của Thuyên chuyển với cùng step key, nhưng kế hoạch **chỉ có thuộc tính `title`** lấy từ "Chức danh nội bộ" (người dùng chọn). Không có OU, nhóm AD, manager, department hay BioStar.
  - Bước ghi AD có chốt chặn: kế hoạch đã ghim chứa bất kỳ thay đổi nào khác title thì bước báo lỗi và không ghi.
  - Bước ghi AD đọc title hiện tại trước. Đã đúng thì không ghi; `before_state` giữ title cũ.
- **Chức danh tối đa 128 ký tự** (giới hạn thuộc tính `title` của AD): so sánh dùng chuỗi đầy đủ; dài hơn thì kế hoạch dừng lại, báo rút gọn trên request (không cắt im lặng). Onboard cũng chặn tương tự trước khi tạo tài khoản. Hai request mẫu dài 91 ký tự được ghi đủ.
- **Phân loại lại khi đồng bộ:** chỉ request trong cửa sổ `rtr_lookback_days`, có `stats.requests_reclassified`; lỗi bước này ghi `errors.reparse`, không làm hỏng đối soát SDP.
- **License và thiết bị:**
  - Chỉ đề xuất, theo cấp suy từ **chức danh mới** vì request không có trường Band.
  - Mọi dòng thêm/gỡ license mặc định không chọn; IT tick rồi xác nhận bằng Mã NV.
- **Ghi chú SDP và tóm tắt RTR:** có tiêu đề "Đổi chức danh", không có dòng nhóm AD. Bước đóng request không đòi biên bản.
- **Giao diện:**
  - Nhãn và bộ lọc "Đổi chức danh", nút "Tạo Job đổi chức danh".
  - Panel kế hoạch chỉ hiện chức danh và license.
  - Wizard: bước "Giữ mailbox" chỉ còn ở offboard (sửa luôn lỗi cũ hiện bước này ở Thuyên chuyển).
- **Playbook:** có mẫu "Đổi chức danh" dạng tuyến tính, các bước Job của workflow mới. Muốn khung Playbook hiện trong Job thì phải tạo guide từ mẫu và xuất bản. Khi tắt Microsoft, mẫu rẽ nhánh "Tắt Microsoft" tới bước tay cập nhật chức danh.
- **Chưa xử lý:**
  - Cập nhật chức danh trên SDP: SDP nhập user từ AD qua LDAP.
  - Chức danh bên ngoài (chữ ký, danh thiếp), GRC và chứng chỉ hành nghề.
  - Một người có cùng lúc request Thuyên chuyển và Thăng chức: Job chạy sau ghi đè title.
  - Request chỉ đổi chức danh bên ngoài vẫn ghi chức danh nội bộ vào AD (theo lựa chọn U2).
  - Đổi loại của request sau khi đã có Job (ví dụ sửa gán loại biến động) tạo Job thứ hai theo loại mới – hành vi có sẵn cho mọi loại.
- Microsoft chỉ được thử với fake, chưa chạy trên tenant thật.

## 77. Kho thiết bị theo site (HO SITE) (28/11/2026)

- **Bối cảnh:** SDP quản lý tài sản của 4 site: HO, DC, DR và HN SITE. Người dùng muốn kho IT Office Tools trong app chỉ dùng tài sản của HO SITE, để không gợi ý máy ở HN cho người ngồi ở HO. Site trên SDP sẽ được sửa cho đúng trên ITSM.
- **Quyết định của người dùng:**
  - App chỉ cấp phát cho HO.
  - Lọc **mặc định tắt**, bật sau khi đã sửa site trên SDP.
  - Nhận hàng gán site (mặc định HO SITE).
- **Cấu hình:**
  - Mục mới `LifecycleSettings.stock_sites`, rỗng nghĩa là mọi site, tức hành vi cũ.
  - Ở Cấu hình module, mục "Site của kho" liệt kê các site thấy trong lần đồng bộ gần nhất, kèm số tài sản kho của từng site và số tài sản "chưa có site". Chọn site ở đây để bật lọc; thao tác có audit.
  - So khớp tên site sau `fold` (không phân biệt hoa thường, không dấu) và phải bằng nhau, không khớp một phần.
- **Khi bật lọc:**
  - **Không gợi ý hoặc tính vào kho:** tài sản ở kho mà site khác hoặc chưa có site. Áp cho `build_plan` (cấp phát, chuẩn bị Job, trang Kho, Nhận hàng) và "Chọn từ kho".
  - **API từ chối:**
    - Lưu bản nháp Job: chỉ từ chối tài sản mới thêm. Tài sản đã có vẫn giữ để gỡ được, và được gắn cờ "ngoài phạm vi".
    - Đổi trạng thái hàng loạt và đánh dấu thu hồi: từ chối cả mã tài sản lạ.
  - **Bước chạy trong worker đọc lại site trên SDP:** bước gán tài sản và bước đổi trạng thái. Sai site thì bước báo lỗi "sửa site trên SDP rồi chạy lại" và không ghi gì.
  - **Request ở site khác:** nếu site nhân viên (user SDP, không có thì "Nơi làm việc") khác phạm vi, request hiện "Cấp phát tại site khác – xử lý ngoài app" và không tính vào số thiếu hay cần mua. Site không rõ được coi là trong phạm vi.
  - **Trang Kho:** có dòng "N tài sản ở kho ngoài phạm vi / chưa có site", nêu riêng số đang giữ cho Job, kèm danh sách chỉ đọc để sửa trên SDP.
- **Không lọc:**
  - tài sản đang gán cho người (đối soát, panel nhân viên, thu hồi khi offboard);
  - kiểm kê;
  - đồng bộ (vẫn đọc cả 4 site).
- **Nhận hàng:**
  - Mục mới `WorkloadSettings.receive_site`, mặc định "HO SITE". Tài sản tạo mới mang `site: {"name": …}`.
  - Serial đã có trên SDP thì không sửa site, chỉ báo trong kết quả.
  - Khoá API cá nhân của người nhận cần quyền ghi vào site đó.
- **Chưa kiểm:**
  - Tên site thật trên SDP, và việc list `/assets` có trả trường `site` hay không.
  - SDP thật có nhận trường `site` khi tạo tài sản không.
  - Hiện chỉ thử với fake.
- **Gate 2 (review code):**
  - Chỉ site của **user SDP** mới loại một yêu cầu khỏi kho ("Site khác"). Nếu chỉ có `work_location` (chữ tự do), yêu cầu nhận cảnh báo mềm "chưa xác định site" và vẫn được tính vào thiếu/cần mua, để không loại nhầm nhân viên HO.
  - Yêu cầu "Site khác" đã có tài sản được chọn thì tài sản đó **vẫn được giữ chỗ** và hiện trên thẻ kèm cảnh báo.
  - Việc gán tài sản cho nhân viên site khác chỉ cảnh báo, API không chặn cứng.
  - **Nhận hàng đổi hành vi ngay khi deploy**: tài sản mới được tạo trên SDP với `site` = "Site nhận hàng" (mặc định HO SITE), kể cả khi bộ lọc kho đang tắt. Trường `site` chưa được thử trên SDP thật (chỉ thử với fake). Nếu SDP từ chối thì để trống "Site nhận hàng" trong Cài đặt.
  - Khi bật lọc, id tài sản lạ hoặc ngoài site bị từ chối (`asset_out_of_site`) ở mọi đường ghi (đổi trạng thái, trả về, sửa nháp Job, gán tài sản).
  - Có test cho đường nối nhận hàng → đồng bộ → kế hoạch kho.

## 78. Gộp hai trang đối soát Mã NV (28/11/2026)

- **Bối cảnh:** hai trang "Đối soát theo Mã NV" và "User SDP thiếu Mã NV" (§ trang thiếu Mã NV ở trên) cùng trả lời một câu hỏi: Mã NV đã đúng ở mọi hệ thống chưa. Người dùng muốn gộp thành một mục.
- **Thay đổi:**
  - `/lifecycle/reconciliation` có hai tab: "Theo Mã NV" và "User SDP thiếu Mã NV". Tab được lưu trên URL (`?tab=sdp-missing-ids`); giá trị lạ về tab đầu. Chỉ tab đang mở mới tải dữ liệu.
  - Cả hai tab dùng cùng quyền `lifecycle.reconciliation.view`. API và xuất Excel không đổi.
  - Mục menu "User SDP thiếu Mã NV" (Dữ liệu nguồn) bị bỏ.
  - Đường dẫn cũ `/lifecycle/sdp-missing-ids` chuyển hướng sang tab mới.
- **Playbook:** công cụ của một bước là khoá theo đường dẫn trang. Bước đã có công cụ `lifecycle.sdp-missing-ids` vẫn hiện nút "User SDP thiếu Mã NV" mở đúng tab (alias trong `playbook/Tools.tsx`). Trình soạn không liệt kê alias cho bước mới; chọn "Đối soát theo Mã NV" thay thế.

## 79. Chạy thử Job (dry run) (28/11/2026)

- **Mục tiêu:** Manager/Supervisor chạy thử một Job Onboard / Offboard / Thuyên chuyển / Đổi chức danh với một request RTR thật để kiểm workflow chạy đúng. Chạy thử đọc dữ liệu thật, nhưng **không ghi gì** ra AD, Exchange, Microsoft 365, BioStar hay SDP. Kết quả là báo cáo "sẽ làm gì" theo từng hệ thống.
- **Quyết định người dùng:**
  - U1: đọc thật; mọi lệnh ghi được ghi lại thành "thay đổi giả lập" (effect) mà các bước sau đọc thấy.
  - U2: chỉ Manager và Supervisor, bắt đầu từ trang Request RTR hoặc Playbook.
  - U3: làm đủ 4 loại Job, kể cả mô phỏng đồng bộ giữa hệ thống.
  - U4: bước làm tay do người chạy thử tự làm. App bỏ chờ ngày hiệu lực và tự xác minh checklist. Biên bản chỉ là PDF xem trước, số "DRY RUN".
  - U5: bắt buộc có request RTR. Request đã đóng chỉ bị cảnh báo (bước kiểm tra vẫn qua, bước đóng request ghi "không đổi trạng thái").
- **An toàn (core):**
  - Mỗi lần chạy code của một bước nằm trong một "recorder" của Job (`app.core.connectors.dryrun`, ContextVar, một helper `_call_step` duy nhất trong engine; có test quét source).
  - Khi chạy thử:
    - `open_connection` dùng credential **Read** dùng chung cho mọi mục đích. Credential Write và Khoá API cá nhân không bao giờ được giải mã; thiếu chúng chỉ tạo cảnh báo "Khi chạy thật: …".
    - 7 điểm ghi của connector (SDP `write`/`post_file`, BioStar `send`, Graph `_call` khác GET, AD `_do`/`_member_op`, Exchange `_run` khác `Get-*`) không gọi mạng mà ghi effect.
    - Có lớp chặn thứ hai ở tầng HTTP (chỉ cho các lệnh đọc trong danh sách cho phép) và ở LDAP (`read_only`, thay `add`/`extended`).
    - Connector chưa hỗ trợ chạy thử (SMTP, Teams) bị từ chối.
  - Payload effect được làm sạch: khoá giống mật khẩu/token/secret bị ẩn, bytes chỉ còn kích thước và sha256.
- **Job chạy thử:**
  - `core_job.dry_run` và bảng `core_dry_run_effect` (migration core 0013).
  - Job chạy thử bị **ẩn mặc định** khỏi mọi danh sách, hàng đợi, tìm kiếm, số liệu và digest (listener `do_orm_execute`). Chỉ engine và các endpoint được liệt kê mới mở được; người thiếu quyền `core.workflow.dry_run` nhận 404.
  - Job con tạo trong chạy thử cũng là chạy thử. Riêng Thu hồi mailbox không được tạo, chỉ ghi "Khi chạy thật: tạo Job …, chạy ngày …".
  - Không mở lại được, không Giao/Nhận. Sự kiện và nhật ký kiểm tra có tiền tố "[CHẠY THỬ]".
  - Bước cần chờ thật quá 3 lần thì dừng với "Khi chạy thật sẽ phải chờ: …".
  - Chỉ workflow có `dry_run_supported` mới chạy thử được (4 loại + Thu hồi mailbox).
- **Đọc thấy kết quả của chính lần chạy thử:** mỗi connector áp effect của Job lên kết quả đọc: tài sản vừa gán, request vừa đóng, user BioStar vừa tạo/xoá, tài khoản AD vừa tạo/sửa/chuyển OU, mailbox vừa bật, license vừa gán.
- **Giả định (có nhãn trong báo cáo):** mỗi giả định chỉ xuất hiện khi chính lần chạy thử đã gây ra nó (ví dụ khi đã ghi thay đổi AD tương ứng). Ví dụ:
  - Entra Connect đồng bộ tài khoản mới;
  - SDP nhập người dùng từ AD (không thêm nếu SDP đã có user cùng Mã NV);
  - khoá AD → khoá Entra;
  - chuyển vào Ban_Users → Entra xoá user;
  - mailbox sẵn sàng ngay sau khi gán license;
  - đăng ký thẻ/vân tay tại thiết bị BioStar;
  - biên bản được lập, chốt số và ký ("Khi chạy thử"), request đã đóng thì không đổi trạng thái.

  OU đích được đọc trước. OU không tồn tại thì bước thất bại như khi chạy thật.
- **Không mô phỏng:** số license còn lại (đọc thật), phạm vi đồng bộ của Entra Connect, quyền đọc khác nhau giữa khoá dùng chung và khoá cá nhân (báo cáo ghi rõ).
- **Giao diện:**
  - Nút "Chạy thử" trên trang Request RTR, và "Chạy thử với một request" trên Playbook (qua URL).
  - Banner "CHẠY THỬ" trên trang Job.
  - Trang "Các lần chạy thử": danh sách (mặc định chỉ lần đang mở, tối đa 50 dòng, có thông báo khi bị cắt), huỷ lần còn mở.
  - Nút "Chạy thử" chỉ hiện với người có quyền chạy thử, chạy Job (`lifecycle.job.execute`) và xem mọi Job (`lifecycle.job.view_all`); Playbook cần thêm `lifecycle.reconciliation.view`.
  - Trang báo cáo: các bước, thay đổi theo từng hệ thống với nhãn Ghi / Giả định / Cảnh báo, xuất Excel.
  - "Xem trước biên bản (PDF)", không tạo bản ghi biên bản; báo cáo có một dòng giả định cho biên bản.
- **Triển khai:**
  - Tính năng **tắt mặc định** ("Cho phép chạy thử" trong Cấu hình module). Chỉ bật sau khi mọi máy chủ (api, worker) đã chạy phiên bản này, vì worker bản cũ không biết cờ chạy thử và sẽ chạy Job như thật.
  - Trước khi hạ phiên bản: tắt "Cho phép chạy thử", huỷ mọi lần còn mở ở trang "Các lần chạy thử", rồi mới hạ. Hạ phiên bản **bắt buộc** chạy `alembic downgrade` về 0013 (nhánh core): nó xoá Job chạy thử trước khi bỏ cột; không làm bước này thì Job chạy thử hiện như Job thật ở bản cũ.
  - Kiểm tra trước khi tạo: mọi hệ thống Job dùng phải có kết nối bật và credential Read; Exchange và BioStar thường chưa có, cần thêm.
- **Kết quả gửi:** "Đã gửi một phần" khi máy chủ từ chối một số địa chỉ (xem danh sách bị từ chối, sửa cấu hình nhóm rồi chuyển tiếp bản CC bằng tay cho người còn thiếu); máy chủ từ chối mọi người nhận chính → "Gửi lỗi", gửi lại được. Thư báo lỗi (NDR) đến sau về hộp thư của tài khoản SMTP, không về người gửi (Reply-To không đổi địa chỉ trả về). Panel Nhóm chấm công lưu riêng: nếu người khác vừa đổi danh sách nhóm, app báo "Cấu hình nhóm vừa được người khác thay đổi – tải lại" thay vì ghi đè.
- **Giới hạn / Deferred:** không có TTL dọn Job chạy thử (huỷ thủ công); đọc bằng khoá Read dùng chung; phần Microsoft chỉ được thử với hệ thống giả, chưa chạy với tenant thật.

## 80. Nhóm chấm công và email báo cáo hằng kỳ (30/11/2026)

- **Mục tiêu:** định nghĩa nhóm trên app (gom các nhóm BioStar), mỗi kỳ chấm công xuất mỗi nhóm một file Excel và soạn email gửi người nhận của nhóm. Mockup đã duyệt: Cấu hình – Nhóm chấm công, Báo cáo chấm công – tab "Theo nhóm", Soạn email.
- **Quyết định người dùng:**
  - U1: gửi bằng cả hai cách – tải `.eml` (mở bằng Outlook trên Windows, `X-Unsent: 1`) hoặc gửi qua SMTP.
  - U2: Excel giữ đúng các cột của báo cáo chấm công hiện có.
  - U3/U5/U7: soạn tay bất cứ lúc nào, hoặc app tự soạn **nháp** sau 08:00 ngày 26 (công tắc "Tự soạn"); app không tự gửi.
  - U4: kỳ = 26 tháng trước → 25 tháng này; nhãn kỳ theo tháng kết thúc ("11/2026" = 26/10–25/11).
  - U8: To/CC chỉ đặt ở cấu hình nhóm; người gửi không sửa được. U9: user ID các BioStar khác tiền tố, khớp theo 5 số cuối. U10: Reply-To = người bấm gửi, người gửi được CC.
  - U6/U11: trang Cấu hình module chia 6 tab (Chung · ServiceDesk Plus · BioStar · Microsoft · Thiết bị · Biên bản & email HR), tab trên URL, một thanh Lưu chung có dấu "có thay đổi chưa lưu"; thanh Lưu không còn bị thanh tab dưới che trên điện thoại.
- **Cấu hình** (tab BioStar, panel "Nhóm chấm công", lưu riêng – key settings `attendance`, có audit): nhóm (tên, nhóm BioStar, To, CC; một nhóm BioStar chỉ thuộc một nhóm), kết nối SMTP, mẫu tiêu đề/nội dung (Jinja sandbox, biến sai bị từ chối khi lưu), công tắc tự soạn. Xoá nhóm huỷ các nháp chưa gửi của nhóm. Quyền mới `lifecycle.attendance.send` (Manager, Supervisor) để soạn và gửi.
- **Thành viên** lấy từ lần đồng bộ gần nhất mà mọi BioStar đều đọc được (còn dữ liệu), theo nhóm BioStar tại thời điểm soạn (ghi trong sheet Ghi chú); người đã khoá/nghỉ giữa kỳ vẫn được tính. Hai Mã NV trùng 5 số cuối, hoặc khớp chéo nguồn khác tên, **không bị gộp lượt quẹt** – liệt kê ở Ghi chú và cảnh báo (áp dụng cả báo cáo theo danh sách Mã NV, header `X-Collisions`). Dữ liệu BioStar bị cắt ở giới hạn đọc được báo lỗi thay vì im lặng.
- **Bản nháp** (`lifecycle_attendance_draft`, migration lifecycle 0012): một nháp mỗi nhóm mỗi kỳ, khoá từng nhóm khi soạn; soạn lại không ghi đè nháp đang gửi/đã gửi, nháp đã tải `.eml` cần xác nhận. Trạng thái: nháp · đang gửi · đã gửi · gửi lỗi · không rõ · đã huỷ · lỗi soạn. Tải Excel từng nhóm hoặc zip, có audit.
- **Gửi qua SMTP:** khoá rồi đánh dấu "đang gửi" trước khi gửi (không gửi lặp); To/CC đọc từ cấu hình lúc gửi; người gửi cần email hợp lệ; từ chối một phần → "Gửi được N/M"; không rõ kết quả → "Không rõ" (kiểm bản CC trong Hộp thư đến rồi "Đánh dấu đã gửi", hoặc gửi lại sau khi xác nhận). "Đang gửi" quá 10 phút chuyển "Không rõ" (khi có người mở trang hoặc ở lượt tác vụ hằng giờ).
- **Tự soạn:** tác vụ mỗi giờ; kỳ cần soạn là kỳ đã kết thúc gần nhất (từ 08:00 ngày 26), tự chạy bù khi worker tắt; không hồi sinh nháp đã huỷ; nhóm lỗi thử lại tối đa 3 lần; BioStar sập hơn ~3 giờ sau 08:00 ngày 26 → nhóm "lỗi soạn", cần soạn tay. "Việc tiếp theo": một mục mỗi kỳ ("N nhóm chờ gửi, M nhóm lỗi soạn"), không có tên người.
- **Trước khi bật "Tự soạn":** soạn tay một kỳ cho mọi nhóm rồi đọc cột "Cảnh báo" (người trùng 5 số cuối, đọc BioStar thiếu) và sheet Ghi chú; đo thời gian xuất của nhóm lớn nhất trên BioStar thật (tác vụ giới hạn 30 phút/lượt); thử một file `.eml` trên máy sẽ dùng (Outlook cho Windows); thử gửi SMTP với relay thật tới một địa chỉ sai để biết relay từ chối ngay hay nhận rồi trả thư báo lỗi (NDR) sau.
- **Giới hạn / Deferred:** file Excel cũ của bản soạn lại không bị xoá khỏi storage; thành viên theo nhóm tại thời điểm soạn (không theo lịch sử đổi nhóm); chưa thử với SMTP/Outlook/BioStar thật.

## 81. Dọn dẹp nợ kỹ thuật (30/11/2026)

- **Storage có xoá:** `core.storage.service.delete_file` xoá dòng `core_file` trong savepoint (file còn bị khoá ngoại giữ → trả None, "đang dùng", không làm hỏng transaction); `delete_blobs` xoá bytes **sau** commit, lỗi hệ thống file chỉ ghi log. Hợp đồng: caller tự chịu trách nhiệm với tham chiếu **không có** khoá ngoại (nháp chấm công, logo, JSON). Dùng ở: dọn file báo giá (workload) và soạn lại nháp chấm công (xoá file cũ – **giữ lại** khi nháp đã tải `.eml` hoặc đã gửi mà CC đã nhận; tải Excel/zip không tính là "đã gửi ra ngoài").
- **Chọn kết nối dùng chung:** `core.connections.service.select_profile` – một chỗ cho `open_connection`, pre-flight chạy thử và chọn SDP khi nhận hàng; hành vi y nguyên.
- **Tự dọn Job chạy thử** (tác vụ core hằng ngày `core.dry_run_cleanup`, người dùng duyệt 14/30 ngày): chạy thử bỏ dở > 14 ngày tự huỷ; đã kết thúc > 30 ngày bị xoá cùng báo cáo và file bằng chứng. Mọi câu lệnh chỉ chọn `dry_run = true`; Job thật không bao giờ bị đụng. Nhật ký: `workflow.dry_run_delete` cho từng lô xoá, `workflow.dry_run_cleanup` khi có lần huỷ. Trang "Các lần chạy thử" ghi chính sách.
- **Đề xuất mua bấm đúp:** khoá `pg_advisory_xact_lock` theo request (tham số bind) – hai lần bấm cùng lúc chỉ tạo một đề xuất.
- **Giao diện:** hai cột tab BioStar cân chiều cao; tab "Theo nhóm" giữ nút cùng hàng; test cảnh báo trùng 5 số cuối.
- **Test phụ thuộc thứ tự:** đo bằng chạy từng file riêng (0 lỗi) và đảo thứ tự file (14 lỗi). Đã sửa 2; **còn 12 (Deferred)** – do kết nối/cấu hình toàn cục mà file khác để lại (`test_lifecycle_api` 6, chấm công 4, `test_documents` 1, `test_auth_rbac` 1). Sửa dứt điểm cần fixture kết nối riêng cho từng file. CI chạy thứ tự mặc định nên vẫn xanh.
- **Vẫn Deferred (cần số liệu production / quyết định):** hiệu năng (khoá Job khi đồng bộ, giới hạn 1000 dòng `?open=`, tính lại `fold`), các giới hạn đặt cứng (số request / lượt tìm SDP mỗi lần đồng bộ, mã NV 6 chữ số, kiểm DN lỏng), các câu hỏi chủ sản phẩm (onboard huỷ còn BioStar/tài sản, tái cấp mã NV, `id_key` đệm số 0, thuyên chuyển kèm thăng chức).

## 82. Nhóm chấm công theo cây nhóm BioStar (01/12/2026)

- **Bối cảnh:** nhóm user BioStar phân cấp (All Users › FL-02 › AE-BROKER, CS, MAN…; FL-05 › ACCOUNTING, HR, IT…). Trước đây app chỉ đọc tên nhóm lá của user nên chọn "FL-05" không gồm nhóm con.
- **Đồng bộ:** mỗi nguồn BioStar đọc thêm `/api/user_groups` và lưu cây (snapshot `biostar_group`); user lưu thêm mã nhóm. Đọc cây lỗi (hoặc `total` khác số dòng trả về) chỉ ghi lỗi `groups:<nguồn>` – **không** ảnh hưởng đối soát BioStar.
- **Thành viên:** chọn một nhóm cha gồm mọi nhóm con cháu; mỗi người thuộc đúng **một** Nhóm chấm công – nếu hai nhóm chồng nhau (cha ở nhóm A, con ở nhóm B), nhóm được chọn **sâu hơn** thắng và panel cảnh báo. Lưu cấu hình chặn chồng lấn **mới** và chặn chọn nhóm gốc mới (gốc = mọi người); cấu hình cũ vẫn sửa được.
- **Cách lưu lựa chọn:** chọn mới lưu đường dẫn tuyệt đối từ cấp 1 (`/ FL-05 / MAN`, `/ IT`) để phân biệt nhóm trùng tên ở các nhánh; mục cũ lưu tên trần vẫn hiểu là "mọi nhóm có tên đó". Nhóm không còn trên BioStar hiện cảnh báo trên thẻ.
- **Khi không có cây:** chấm công dùng lần đồng bộ gần nhất có cây đọc đủ; nếu không còn lần nào có cây → khớp tên nhóm lá như cũ, kèm cảnh báo trên panel, bản nháp và file xuất ("Không đọc được cây nhóm BioStar – nhóm cha chỉ gồm người nằm trực tiếp trong nhóm"). Người thiếu mã nhóm mà tên nhóm lá trùng ở nhiều nhánh → "chưa phân nhóm" (panel đếm số này).
- **Giao diện:** hộp thoại nhóm chấm công chọn nhóm BioStar trên cây (mở/thu nhánh, tìm nhanh, số người gồm nhóm con); chọn cha → nhóm con hiện "đã gồm trong …"; nhóm thuộc nhóm chấm công khác bị khoá; "chưa phân nhóm" theo đường dẫn, kèm số người thuộc nhóm loại trừ.
- **Trước khi dựa vào cây:** IT gọi thử (chỉ đọc) `GET /api/user_groups` trên BioStar thật, so `total` với số dòng – nếu BioStar phân trang danh sách này thì mọi lần đồng bộ sẽ báo lỗi cây. Đồng bộ lại một lần sau khi cập nhật phiên bản để có cây.
- **Giới hạn / Deferred:** "Nhóm loại trừ khỏi đối soát" vẫn khớp tên nhóm lá (nhóm con của 0.NGHIVIEC, nếu có, chưa bị loại trừ); tên nhóm BioStar chứa " / " không chọn theo đường dẫn được; người có mặt ở hai nguồn BioStar tính theo nhóm của bản ghi được giữ khi gộp; chỉ thử với dữ liệu BioStar giả.

## 83. Cấu hình SMTP dùng chung (01/12/2026)

- **Bối cảnh:** trước đây thư tóm tắt "Việc tiếp theo" và email chấm công mỗi nơi chọn một kết nối SMTP riêng. Nay có một trang **Hệ thống › Cấu hình SMTP** (`/settings/smtp`, quyền `core.connections.manage`), làm theo mẫu dự án firewall-api-mgmt nhưng giữ quy ước infra-ops. Trang gồm: máy chủ, cổng, bảo mật (STARTTLS / SSL / không mã hoá), kiểm tra chứng chỉ TLS, tài khoản, mật khẩu, địa chỉ và tên người gửi, nút Lưu, Kiểm tra kết nối và Gửi thư thử.
- **Lưu ở đâu:** không có bảng hay setting mới. Trang SMTP là một mặt khác của **kết nối SMTP dùng chung**, tức kết nối loại SMTP môi trường prod được tạo sớm nhất (bật hay tắt), sắp theo thời điểm tạo rồi id. Mật khẩu là credential Write của kết nối đó, mã hoá như mọi kết nối và không bao giờ trả về (API chỉ báo `has_password`). Chưa có kết nối thì lần Lưu đầu tạo kết nối "SMTP". Có nhiều kết nối SMTP thì trang cảnh báo tên các kết nối không được dùng; kết nối dùng chung bị tắt hoặc không ở prod cũng có cảnh báo kèm link.
- **Giữ mật khẩu an toàn:**
  - Mật khẩu bỏ trống nghĩa là giữ mật khẩu cũ.
  - Đổi máy chủ, cổng, bảo mật hay "Kiểm tra chứng chỉ TLS" (cả khi bật lại) xoá **mọi** credential của kết nối, Read lẫn Write, để mật khẩu cũ không bao giờ được gửi tới đích mới. Có nhập mật khẩu mới thì chỉ Write được tạo lại.
  - Đổi tài khoản không kèm mật khẩu và "Xoá mật khẩu đã lưu" cũng xoá cả Read (thừa nhưng an toàn).
  - Máy chủ được lưu chữ thường; khác chữ hoa/thường không bị coi là đổi đích.
  - Mỗi lần đổi credential đều có audit, không chứa secret. PUT kiểm `version` (xung đột trả `stale_version`).
  - Không giải mã được mật khẩu (đổi master key): trang vẫn mở, gửi thư báo `decrypt_failed`; relay ẩn danh lưu lại được ngay, có tài khoản thì nhập lại mật khẩu.
- **Kiểm tra kết nối:** chạy từng bước (kết nối → EHLO → STARTTLS → đăng nhập → NOOP) với giá trị **đang nhập**, không lưu và không gửi thư. Mật khẩu đã lưu chỉ được dùng khi máy chủ, cổng, bảo mật và tài khoản trùng với cấu hình đã lưu và không tắt kiểm tra chứng chỉ; ngược lại trang yêu cầu nhập lại mật khẩu mà không kết nối. Chỉ hiện mã lỗi ổn định, không hiện nguyên văn máy chủ trả về. Mọi lần kiểm tra và gửi thử đều có audit.
- **Thư:** From hiển thị tên người gửi; mọi thư có Date và Message-ID. `Auto-Submitted: auto-generated` chỉ gắn cho thư tóm tắt và thư thử, không gắn cho email chấm công (thư người gửi người, chờ trả lời).
- **Thay đổi hành vi khi nâng cấp:** chế độ **SSL** trước đây không kiểm chứng chỉ, nay có kiểm (mặc định bật). Máy chủ SSL dùng chứng chỉ tự ký nội bộ phải bỏ tick "Kiểm tra chứng chỉ TLS" rồi nhập lại mật khẩu, nếu không thư báo lỗi TLS. Ô chọn SMTP ở Thông báo và Nhóm chấm công đã bỏ; giá trị cũ vẫn đọc được nhưng không còn dùng. Hai trang hiện "Gửi thư qua cấu hình SMTP dùng chung" và cảnh báo khi chưa cấu hình.
- **Giới hạn / Deferred:** hai quản trị cùng tạo kết nối SMTP đầu tiên một lúc có thể sinh hai kết nối (trang cảnh báo kết nối thừa). Nút Kiểm tra ở trang Kết nối hệ thống vẫn mặc định thử credential Read. Chỉ thử với smtplib giả, chưa chạy với máy chủ SMTP thật.

## 84. Kiểm kê: xoá kỳ mở nhầm, gắn user SDP cho tài sản ngoài sổ (02/12/2026)

- **Xoá kỳ kiểm kê:**
  - Chỉ Administrator xoá được (quyền mới `lifecycle.stocktake.delete`, không vai trò nào có sẵn).
  - Chỉ xoá kỳ **chưa đóng và chưa có biên bản**, kể cả kỳ đang xử lý chênh lệch. Nút "Xoá kỳ" trên trang chi tiết mở hộp thoại; phải gõ lại đúng tên kỳ (so sánh bỏ khoảng trắng đầu cuối, chuẩn hoá Unicode) và server kiểm lại.
  - Xoá kèm khu, kết quả kiểm, tài sản ngoài sổ và các dòng sổ TSCĐ đã nhập (file sổ vốn không được lưu, chỉ có tên và sha256). Không khôi phục được.
  - Nhật ký kiểm tra giữ bản ghi `lifecycle.stocktake_deleted`: tên, ngày chốt, trạng thái, người mở, số tài sản theo kết quả kiểm, sổ đã nhập.
- **Tài sản ngoài sổ gắn user SDP:**
  - Hộp thoại "Thêm tài sản ngoài sổ SDP" có ô tuỳ chọn "Người dùng (user SDP)": tìm theo tên, mã NV hoặc phòng ban (không theo email, không trả email), tối đa 20 người, sắp theo tên. Server tra lại user theo id (không tin tên trình duyệt gửi) và lưu tên, mã NV (chuỗi, giữ số 0), phòng ban.
  - Máy hiện dưới tên người đó, vẫn có nhãn "Ngoài sổ SDP"; Excel ghi người dùng. Trong file đối chiếu, "nơi đặt" của tài sản ngoài sổ là khu nơi tìm thấy, không phải phòng ban của người dùng.
  - Người kiểm chỉ tìm được khi kỳ còn mở và mình được giao ít nhất một khu (trừ người có quyền xem toàn bộ kỳ).
- **Nguồn user:** lần đồng bộ gần nhất có đọc được danh sách user SDP. Nếu hai lần đồng bộ liên tiếp không đọc được user, snapshot cũ bị dọn và ô tìm báo "Chưa có dữ liệu user SDP" tới lần đồng bộ tốt kế tiếp; tài sản ngoài sổ vẫn thêm được không gắn người.
- **Deferred:**
  - Sửa người dùng của tài sản ngoài sổ đã thêm (hiện phải xoá rồi thêm lại).
  - Tự xếp khu theo người dùng khi thêm không chọn khu.
  - Hộp thoại xoá hiện số đã kiểm.

## 85. Ma trận loại cấp phát và đối soát cấp phát với Finance (02/12/2026)

- **Trang mới** Công cụ › Thiết bị & biên bản › **Ma trận loại cấp phát** (`/lifecycle/grants`) cho IT Helpdesk và Finance, gồm 3 tab.
  - **Ma trận:** 6 loại cấp phát:
    - Onboarding;
    - Điều chuyển;
    - Bổ sung (Adhoc);
    - Thay thế;
    - Tận dụng (Utilization);
    - Ngoại lệ (Exception).

    Mỗi loại có người nhận, người yêu cầu, phạm vi, căn cứ, các cấp phê duyệt với điều kiện nâng cấp, nguồn thiết bị, tác động sổ TSCĐ và bằng chứng bắt buộc. Có 3 góc nhìn: Tất cả / IT Helpdesk / Finance. Manager sửa ma trận trong app (setting `grant_policy`, có audit). Mã mục phê duyệt và bằng chứng giữ nguyên khi đổi nhãn.
  - **Phân loại nhanh:** 5 câu Có/Không → loại, người duyệt và checklist bằng chứng (sao chép được).
  - **Đối soát:** mọi lần bàn giao / thu hồi trong kỳ (tháng theo giờ Việt Nam). Mỗi dòng có loại, trạng thái phê duyệt và bằng chứng, sổ TSCĐ, và đã đối soát chưa. Có Excel cho FAD.
- **So với bản nháp của người dùng:**
  - Tách người nhận khỏi người yêu cầu.
  - Tách Điều chuyển khỏi Onboarding, và Thay thế khỏi Bổ sung, vì sổ TSCĐ và bằng chứng của chúng khác nhau.
  - Giám đốc IT chỉ duyệt khi phải mua mới hoặc vượt ngưỡng.
  - Ngoại lệ: IT đánh giá trước Giám đốc điều hành và có thời hạn xem lại.
  - Thêm cột Nguồn và Sổ TSCĐ.
  - Thiết bị cụ thể theo cấp bậc vẫn ở Ma trận cấp phát thiết bị (§60).
- **Quyền:**

  | Quyền | Mặc định | Dùng để |
  |---|---|---|
  | `lifecycle.grant.view` | Manager, Supervisor, Operator, Viewer | Xem cả 3 tab |
  | `lifecycle.grant.manage` | Manager | Sửa ma trận |
  | `lifecycle.grant.classify` | Manager, Supervisor, Operator | Phân loại, xác nhận phê duyệt / bằng chứng |
  | `lifecycle.grant.reconcile` | Manager | Đã đối soát |

  `reconcile` không cấp cho Viewer vì người đăng nhập SSO lần đầu tự nhận Viewer. Admin gán quyền này cho role của Finance ở Người dùng & quyền. Số Job và số biên bản chỉ hiện với người có `lifecycle.job.view_all`.
- **Sổ bàn giao** (bảng `lifecycle_asset_movement`) ghi từ khi cập nhật phiên bản, không có lịch sử trước đó.
  - **Nguồn ghi:**
    - Bước "Gán tài sản" (Onboard → loại Onboarding) và "Thu hồi tài sản" (Offboard) của Job, kể cả tài sản đã gán sẵn trên SDP. Job chạy thử không ghi.
    - Đồng bộ SDP khi người giữ của một máy đổi ngoài Job: chỉ so máy có ở cả hai lần đọc; A→B ghi thu hồi A + bàn giao B.
  - **Chống trùng:** khoá theo máy. Dòng mới nhất cùng hướng và cùng người thì không ghi lại. Job gặp dòng do đồng bộ ghi thì cập nhật dòng đó (trừ dòng đã đối soát).
  - **Mốc so sánh** là lần đồng bộ gần nhất đã ghi sổ xong, và luôn được giữ khi dọn snapshot.
  - **Thời điểm** là giờ cập nhật trên SDP nếu nằm sau mốc so sánh, ngược lại là lúc phát hiện.
  - **Chốt an toàn:** hơn 20 máy và hơn 30% số máy đổi người trong một lần đồng bộ (sau khi trừ thay đổi đã có trong sổ) thì không ghi và báo lỗi ở trang Đồng bộ và Đối soát. Lần sau so lại với mốc cũ. Khi thay đổi là thật, IT kiểm tra SDP rồi bấm "Đồng bộ ngay" (chạy tay) để ghi.
  - **Lỗi ghi sổ** không làm hỏng bước Job hay lần đồng bộ: lỗi chỉ ghi log, trang Đồng bộ hiện "Sổ bàn giao: lỗi ghi sổ".
- **Trạng thái dòng:** đủ khi mọi mục phê duyệt và bằng chứng của loại được xác nhận.
  - Mục tự động đạt khi app thấy được: Job tạo từ request (RTR / quyết định), hoặc biên bản bàn giao / thu hồi **đã ký** cùng mã NV có chứa máy đó và ký sau lần ngược chiều gần nhất của máy.
  - IT có thể xác nhận tay mọi mục. Xác nhận tay mục tự động bắt buộc ghi chú.
  - Đổi loại xoá các mục đã xác nhận: hỏi lại trước, audit giữ bản cũ.
  - Dòng thu hồi chỉ cần biên bản thu hồi đã ký.
- **Đối soát (Finance):**
  - Chọn nhiều dòng rồi "Đánh dấu đã đối soát". Dòng còn thiếu chỉ đối soát được khi có ghi chú.
  - App lưu ảnh chụp lúc đối soát (loại, từng mục, biên bản, sổ TSCĐ). Danh sách và Excel của dòng đã đối soát luôn đọc ảnh chụp này, nên sửa ma trận hay huỷ biên bản sau đó không đổi kỳ đã chốt.
  - Muốn sửa phải "Bỏ đối soát" (ghi chú bắt buộc, có audit).
  - Trang cảnh báo khi có dòng mới sau lần đối soát gần nhất của kỳ.
  - "Việc tiếp theo" nhắc IT khi có lần cấp chưa phân loại trong tháng này và tháng trước.
- **Giới hạn / Deferred:**
  - Không đọc phê duyệt trên SDP; IT xác nhận tay kèm số ticket.
  - Máy mới xuất hiện / biến mất trên SDP chưa vào sổ.
  - Thay thế ghi thành hai dòng rời (thu hồi + bàn giao), chưa ghép cặp.
  - Biên bản ký cho lần cấp lại có thể thoả cả dòng cũ chưa đối soát cùng người.
  - Mã mục đã xoá có thể được dùng lại khi thêm mục cùng tên.
  - Snapshot của lần đồng bộ làm mốc được giữ đủ mọi hệ thống.
  - Ngưỡng 20 / 30% và giờ cập nhật SDP khi đổi người dùng mới chỉ thử với dữ liệu giả, chưa thử với SDP thật.

## 86. Ma trận cấp phát tài sản theo tình huống A–B–C, cấu hình được (02/12/2026)

- **Thay 6 loại của §85** bằng ma trận theo yêu cầu người dùng. Bỏ Điều chuyển, Thay thế…; dòng sổ của các trường hợp đó IT phân loại vào tình huống phù hợp, hoặc thêm tình huống mới.
- **Danh mục thiết bị:** đồng bộ hợp nhất với các cột của **Ma trận cấp phát thiết bị** (Cấu hình module), không có danh sách riêng. Ma trận mẫu có 9 cột, gồm cả Headset. Ma trận cấp phát chỉ đánh dấu cột nào là "giá trị lớn" (mặc định PC, Laptop), còn lại là "thông thường". "Trong chuẩn / ngoài chuẩn" tham chiếu tiêu chuẩn cấp bậc của ma trận đó. Đổi tên cột ở Cấu hình module thì trang cảnh báo nhãn giá trị lớn không còn khớp.
- **Tình huống mặc định:**

  | Mã | Tình huống | Điều kiện | Phê duyệt |
  |---|---|---|---|
  | A1 | Onboard, còn tồn kho | | Không cần phê duyệt mua sắm |
  | A2 | Onboard, hết kho | | Head of IT |
  | B1 | Adhoc trong chuẩn | Thiết bị giá trị lớn | Function Head → Head of IT |
  | B2 | Adhoc trong chuẩn | Nhóm thông thường | Line Manager hoặc Function Head → Head of IT |
  | C1 | Exception ngoài chuẩn | Thiết bị giá trị lớn | MD → Head of IT |
  | C2 | Exception ngoài chuẩn | Nhóm thông thường | Function Head → Head of IT |
  | C3 | Tận dụng laptop cũ | User chưa đạt chuẩn laptop | Function Head → Head of IT (cập nhật 03/12/2026) |

  - **Tối đa 2 cấp duyệt** mỗi tình huống (chặn ở API và màn Sửa ma trận). FAD không phải cấp duyệt: "FAD rà soát ngân sách, xác nhận thanh toán" là một bước quy trình của A2, B và C.
  - A2 cụ thể: IT Helpdesk đăng ký PO, gom PO tổng trình Head of IT duyệt, FAD rà soát ngân sách / xác nhận thanh toán, nhận hàng NCC, nhập kho SDP, cấp phát, ký biên bản.
  - B và C: nếu người yêu cầu là Function Head hoặc MD thì tự phê duyệt; IT xác nhận mục duyệt kèm ghi chú (app không biết chức danh người yêu cầu).
  - C3: laptop cũ không còn đạt chuẩn Man trở lên, không nâng cấp cấu hình.
- **Cấu hình được theo thực tế vận hành** (setting `grant_policy`, quyền `lifecycle.grant.manage`):
  - Ngữ cảnh A/B/C, câu hỏi điều kiện ("Có/Không"; câu "thiết bị giá trị lớn" tự trả lời theo loại thiết bị) và tình huống (mã hiển thị, ngữ cảnh, điều kiện, phê duyệt theo thứ tự, ghi chú tự phê duyệt, các bước quy trình, bằng chứng, nguồn, sổ TSCĐ…).
  - Một yêu cầu thuộc tình huống **đầu tiên** khớp mọi điều kiện (thứ tự trong danh sách); tình huống không có điều kiện chỉ gán tay.
  - Editor cảnh báo tình huống bị che (một tình huống đứng trước luôn khớp trước), chặn mã trùng, hỏi lại khi xoá tình huống đã lưu. Sau khi lưu, app báo số dòng chưa đối soát đang dùng tình huống vừa xoá.
  - Tình huống `a1_stock` là tình huống Job onboard tự gán; xoá nó thì dòng do Job ghi thành chưa phân loại. A2 nhận hàng làm hàng In Store trên SDP; app chỉ thấy hàng In Store, nên IT đổi A1 → A2 khi máy vừa mua.
- **Trang Ma trận cấp phát tài sản:**
  - Danh mục thiết bị.
  - **Sơ đồ phân loại đồ hoạ** dựng từ dữ liệu: mỗi ngữ cảnh A/B/C là một làn (thẻ đầu làn ghi khi nào áp dụng; điều kiện chung của làn không lặp lại), trong làn chỉ còn câu hỏi phân biệt tình huống (đánh số ①②) và thẻ tình huống cùng một hàng đáy. Rê chuột / focus một làn làm nổi làn đó và mờ các làn khác; làn của tình huống đang chọn luôn nổi (tắt chuyển động khi hệ điều hành bật giảm chuyển động). Bấm thẻ để xem quy trình dạng bước, phê duyệt, bằng chứng.
  - Phân loại nhanh hỏi tuần tự. Câu giá trị lớn chọn được thiết bị để tự trả lời.
- **Đối soát:**
  - Loại chọn theo nhóm A/B/C.
  - Mỗi dòng hiện nhóm thiết bị: Giá trị lớn / Thông thường / Chưa xác định nhóm, khi loại SDP không khớp cột nào; app không tự coi là thông thường.
  - Cờ "Lệch nhóm thiết bị" khi tình huống trái với thiết bị (không chặn).
  - Ảnh chụp đối soát lưu thêm mã tình huống, nhóm thiết bị và cờ lệch.
  - Khoá tình huống không còn trong ma trận không bao giờ tính "đủ": phải phân loại lại; khi đối soát / bỏ đối soát thì về chưa phân loại.
- **Chuyển đổi dữ liệu** (migration lifecycle 0014):
  - Dòng chưa đối soát: Onboarding → A1 (giữ xác nhận). Các loại cũ khác → chưa phân loại, xoá xác nhận.
  - Dòng đã đối soát giữ khoá cũ và ảnh chụp. Bỏ đối soát dòng Onboarding cũ thì sang A1, giữ xác nhận.
  - Downgrade map ngược (A → Onboarding, B → Bổ sung, C1/C2 → Ngoại lệ, C3 → Tận dụng) và không khôi phục xác nhận đã xoá.
  - Ma trận §85 đã chỉnh tay được thay bằng mặc định mới.
- **Giới hạn:**
  - Chưa tự nhận A2 từ luồng nhận hàng.
  - "Trong chuẩn" do IT trả lời; app chưa tự tính từ số thiết bị đang giữ.
  - Chưa thử với SDP thật.

## 87. Ma trận cấp phát: chữ rõ hơn, bảng ma trận, phân biệt Adhoc / Exception, xem ma trận phân cấp (03/12/2026)

- **Chữ:**
  - "Tự nhận theo loại thiết bị" → **"Phân loại thiết bị"**.
  - Ghi chú tự phê duyệt: "Người yêu cầu là Function Head hoặc **cấp MD trở lên**" và "Người yêu cầu là **cấp MD trở lên**".
  - B1 = "Bổ sung thiết bị giá trị lớn (**gồm thay thế theo Green Policy**)".
  - Exception = các trường hợp nằm ngoài tiêu chuẩn cấp phát.
- **"Áp dụng khi":** mỗi tình huống có thêm mô tả ngắn (`summary`, sửa được trong editor). Danh sách dưới đầu mỗi làn giải thích A1/A2, B1/B2, C1/C2/C3. Khối chi tiết bỏ dòng "Điều kiện: Có/Không…" (tối nghĩa), thay bằng "Áp dụng khi".
- **Khối "Phân biệt Adhoc và Exception"** vẽ phía trên hai làn B và C. Câu hỏi: "Thiết bị yêu cầu vẫn nằm trong tiêu chuẩn cấp phát của cấp bậc nhưng user chưa được cấp?" → Có: B Adhoc · Không: C Exception. Khối dựng tự động khi hai làn cạnh nhau chỉ khác nhau ở câu trả lời của một câu hỏi.
- **Bảng ma trận dòng × cột:**
  - Dòng: tình huống, nhóm theo ngữ cảnh.
  - Cột: Áp dụng khi; từng câu hỏi (Có / Không / – không xét); phê duyệt cấp 1, cấp 2; số bước; bằng chứng.
  - Bấm mã ở bảng sẽ chọn tình huống trên sơ đồ.
- **Ma trận phân cấp nhân viên (chỉ xem):**
  - Mở từ khối phân biệt Adhoc / Exception hoặc nút ở "Danh mục thiết bị".
  - Bảng cấp bậc × thiết bị: số lượng, cấu hình tham chiếu, "Chỉ máy cũ"; cột giá trị lớn có nhãn.
  - API `GET /grants/policy` trả `level_matrix`, cùng quyền xem, không có license / phần mềm.
  - Sửa vẫn ở Cấu hình module (link chỉ hiện với người có quyền).
- **Test:** cố định "hôm nay" trong các test kế hoạch cấp phát / kho (`test_lifecycle_api`, `test_stock_sites`). Dữ liệu mẫu có RTR ngày 02/11/2026; cửa sổ 30 ngày làm test lỗi từ 03/12/2026.

## 88. Viewer không thấy Công cụ; Ma trận cấp phát tài sản lên Playbook (03/12/2026)

- **Viewer chỉ còn** Playbook (gồm Ma trận cấp phát tài sản), Việc của tôi, Thông báo và Báo cáo (Tổng quan số liệu, Thống kê công việc).
  Bỏ `viewer` khỏi `default_roles` của `lifecycle.job.view`, `lifecycle.job.view_all`, `lifecycle.reconciliation.view`,
  `lifecycle.documents.view`, `lifecycle.stocktake.view`, `lifecycle.stocktake.view_all`, `workload.tickets.view`.
  Giữ `workload.tickets.view_all` (chỉ mở rộng phạm vi số liệu của Thống kê, không mở trang nào).
- `sync_permissions` không thu quyền, nên migration dữ liệu trong nhánh của từng module (lifecycle 0015, workload 0008) xoá
  các quyền này của role hệ thống `viewer` trên DB đang chạy. Role tự tạo không bị đụng: người dùng gán role tự tạo vẫn thấy
  Công cụ nếu role đó có quyền trang. Downgrade cấp lại (kể cả mã admin đã gỡ tay).
- **Không có quyền `core.tools.view`:** mục Công cụ, trang `/tools` (chuyển về `/`) và link "Mở trực tiếp một công cụ" chỉ có
  khi người dùng mở được ít nhất một trang công cụ (`hasTools`) – một nguồn sự thật với quyền từng trang.
- **Dữ liệu nhân sự theo Mã NV:** chạy Playbook theo Mã NV cần quyền mới `playbook.guides.run` (Manager/Supervisor/Operator);
  tab "Đối soát" của Ma trận cấp phát (danh sách + xuất Excel sổ bàn giao) cần `lifecycle.grant.classify` **hoặc** `lifecycle.grant.reconcile`
  (Finance chỉ có reconcile vẫn đối soát được; dependency `ledger_perm`). Chặn cả UI lẫn API.
- Migration playbook 0005 (dữ liệu): cấp `playbook.guides.run` cho mọi role không phải `viewer` đang có `playbook.guides.view`
  (role tự tạo không mất khả năng chạy Playbook); tự đăng ký mã trong `core_permission` để start-up không cấp lại mặc định.
  Downgrade gỡ mã này khỏi cùng nhóm role (xấp xỉ: cũng gỡ cả quyền admin đã cấp tay). Editor chỉ hiện khung chạy thử khi có `playbook.guides.run`.
- **Nav:** nhóm `NAV_PLAYBOOK` → `section: "playbook"`; mục nằm trong rail Playbook ngay dưới "Tình huống" (không còn trong
  Công cụ, với mọi role). Mục "Ma trận cấp phát tài sản" giữ path `/lifecycle/grants` (key bước Playbook không đổi).
- Thống kê công việc dựng danh sách Operator từ chính response `/stats` (không gọi `/technicians`); Tổng quan số liệu có
  empty state khi người dùng không có ô số liệu nào.

## 89. Loại trừ phòng ban / site khỏi Kiểm kê tài sản IT (03/12/2026)

- Cấu hình `stocktake_exclusions` (lifecycle, `core.settings.service`, có audit): danh sách **Phòng ban** và **Site SDP**. Xem
  với `lifecycle.stocktake.view`, sửa với `lifecycle.stocktake.manage` (panel "Loại trừ khỏi kiểm kê" trên trang Kiểm kê).
- Luật (`stocktake.excluded`, so bằng `core.text.fold`): tài sản của người dùng thuộc phòng ban loại trừ; hoặc site của người dùng
  (không có người dùng thì site của tài sản) thuộc danh sách site. Mã NV ghi đích danh trong một khu luôn được kiểm (khu thắng).
  Tài sản có người dùng nhưng người đó không có trong lần đồng bộ thì **giữ trong sổ** (không đoán). Một phòng ban không được vừa
  thuộc khu vừa bị loại trừ (`department_in_area` / `department_excluded`).
- Chỉ áp dụng khi **mở kỳ mới**: tài sản bị loại không vào sổ; kỳ lưu `lifecycle_stocktake.exclusions` (migration lifecycle 0016):
  danh sách, số theo phòng ban/site và mã serial/asset tag (không trả ra API) để quét thấy thì báo "đã loại trừ", không cho thêm
  thành "Ngoài sổ SDP" (`extra_excluded`). Lần đồng bộ thiếu người dùng SDP mà có luật → từ chối mở kỳ (`sdp_users_unavailable`).
- Khu kiểm kê hiện "Đã loại trừ: N tài sản" (theo lần đồng bộ gần nhất); đầu kỳ và file xuất ghi "Đã loại trừ N tài sản (Phòng ban: …; Site: …)".
- Sổ kế toán hiện chỉ có HCM. Phòng hờ: dòng sổ không khớp tài sản nào mà serial thuộc tài sản bị loại có trạng thái
  "Loại trừ khỏi kỳ kiểm kê", không tính thiếu và không vào Mẫu 05.
- Hoãn: `area_for` so phòng ban bằng `lower()` (giữ dấu) còn loại trừ dùng `fold` – lệch nếu SDP có hai phòng ban chỉ khác dấu.
- Chỉ thử với dữ liệu giả; luật site cần SDP điền Site cho người dùng / tài sản Hà Nội.

## 90. Ma trận cấp phát tài sản: sửa theo critique (03/12/2026)

Critique `impeccable` 26/40 (P1×3); người dùng chọn ưu tiên bố cục tab Ma trận, "sơ đồ chính, bảng thu gọn", sửa cả 5 vấn đề + quan sát nhỏ.
- **Ma trận:** chọn tình huống → chi tiết ngay dưới sơ đồ (cuộn tới, focus tiêu đề); ≥1536px chi tiết nằm cạnh sơ đồ (dính, tự cuộn).
  Bảng ma trận thu gọn sau "Xem dạng bảng". Bỏ danh sách tình huống trong làn (đã có trên thẻ). "Sửa ma trận" là nút phụ; HelpTip
  "Thuật ngữ" (RTR, FAD, TSCĐ, Green Policy) và cách đọc "Bị … che"; chip "Tự động" trung tính; làn mờ bằng lớp phủ (không giảm tương phản chữ).
- **Sửa ma trận:** đếm thay đổi chưa lưu (kể cả đổi thứ tự); Huỷ / Esc hỏi "Bỏ các thay đổi chưa lưu?".
- **Đối soát:** badge loại + nút "Sửa" (focus quay lại nút sau khi chọn); "Phân loại dòng này" mở Phân loại nhanh với `?movement=ID`;
  nguồn là dòng phụ dưới ngày; KPI lỗi nổi bật, bấm để lọc; "Chờ tự động" khác "Thiếu"; nút đối soát bị khoá nói lý do;
  ≤640px là thẻ; hướng dẫn cho "Lệch nhóm thiết bị".
- **Phân loại nhanh:** trả lời lại một câu (bỏ các câu sau); "Gán <mã> cho dòng này" (hỏi khi dòng đã có tick tay / loại khác,
  xong quay về Đối soát). Dùng `PUT /movements/{id}/type` sẵn có – không đổi API/quyền.
- Kiểm trình duyệt 1366 / 390 × sáng / tối: axe 0, không cuộn ngang. Hoãn: dòng không nằm trong cache thì "Gán" không hỏi lại
  (không có endpoint đọc một dòng); bảng → thẻ ở màn hẹp chưa thử với trình đọc màn hình thật.

## 91. Chấm công bỏ qua nhóm BioStar loại trừ (08/12/2026)
Nhân viên vendor có tài khoản như 1090001150 trùng 5 số cuối với nhân viên 101150 (Mã NV 001150), nên báo cáo báo "trùng, không gộp" và 001150 mất lượt quẹt.
Người dùng muốn tận dụng tính năng đã có, nên **không thêm cấu hình mới**: dùng lại "Nhóm loại trừ khỏi đối soát" (`biostar_excluded_groups`).
- Tài khoản BioStar thuộc nhóm loại trừ (tên nhóm lá, so bằng `fold`) bị bỏ ra trước khi khớp 5 số cuối. Áp dụng ở 3 chỗ:
  - xuất báo cáo (đọc trực tiếp BioStar);
  - xem trước Mã NV (snapshot);
  - thành viên nhóm chấm công.
- Sheet Ghi chú có thêm một dòng cho mỗi hệ thống, liệt kê các tài khoản bị bỏ qua mà trùng 5 số cuối với Mã NV được yêu cầu.
- Hệ quả đã chấp nhận: người nằm trong nhóm "nghỉ việc" của danh sách này cũng không có trong báo cáo chấm công.
- Tài khoản bị loại trùng **đúng** Mã NV thì Mã NV đó không được khớp sang tài khoản khác cùng 5 số cuối. Ngược lại, Mã NV vẫn khớp
  sang tài khoản còn lại (chính là ca vendor). Khi đó Ghi chú nêu "đang tính theo tài khoản …" để IT kiểm tra lại, vì một người đã nghỉ
  mà tài khoản không trùng đúng Mã NV (vd. 101150) trông giống hệt một vendor.
- Họ tên trong file: giữ nguyên tên trên BioStar; tên ở BioStar chính được ưu tiên (người dùng chọn 08/12). Muốn đúng chuẩn HR thì sửa tên trên BioStar.
- Tên nhóm so bằng `fold` (bỏ dấu); đối soát vẫn dùng `lower()`. Chưa làm: hiện số người bị loại theo từng nhóm chấm công.
- Chưa làm: ánh xạ thủ công Mã NV → tài khoản BioStar, gộp tài khoản theo tên. Chỉ test với BioStar giả lập.

## 92. File Excel chấm công theo nhận diện HSC (08/12/2026)
Người dùng muốn file chấm công "chuyên nghiệp và đẹp hơn", dùng logo và màu logo HSC. Màu xanh logo `#074B9B` chính là token `primary`.
- **Khối tiêu đề:** mỗi sheet có khối tiêu đề ở dòng 1–4:
  - tên báo cáo;
  - kỳ, nhóm chấm công (khi xuất theo nhóm hoặc bản nháp) và số nhân viên;
  - nguồn và giờ xuất;
  - logo lấy từ trang Thương hiệu, căn theo mép phải bảng;
  - một đường kẻ xanh bên dưới.
- **Dòng tiêu đề bảng:** ở dòng 5, nền xanh logo, chữ trắng.
- **Thân bảng:**
  - Mỗi nhân viên một dải màu nền riêng.
  - Thứ 7 và Chủ nhật in chữ nhạt.
  - "Không có dữ liệu quét chấm công" (đổi từ "Không có dữ liệu quẹt") hiện màu cảnh báo.
- **In:** A4 ngang, vừa một trang chiều ngang, lặp dòng tiêu đề bảng, chân trang "Trang x / y".
- Chỉ file chấm công đổi; `core.xlsx.header` của các file xuất khác giữ nguyên.
- Không đổi dữ liệu hay cột. Họ tên đi qua `safe()`.
- Kiểm tra: xuất file mẫu, chuyển LibreOffice → PDF → ảnh, xem bản có logo và không logo. Chưa mở thử bằng Microsoft Excel.
- Tốc độ (500 nhân viên × 62 ngày): khoảng 49 giây sau lần định dạng đầu, khoảng 28 giây sau khi dùng chung kiểu định dạng, còn khoảng 9,5 giây khi mỗi tổ hợp kiểu
  chỉ đăng ký một lần (`StyleArray` chép vào từng ô; file ra giống hệt). Bản trước Phase 92 mất khoảng 7 giây. `to_xlsx` chạy trong `asyncio.to_thread`.

## 93. Kiểm kê: chọn "Loại" từ danh mục khi thêm tài sản ngoài sổ (09/12/2026)
- Hộp "Thêm tài sản ngoài sổ SDP": ô Loại là danh sách chọn từ "Loại tài sản SDP" (`asset_product_types`, Cấu hình vòng đời).
  - Thêm "Khác…" để gõ loại chưa có trong danh mục; để trống báo "Nhập tên loại.".
  - Loại vẫn không bắt buộc.
- Danh mục trả kèm `GET /stocktakes/{id}` (`product_types`), cùng quyền xem kiểm kê, nên người kiểm kê không cần quyền cấu hình.
- Danh mục trống thì vẫn là ô nhập tự do. Chọn "Khác" không bổ sung vào danh mục.

## 94. Chuẩn hoá form kết nối AD, Exchange, Microsoft Graph (26/12/2026)
"LDAP" = connector Active Directory qua LDAPS; LDAP không mã hoá vẫn bị từ chối.
- **Lỗi đã sửa:** form chỉ nhận http(s) nên không tạo được kết nối `ldaps://`; ô CA một dòng làm hỏng PEM; lỗi cấu hình không chỉ ra trường sai.
- **Nơi nhận credential:** Graph cố định `graph.microsoft.com/v1.0` và `login.microsoftonline.com` (bỏ *Máy chủ xác thực*, trước đây đổi được để
  nhận client secret đã lưu). Exchange chỉ HTTPS và luôn kiểm chứng chỉ (bỏ *Kiểm tra chứng chỉ SSL*). AD không đi theo LDAP referral.
  Đổi host hoặc CA thì xoá credential đã lưu, kể cả Khoá API cá nhân của mọi người (vd. đổi máy chủ SDP); mỗi người nhập lại ở *Khoá API của tôi*.
- **Không lưu bí mật ở phần không mã hoá:** từ chối PRIVATE KEY trong ô CA, tài khoản trong URL; mật khẩu không còn lưu 4 ký tự cuối.
- **Kiểm khi lưu:** Base DN, UPN cho AD, Client ID dạng GUID, nhận ra Secret ID; Graph bắt buộc ngày hết hạn. Đổi cấu hình thì bỏ kết quả kiểm tra cũ.
- **Hướng dẫn quyền tối thiểu** trong hộp credential; cảnh báo (không chặn) khi Read và Write dùng chung tài khoản.
- **Migration `0014_core`:** xoá phần cuối mật khẩu, khoá riêng lẫn trong ô CA (ghi log tên hồ sơ) và kết quả kiểm tra cũ của ba loại này (không khôi phục được).
  Giữ `verify_tls` / `authority_host` cũ trong config: code bỏ qua, nhưng cho biết hồ sơ nào cần đổi mật khẩu / secret.
- **Khi nâng cấp:** hồ sơ Exchange dùng `http://` hoặc từng tắt kiểm chứng chỉ sẽ ngừng chạy tới khi đổi sang HTTPS / khai CA. Bấm *Kiểm tra kết nối* lại cả ba loại.
  Tìm hồ sơ bị ảnh hưởng trước khi nâng cấp (chỉ đọc):
  `SELECT name, system_type, base_url, config->>'verify_tls' AS verify_tls, config->>'authority_host' AS authority_host FROM core_connection_profile
  WHERE (system_type='exchange' AND (base_url LIKE 'http://%' OR config->>'verify_tls'='false')) OR (system_type='msgraph' AND
  (base_url<>'https://graph.microsoft.com/v1.0' OR config->>'authority_host'<>'https://login.microsoftonline.com')) OR config->>'ca_bundle_pem' LIKE '%PRIVATE KEY%';`
  Audit cũ là append-only nên dữ liệu nhạy cảm từng lọt vào đó vẫn còn: đổi mật khẩu / khoá liên quan.
- **Hoãn:** Kerberos; chứng chỉ thay client secret cho Graph.
- Chỉ thử với dữ liệu giả lập, chưa chạy với AD / Exchange / tenant thật.

## 95. Offboard an toàn, khép kín (26/12/2026)
Người dùng chốt: ngày hiệu lực nghỉ việc là **ngày làm cuối**, khoá tài khoản lúc **17:30**.
- **Điểm hở đã đóng:**
  - Microsoft tắt thì Job không có bước AD/email, nhưng rà soát ISO vẫn báo HR "Đã thu hồi".
  - Khoá tài khoản đứng sau BioStar và SDP, nên một hệ thống lỗi là tài khoản còn mở.
  - BioStar chỉ khoá trên hệ thống chính.
  - Tài sản chưa trả không ai theo dõi sau khi đóng Job.
- **Giờ khoá:** 17:30 giờ VN (hằng số). Đổi theo từng Job, có audit; dời muộn hơn cần `lifecycle.job.assign`. Người chạy Job nhập lại Mã NV
  trước, app tự khoá đúng giờ; Job trễ thì khoá ngay sau khi xác nhận. Đổi sang giờ sớm hơn (gồm "Khoá ngay") thì phải nhập lại Mã NV.
  - Đúng giờ khoá app đọc lại request trên SDP: request huỷ thì không khoá, ngày đổi thì dời theo. Đọc không được (kể cả thiếu khoá API cá nhân) thì dùng
    bản đồng bộ gần nhất và **vẫn khoá**. Request đóng nhưng không huỷ: vẫn khoá. Mỗi lần đồng bộ cũng cập nhật ngày làm cuối vào Job đang mở.
  - Lỗi kết nối tạm thời: tự thử lại mỗi 2 phút. Quá giờ mà chưa khoá: người có quyền phân công thấy từng Job trong Việc tiếp theo (5 Job mới nhất, còn lại gộp một dòng).
- **Engine:** `StepDefinition.after` (bước chỉ chờ các bước được nêu) và `StepOutcome.run_at` (chờ có kế hoạch). Workflow không khai `after` chạy như cũ.
  Worker commit sau mỗi bước ghi ra ngoài, để lỗi ở bước sau không làm mất trạng thái trước khi ghi.
  Vì vậy thu hồi máy và ký biên bản làm được trước 17:30, còn việc khoá không chờ chúng.
  Sửa lỗi có sẵn: xác nhận Mã NV muộn hơn thời hạn chờ làm bước quá hạn ngay lần chờ đầu.
- **Tài khoản:** vô hiệu AD, đặt lại mật khẩu ngẫu nhiên hai lần (không lưu, không hiện), thu hồi phiên Entra. Đặt lại mật khẩu lỗi thì chỉ cảnh báo.
  Microsoft tắt: bước khoá tay bắt buộc, có bằng chứng, không hoàn tất được trước giờ khoá.
  Kết nối Graph sai cấu hình (sai secret, thiếu quyền, chưa khai): AD vẫn khoá, bước báo lỗi ngay; lỗi tạm thời thì thử lại tối đa 3 giờ rồi báo lỗi.
- **BioStar:** đọc mọi hệ thống trước rồi mới ghi. Khớp đúng Mã NV, hoặc 5 số cuối **và** cùng tên; hệ thống phụ trùng mã mà khác tên thì không đụng, chỉ báo. Hệ thống phụ chỉ vô hiệu hoá, không xoá.
  Thiếu quyền ghi: khoá tay rồi bấm Chạy lại, app đọc thấy đã khoá và đi tiếp.
- **Tài sản chưa trả:** Supervisor duyệt hạn và lý do; app tạo Job "Thu hồi tài sản còn nợ" cho người phụ trách. Chưa duyệt thì Offboard không đóng request.
  Job còn nợ mở tới khi thu hồi đủ; không thu hồi được nữa thì Supervisor kết thúc sớm kèm lý do. Chưa hỗ trợ trả từng phần.
- **Rà soát ISO:** "Đã thu hồi" cần khoá tài khoản đã xác nhận. Job cũ không có bước khoá: người có quyền xác nhận tay kèm ghi chú (có audit).
  Sửa lỗi có sẵn: user BioStar đã vô hiệu bị coi là "chưa đọc".
- **Đối soát:** chỉ cảnh báo từ ngày sau ngày làm cuối.
- **Hoãn:** tự gửi thông báo leo thang; đối soát trạng thái AD/Entra; biên bản riêng cho lần trả sau (Job còn nợ dùng bằng chứng đính kèm); tự huỷ Job đang chạy khi request huỷ;
  xử lý riêng request bị **xoá** trên SDP (hiện coi như đọc không được, nên vẫn khoá theo bản đồng bộ).
- Chỉ thử với dữ liệu giả lập, chưa chạy với AD / Entra / BioStar / SDP thật.

## 96. Leo thang việc trễ và chỉ số Job (26/12/2026)
- **Email ngay** cho người có quyền `lifecycle.escalation.receive` (mặc định Manager; Administrator có mọi quyền) khi Offboard quá giờ khoá 1 giờ mà tài khoản hoặc
  BioStar chưa khoá, hoặc request Offboard đang mở mà app không có Job nào. Mỗi người nhận một lần cho mỗi giờ khoá; dời giờ khoá thì báo lại. Không cần bật thư tóm tắt cá nhân,
  nhưng công tắc tổng ở trang Thông báo tắt thì không gửi. Request đã huỷ trên SDP và Job chạy thử không gửi.
  - Khoá trùng: `core_notification_sent`, channel `alert` (không cần migration). Gửi lỗi do máy chủ SMTP thì thử lại sau 30 phút; không rõ đã gửi chưa thì gửi lại đúng một lần (có thể trùng thư).
- **Việc tiếp theo** của người có quyền phân công thêm ba loại: Offboard chưa ai nhận khi còn 1 ngày; Offboard quá giờ khoá mà không có Job (7 ngày gần nhất);
  một dòng chung cho Job quá hạn. Quá hạn: Offboard sau 5 ngày từ ngày làm cuối, Job nợ tài sản sau hạn đã duyệt, loại khác sau số ngày cho phép trễ của Onboard (3).
  Dòng này mở danh sách Job "Quá thời hạn xử lý"; bộ lọc "Trễ hạn" cũ vẫn là qua ngày hiệu lực.
- **Trang Chỉ số Job** (`/lifecycle/metrics`, quyền `lifecycle.job.view_all`), tính trên request RTR theo ngày hiệu lực:
  - Offboard khoá đúng giờ: khoá xong tài khoản và BioStar trong 1 giờ. AD tính lúc app khoá, không tính thời gian chờ Entra, nhưng app bỏ cuộc chờ Entra (bước lỗi) thì coi là chưa khoá và có email. Khoá tay tính theo lúc bấm xác nhận.
  - Onboard sẵn sàng: tài khoản và thiết bị xong trước 00:00 ngày vào, hoặc sớm hơn theo số ngày cấu hình. Microsoft tắt thì chỉ xét thiết bị và trang ghi rõ điều đó.
  - Trả đủ tài sản trong 5 ngày lịch. Nợ đã duyệt vẫn là chưa trả đủ.
  - Chưa tới hạn, request đến muộn và chưa đo được (không có Job, Job cũ thiếu bước) nằm ngoài tỷ lệ và hiện riêng.
  - Tồn đọng theo người và theo bước đang chờ người, tại thời điểm xem.
- **Chưa chốt:** các ngưỡng và mục tiêu (100% / 95% / 95%) là số khởi điểm. Manager sửa ở Cấu hình module (có lối mở từ trang Chỉ số Job) theo quy định công ty, có nhật ký; đổi số thì các kỳ trước cũng tính lại. Nên đo khoảng 4 tuần rồi chốt.
- **Khi triển khai:** bật công tắc gửi thông báo và cấu hình SMTP. Dọn Job Offboard cũ còn mở trước, nếu không thư đầu tiên sẽ liệt kê chúng.
- **Hoãn:** chỉ số "tài khoản còn bật sau nghỉ việc" và "sai lệch mức cao xử lý trong 1 ngày" (chờ đối soát AD/Entra); mốc Onboard trước 5/2/1 ngày; leo thang theo ngày làm việc (hiện theo ngày lịch); cảnh báo qua Teams.
- Chỉ thử với dữ liệu giả lập, chưa gửi qua máy chủ SMTP thật.

## 97. Ma trận cấp phát: quy trình trong bong bóng popup (30/12/2026)
Người dùng yêu cầu bấm vào ô thì nổi bong bóng quy trình, theo Apple Human Interface Guidelines. Thay bố cục chi tiết cạnh / dưới sơ đồ của §90.
- **Sơ đồ phân loại** dùng hết chiều ngang. Bấm thẻ A1…C3 mở bong bóng có mũi tên trỏ vào thẻ: quy trình dạng các bước dọc, phê duyệt, bằng chứng, ghi chú. Chưa bấm thì không chọn sẵn tình huống nào.
- Bấm ra ngoài, Esc hoặc bấm lại thẻ để đóng; bấm thẻ khác thì chuyển ngay. Bàn phím: mở thì focus vào nội dung, Esc trả focus về thẻ, Tab đi tiếp từ thẻ đó.
- Bong bóng nằm bên phải hoặc trái thẻ, không đủ chỗ thì dưới / trên; không vượt khung nhìn, nội dung dài thì tự cuộn. Dưới 640px là tấm trượt từ đáy có nút Đóng.
- Mã trong Bảng ma trận mở cùng bong bóng. HelpTip "Thuật ngữ" chuyển lên đoạn dẫn đầu trang.
- Component core mới `ui/popover.tsx`. Chỉ đổi giao diện: không đổi API, quyền hay dữ liệu.
