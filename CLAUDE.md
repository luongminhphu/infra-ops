# CLAUDE.md – infra-ops

Internal IT operations platform: Platform Core + pluggable Modules. Read `docs/architecture.md`
and `docs/adding-a-module.md` before structural changes; `docs/design-system.md` before any UI work.

## Layout

- `backend/app/core/*` – platform core. `backend/app/modules/<id>/` – modules (manifest.py required).
- `frontend/src/core/*` – shell, design system (`ui/`), core pages. `frontend/src/modules/<id>/` – module UI.
- `backend/migrations/<branch>/versions` – one Alembic branch per module (`core`, `lifecycle`, `workload`, `playbook`).
- `docs/phase-0-proposal.md` – decisions and open questions; add a section per phase (latest: §96).

## Conventions

- Code, comments, commit messages: English. UI text: Vietnamese. Dates `dd/MM/yyyy`, tz Asia/Ho_Chi_Minh.
- Modules import only `app.core.*` (enforced by `uv run lint-imports`). Core never imports modules. Core has no import
  cycles, even through function-level imports (`tests/test_import_cycles.py`): `app.core.permissions` holds only codes
  (leaf); `CORE_MANIFEST` lives in `app.core.core_manifest`, imported only by `main`/`worker`/`cli`. Frontend: same
  rules, and modules never import `@/core/pages`; core reads modules via `useModules()` (`src/core/boundaries.test.ts`).
- Tables prefixed `core_` / `<module>_`. Never edit another module's migrations.
- Permissions: `<module>.<resource>.<action>`, declared in the manifest; protect endpoints with `require()`.
  System roles: `admin` (all), `manager`, `supervisor`, `operator`, `viewer` – use them as `default_roles`.
  Row-level scoping (e.g. operators see only their own tasks) is enforced in the API with a `*.view_all` permission.
  **Least privilege:** a user sees only the content and functions within their permissions. Hide every control,
  panel, link and figure a role cannot use or should not see (`can()` in the UI), and enforce the same in the API
  (never hide cosmetically only). Workflows set `view_all_permission` so others' jobs stay out of view.
- Every state change by a user: `audit.record(...)` in the same transaction. Never log or return secrets.
- External systems only via `open_connection(session, system_type, Purpose.READ|WRITE)`; credentials
  never come from env. A connector declares `url_schemes` / `fixed_base_url` / `credential_bound_config` / `expiry_required` /
  `check_credential()`; AD, Exchange and Graph always verify TLS (never add a switch to turn it off).
  Connectors must not write data in `test_connection()`. Work a person is responsible for
  (their Jobs, receiving goods, reassigning, attaching documents) passes `as_user=` so SDP is read/written with that
  person's own API key ("Khoá API của tôi"); a missing key raises `PersonalCredentialMissing` and job steps wait (never
  fall back to the shared key). Background sync keeps the shared Read credential.
- Errors: raise `AppError` subclasses with a Vietnamese message + stable English `code`.
- Module configuration: a pydantic model persisted with `core.settings.service` (load/save, audited);
  periodic work: `ScheduledTask` in the manifest, run by the worker (never inside API requests).
- Reconciliation rules are pure functions (`modules/lifecycle/reconcile.py`) – add a rule there with a
  unit test; never judge a system whose read failed.
- Employee IDs are strings (keep leading zeros, e.g. `003551`).
- Job ownership: `Job.assignee_*` + `core_job_assignment` history via `engine.set_assignee` (no-op when
  unchanged). Personal pages are `portal` sections in the frontend module (rendered on `/me/work`).
- Operator flows are step-by-step (core `Wizard`): pre-fill everything the system knows (with its source) and ask for
  confirmation; supervisors keep the full screen. New operator flows follow this pattern.
  Wizards call core `useFocusLayout()` (hides the tool sub-nav). Status figures read from a synced system show the
  last *successful* sync and say "no data yet" instead of drawing zeros when there was none.
- Things a person must act on go into the "Việc tiếp theo" queue: declare a `NextActionSource` in the manifest.
  Records a person may find from the Ctrl+K palette: declare a `SearchSource` (match only fields the list shows, same
  permission + row scope as the list endpoint, accent-free via `core.text.fold`/`fold_sql`). The opt-in e-mail/Teams
  digest (`core.notifications`) re-uses the queue with the recipient's own permissions – never put names on Teams.
  Urgent mail that cannot wait for the digest is an `AlertSource` in the manifest (Phase 96): mailed at once to everyone holding its
  permission, once per item key (prefix the key with the source, put the deadline in it), no names in the title, off with the master switch.
- An overdue Job (queue line, metrics, `status=overdue` in the Job list) has one definition, `lifecycle/lateness.py`; the personal
  "Trễ hạn" view stays "past the effective date". A metric never counts an unknown case as on time (`lifecycle/metrics.py`).
- Mail goes through the shared SMTP profile (`app.core.mail.service.shared_smtp_profile`, page `/settings/smtp`):
  never add a per-feature SMTP picker; `send_mail(auto=True)` only for machine-generated mail.
- Handover ledger (Phase 85): every handover / return goes through `lifecycle.movements.record_movement` (dedupe + advisory
  lock; never in a dry run); grant situations are `grant_policy` (configurable, stable keys, first match wins; devices = allocation-matrix
  columns; a key no longer in the policy never counts as complete); a reconciled row is frozen (read its snapshot).
- Spreadsheet exports use `core.xlsx` (`safe` against formula injection, `header`), a row limit and an audit record.
  Printable records with personal data set `DocumentKind.view_all_permission` (row scope by Job / creator); drafts made
  by a Job pass `create_draft(job_id=…)`. Never show raw exception text to users (generic message + log reference).
- Playbook is the entry point (`/`): module pages are tools a step opens (key = page path without slashes, keep
  paths stable); a reference page every role reads sits in the Playbook rail via nav group `NAV_PLAYBOOK`; the Công cụ rail
  and `/tools` exist only when the user can open a tool page (`hasTools`). Data a check step tests is a `FactSource` in the module manifest (read from synced data, None when
  unknown). Only Administrator / Manager / Supervisor design playbooks.
  A step the app's Job runs is a `job` step (`{workflow, step}`): its title/checklist come from the workflow – never
  copy a Job checklist into a Playbook note.
  The Job page shows the mapped Playbook (Phase 74) through the core FE slot `FrontendModule.jobPanels` (modules never
  import each other): progress is stored per Job (pinned guide version, choices, frozen check decisions, marks done /
  "Không áp dụng"); facts are read only for workflows with `subject_is_employee=True`.
- Operating guidance in the UI: core `HelpTip` next to the heading/field (phrasing content only: use
  `<span className="block">` for paragraphs). Cross-module UI handoffs go through URLs (e.g. purchases `?new=1&…`).
- Printable records: declare a `DocumentKind` in the manifest (pydantic data model + `build_context`);
  core handles templates (versioned DOCX, docxtpl autoescaped), numbering, PDF (LibreOffice), signed
  uploads (magic-byte checked) and audit. Never hard-code layout in code – it lives in the DOCX.
- Files go through `core.storage.service.save_file/read_file/delete_file`, never direct filesystem paths; `delete_file`
  removes the row (kept when a foreign key still uses it) and `delete_blobs` the bytes after commit – the caller checks
  references without a foreign key.
- Processes: declare a `WorkflowDefinition` (core/workflow) in the manifest. Steps run in the worker,
  never in API requests; give each step a default `checklist` (+ `evidence_required`) when the workflow sets
  `verify_steps=True` (operators confirm every step; managers edit checklists in the UI); every write step must read current state first (idempotent on retry), return
  `before_state`, and never roll back automatically. Dangerous steps use `confirm=True`.
- Dry run ("Chạy thử", Phase 79): step code runs only through engine `_call_step` (recorder of `app.core.connectors.dryrun`).
  A connector that writes sets `dry_run_guarded = True` and turns every write primitive into `recorder.write(...)` when
  `ctx.dry_run` (plus a read overlay); unguarded connectors are refused in a dry run. Dry-run Jobs are hidden by an ORM
  listener: query child tables (JobStep, JobEvent, …) only joined to `Job`, never `Job.__table__`/raw SQL on `core_job`;
  endpoints that must open one use `engine.get_job_for`. A step that waits on cross-system sync records
  `recorder.assume(...)` only for changes this dry run made. Workflows opt in with `dry_run_supported=True`.
- Offboard (Phase 95): the effective date is the LAST WORKING DAY; every locking step calls `offboard_lock.lock_gate` (17:30 VN, `params.lock`
  per Job) and has `after=()` so SDP / devices never block it; transient errors wait and retry. "Đã thu hồi" for HR needs
  `account_locked` (lock step done with `output.locked`, or a recorded confirmation). Steps are sequential unless `StepDefinition.after` says
  otherwise; use `engine.ready()` / the API's `ready`, never `current_step`, to decide what can be acted on. Unreturned
  assets close only through an approved `lifecycle.asset_debt` Job. Secondary BioStar systems are only disabled, never deleted.
- Tests: edit files with assertions (`assert old in s`) or the Edit tool – silent no-op edits have
  caused bugs; cover each wiring path (e.g. sync → auto-created jobs) with a test.
- Tests never contact real systems (mock with `respx`). Backend tests need PostgreSQL
  (`INFRAOPS_TEST_DATABASE_URL`).
- UI: only design tokens (no raw hex), core components, icon + label for every status, native
  `<dialog>`, field errors after interaction, axe-clean in light and dark.
- Project skills in `.claude/skills/` (vendored upstream, do not edit; update by re-copying):
  `ui-ux-pro-max` (nextlevelbuilder/ui-ux-pro-max-skill – design-system/palette/UX search) and
  `impeccable` (pbakaus/impeccable – design critique/polish). Use them for UI work.
  `graphify` (PyPI `graphifyy` 0.9.120, Graphify-Labs/graphify – `/graphify .` builds a code knowledge graph in
  `graphify-out/`, git-ignored; installs the `graphifyy` package on first run).
- Microsoft (Phase 69): AD (`active_directory`, LDAPS), Exchange hybrid (`exchange`, WinRM) and Entra/M365 (`msgraph`,
  Graph) are connectors used only via `open_connection` with service credentials (no personal keys). Onboard/offboard
  Microsoft steps run only when `params.microsoft` (setting `microsoft_enabled`) is on, pin the target account (employeeID
  must match exactly one account; identity guard) and never store or show passwords (IT sets the temporary one in ADUC).
  Offboard `options.mailbox_handover` (keep the mailbox) is changeable by whoever may run the Job (assignee scope) until
  `ad_move_ban` is confirmed; it needs `params.microsoft`. A kept mailbox adds the scheduled `lifecycle.mailbox_release` Job.
  Transfer (Phase 70) also runs these steps on the effective date (plan pinned by IT; removals / OU change need
  `lifecycle.job.assign`); with Microsoft off it keeps the manual group steps. Title change (Phase 76, `title_change`: "Thăng chức" /
  "Thay đổi chức danh") reuses the transfer step keys but pins only the AD `title` (Chức danh nội bộ); license lines are
  suggestions IT ticks; a guard fails the AD step if the pinned plan holds anything else. No Kerberos yet. Only tested with fakes (never run against a real tenant) – say so in reviews.

## Commands

```bash
# backend
cd backend && uv sync
uv run pytest -q            # needs INFRAOPS_TEST_DATABASE_URL (default: socket /tmp port 5433)
uv run ruff check . && uv run ruff format --check . && uv run lint-imports
uv run alembic upgrade heads
uv run uvicorn app.asgi:app --reload --port 8000
uv run python -m app.worker # scheduled tasks (sync); required for "Sync now"
# PDF tests need LibreOffice (`soffice`); they are skipped when it is missing

# frontend
cd frontend && npm install
npx tsc -b && TZ=UTC npx vitest run && npx vite build
npm run dev                 # proxies /api to :8000
```

## Workflow

- Work phase by phase; stop for review after each phase. Small commits with clear messages.
- Update README.md, this file and docs when conventions or phases change.

## Cowork loop (Opus · Sonnet · Fable)

Every request that changes code runs through the cowork loop: the main session (Opus) plans and orchestrates, the
`sonnet-coder` subagent implements one task at a time, the `fable-critic` subagent challenges plans and diffs. All
conventions above apply to every role. Full protocol (Vietnamese):

@.claude/cowork.md
