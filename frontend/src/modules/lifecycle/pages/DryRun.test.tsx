import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

let perms: string[] = [];
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.includes(p), me: { nav: [] } }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { RequestsPage } from "./RequestsPage";
import { JobWizard } from "./JobWizard";
import { SettingsPage } from "./SettingsPage";
import type { Job } from "../jobs";

const req = { id: "9", display_id: "9", subject: "s", status: "Open", created_at: null, employee_id: "003551", full_name: "An", change_type_raw: "x", kind: "onboard", effective_date: null, department: null, parse_errors: [] };
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const LISTS = ["asset_product_types", "sdp_closed_statuses", "sdp_cancelled_statuses", "biostar_excluded_groups", "hr_review_to", "hr_review_cc", "device_tiers", "allocation_standard", "ad_ou_map", "naming_order", "stock_sites", "biostar_access_group_ids", "biostar_sources"];
const calls: string[] = [];
function mockApi(dry: () => Response, settings?: object) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url.includes("/jobs/dry-run")) return dry();
    if (url.startsWith("/api/lifecycle/requests")) return json(200, { total: 1, items: [req], kinds: {}, with_errors: 0 });
    if (url.includes("/lifecycle/settings") && settings) return json(200, settings);
    if (url.includes("/biostar/groups")) return json(200, { user_groups: [], access_groups: [], errors: [] });
    if (url.includes("/assignment")) return json(200, { pending: false });
    return json(200, { items: [], errors: [] });
  }));
}
const wrap = (ui: React.ReactNode, at = "/") => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[at]}>
      <Routes><Route path="/" element={ui} /><Route path="/lifecycle/jobs/:id" element={<p>JOB PAGE</p>} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>,
);
HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
afterEach(() => { vi.unstubAllGlobals(); calls.length = 0; perms = []; });

describe("Chạy thử from the request list", () => {
  it("hides the button without the permission", async () => {
    mockApi(() => json(201, {}));
    wrap(<RequestsPage />);
    await screen.findByText("#9");
    expect(screen.queryByRole("button", { name: /Chạy thử/ })).toBeNull();
  });
  it("hides the button when the person cannot run or see every Job", async () => {
    perms = ["core.workflow.dry_run"];
    mockApi(() => json(201, {}));
    wrap(<RequestsPage />);
    await screen.findByText("#9");
    expect(screen.queryByRole("button", { name: /Chạy thử/ })).toBeNull();
  });
  it("creates and navigates to the job", async () => {
    perms = ["core.workflow.dry_run", "lifecycle.job.execute", "lifecycle.job.view_all"];
    mockApi(() => json(201, { id: "j1", warnings: [] }));
    wrap(<RequestsPage />);
    await userEvent.click(await screen.findByRole("button", { name: /Chạy thử request #9/ }));
    expect(screen.getByText(/không ghi gì ra AD, Exchange/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Bắt đầu/ }));
    expect(await screen.findByText("JOB PAGE")).toBeTruthy();
    expect(calls).toContain("POST /api/lifecycle/jobs/dry-run");
  });
  it("lists what is missing when a read connection is not ready", async () => {
    perms = ["core.workflow.dry_run", "lifecycle.job.execute", "lifecycle.job.view_all"];
    mockApi(() => json(400, { error: { code: "dry_run_missing_read", message: "Thiếu kết nối đọc.", details: { missing: ["Exchange", "BioStar"] } } }));
    wrap(<RequestsPage />);
    await userEvent.click(await screen.findByRole("button", { name: /Chạy thử request #9/ }));
    await userEvent.click(screen.getByRole("button", { name: /Bắt đầu/ }));
    expect(await screen.findByText("Exchange")).toBeTruthy();
    expect(screen.getByText("BioStar")).toBeTruthy();
  });
});

describe("dry-run Job", () => {
  const job = {
    id: "job1", workflow_key: "lifecycle.onboard", workflow_title: "Onboard", subject_label: "An", subject_key: "003551", status: "running", dry_run: true,
    current_step: "s1", params: {}, external_ref: "1", steps: [{ key: "s1", seq: 1, title: "Bước một", kind: "manual", status: "waiting", writes: [], checklist: [] }],
    progress: { done: 0, total: 1 }, assignee: null, assignments: [], events: [],
  } as unknown as Job;
  it("shows the banner and no Nhận Job", async () => {
    perms = ["lifecycle.job.execute"];
    mockApi(() => json(200, {}));
    wrap(<JobWizard job={job} onFull={() => {}} />);
    expect(await screen.findByText(/CHẠY THỬ – không ghi gì/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Xem báo cáo chạy thử" }).getAttribute("href")).toBe("/lifecycle/dry-runs/job1");
    expect(screen.queryByRole("button", { name: /Nhận Job/ })).toBeNull();
  });
});

describe("dry-run wizard", () => {
  it("does not offer to make a purchase proposal", async () => {
    perms = ["lifecycle.job.execute", "workload.purchase.create"];
    const prep = {
      request: { id: "9", display_id: "9", kind: "onboard", full_name: "An", employee_id: "003551", effective_date: null, band: null, band_source: null, details: [] },
      sdp_user: null,
      allocation: { status: "ok", lines: [{ label: "Laptop", quantity: 1, catalog_name: "Laptop", picked: [], reuse: [], buy: 1, wait: 0 }] },
    };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => json(200, url.includes("/prepare") ? prep : { items: [], errors: [] })));
    const draft = { id: "job1", workflow_key: "lifecycle.onboard", subject_label: "An", status: "draft", dry_run: true, params: { kind: "onboard" }, steps: [], events: [], assignments: [], assignee: null, progress: { done: 0, total: 0 } } as unknown as Job;
    wrap(<JobWizard job={draft} onFull={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: /tiếp tục/i }));
    await userEvent.click(await screen.findByRole("button", { name: /tiếp tục/i }));
    expect(await screen.findByText("Khi chạy thật: cần đề xuất mua")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /Lập đề xuất mua/ })).toBeNull();
  });
});

describe("settings switch", () => {
  it("sends dry_run_enabled", async () => {
    perms = ["lifecycle.settings.manage"];
    mockApi(() => json(200, {}), { values: { dry_run_enabled: false, ...Object.fromEntries(LISTS.map((k) => [k, []])), allocation_matrix: { cells: [], levels: [], devices: [] }, change_type_map: {}, field_labels: {}, transfer_new_labels: {}, transfer_old_labels: {} }, profiles: [], field_titles: {}, default_labels: {} });
    wrap(<SettingsPage />);
    await userEvent.click(await screen.findByRole("switch", { name: /Cho phép chạy thử/ }));
    await userEvent.click(screen.getByRole("button", { name: "Lưu cấu hình" }));
    await waitFor(() => expect(calls).toContain("PUT /api/lifecycle/settings"));
    const put = (vi.mocked(fetch).mock.calls.find((c) => (c[1] as RequestInit | undefined)?.method === "PUT")![1] as RequestInit).body as string;
    expect(JSON.parse(put).dry_run_enabled).toBe(true);
  });
});
