import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

let perms: string[] = [];
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.includes(p), me: { nav: [], permissions: perms } }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { RequirePermission } from "@/core/auth/guards";
import { DryRunsPage } from "./DryRunsPage";
import { DryRunReportPage } from "./DryRunReportPage";

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const row = (id: string, status: string) => ({ id, workflow_key: "lifecycle.onboard", workflow_title: "Onboard", subject_label: `NV ${id}`, external_ref: "9", status, created_by: "an", created_at: "01/12/2026 09:30", closed_at: null, effects: 3, warnings: 1 });
const report = {
  job: { id: "j1", dry_run: true, workflow_title: "Onboard", subject_label: "Nguyen An", status: "completed" },
  steps: [{ key: "a", title: "Tạo user", status: "done", message: "ok", started_at: "2026-12-01T02:30:00Z", finished_at: "2026-12-01T02:31:00Z" }],
  systems: [
    { system: "sdp", label: "ServiceDesk Plus", effects: [
      { seq: 1, step_key: "a", step_title: "Tạo user", op: "POST", target: "/users", payload: { x: 1 }, kind: "assumption", note: "mô phỏng", created_at: "" },
      { seq: 2, step_key: "a", step_title: "Tạo user", op: "PUT", target: "/users/1", payload: {}, kind: "warning", note: "thiếu khoá", created_at: "" },
    ] },
    { system: "biostar", label: "BioStar", effects: [] },
  ],
  notes: ["Ghi chú một.", "Ghi chú hai.", "Ghi chú ba."],
};
const calls: string[] = [];
function mockApi() {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url.includes("dry-run-report")) return json(report);
    if (url.includes("/cancel")) return json({});
    if (url.includes("/dry-runs")) return json(url.includes("status=completed") ? [row("2", "completed")] : [row("1", "running"), row("2", "completed")]);
    return json({});
  }));
}
const wrap = (at: string) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[at]}>
      <Routes>
        <Route path="/lifecycle/dry-runs" element={<RequirePermission permission="core.workflow.dry_run"><DryRunsPage /></RequirePermission>} />
        <Route path="/lifecycle/dry-runs/:id" element={<RequirePermission permission="core.workflow.dry_run"><DryRunReportPage /></RequirePermission>} />
        <Route path="/lifecycle/jobs/:id" element={<p>JOB PAGE</p>} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>,
);
HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
afterEach(() => { vi.unstubAllGlobals(); calls.length = 0; perms = []; });

describe("Các lần chạy thử", () => {
  it("lists, filters by status and opens the report", async () => {
    perms = ["core.workflow.dry_run"];
    mockApi();
    wrap("/lifecycle/dry-runs");
    await screen.findByText("NV 1");
    expect(screen.queryByRole("button", { name: "Huỷ" })).toBeNull(); // no execute permission
    await userEvent.selectOptions(screen.getByLabelText("Trạng thái"), "completed");
    await waitFor(() => expect(screen.queryByText("NV 1")).toBeNull());
    expect(calls.some((c) => c.includes("status=completed"))).toBe(true);
    await userEvent.click(screen.getByText("NV 2"));
    await screen.findByRole("heading", { name: /Báo cáo chạy thử – Onboard – Nguyen An/ });
  });
  it("shows open runs by default and says when the list is cut at 50", async () => {
    perms = ["core.workflow.dry_run"];
    mockApi();
    wrap("/lifecycle/dry-runs");
    await screen.findByText("NV 1");
    expect(calls.some((c) => c.includes("status=open") && c.includes("limit=50"))).toBe(true);
    expect(screen.queryByText(/Hiển thị 50 lần gần nhất/)).toBeNull();
    vi.stubGlobal("fetch", vi.fn(async () => json(Array.from({ length: 50 }, (_, i) => row(`x${i}`, "running")))));
    await userEvent.selectOptions(screen.getByLabelText("Trạng thái"), "running");
    expect(await screen.findByText(/Hiển thị 50 lần gần nhất/)).toBeTruthy();
  });
  it("cancels an open run only with the execute permission", async () => {
    perms = ["core.workflow.dry_run", "lifecycle.job.execute"];
    mockApi();
    wrap("/lifecycle/dry-runs");
    await screen.findByText("NV 1");
    expect(screen.getAllByRole("button", { name: "Huỷ" })).toHaveLength(1); // the completed one has none
    await userEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    await userEvent.type(screen.getByLabelText(/Lý do/), "hạ phiên bản");
    await userEvent.click(screen.getByRole("button", { name: "Huỷ lần chạy thử" }));
    await waitFor(() => expect(calls).toContain("POST /api/core/jobs/1/cancel"));
  });
  it("report groups by system with labelled kinds, notes and the Excel link", async () => {
    perms = ["core.workflow.dry_run"];
    mockApi();
    wrap("/lifecycle/dry-runs/j1");
    await screen.findByRole("heading", { name: /Báo cáo chạy thử/ });
    expect(screen.getByRole("heading", { name: "ServiceDesk Plus" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "BioStar" })).toBeNull();
    const table = screen.getByRole("table");
    expect(within(table).getByText("Giả định")).toBeTruthy();
    expect(within(table).getByText("Cảnh báo")).toBeTruthy();
    expect(screen.getByText("Ghi chú hai.")).toBeTruthy();
    expect(screen.getByText("01/12/2026 09:31")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Xuất Excel/ }).getAttribute("href")).toBe("/api/core/jobs/j1/dry-run-report.xlsx");
    expect(screen.getByRole("link", { name: "Mở Job" }).getAttribute("href")).toBe("/lifecycle/jobs/j1");
  });
  it("hides the route without the permission", () => {
    mockApi();
    wrap("/lifecycle/dry-runs");
    expect(screen.getByText(/chưa có quyền/)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Các lần chạy thử" })).toBeNull();
  });
});
