import { render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const perms = new Set<string>();
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.has(p) }) }));
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));
const api = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api, errorMessage: String, errorDetails: String }));

import { GrantsPage } from "./GrantsPage";
import { type GrantPolicy, type GrantType } from "./grantsShared";

window.matchMedia ??= (() => ({ matches: false, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;

HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };

const mk = (key: string, code: string, context: string, name: string, when: [string, boolean][], approvals: string[], steps: string[] = ["Ticket SDP", "Head of IT duyệt"]): GrantType => ({
  key, code, context, name, summary: `Khi ${code} xảy ra`, when: when.map(([question, answer]) => ({ question, answer })), self_approval: approvals.length ? "Tự duyệt nếu là FH" : "",
  approvals: approvals.map((label, i) => ({ key: `ap${i}`, label })), steps, evidence: [{ key: "ticket", label: `Ticket ${code}`, auto: "none" }],
  requester: "Nhân viên", basis: "Căn cứ", source: "Kho", fa_impact: "Sổ", note: `Ghi chú ${code}`,
});
const POLICY: GrantPolicy = {
  value_devices: ["PC", "Laptop"],
  contexts: [
    { key: "a", name: "Onboard", summary: "Theo RTR" },
    { key: "b", name: "Adhoc", summary: "Trong chuẩn" },
    { key: "c", name: "Exception", summary: "Ngoài chuẩn" },
  ],
  questions: [
    { key: "new_hire", text: "Cấp cho nhân sự mới?", auto: "none" },
    { key: "in_stock", text: "Kho còn thiết bị?", auto: "none" },
    { key: "within_standard", text: "Trong tiêu chuẩn cấp bậc?", auto: "none" },
    { key: "laptop_unqualified", text: "Chưa đạt chuẩn laptop?", auto: "none" },
    { key: "valuable", text: "Thiết bị giá trị lớn?", auto: "valuable_device" },
  ],
  types: [
    mk("a1", "A1", "a", "Cấp từ kho", [["new_hire", true], ["in_stock", true]], []),
    mk("a2", "A2", "a", "Mua mới Onboard", [["new_hire", true], ["in_stock", false]], ["Head of IT duyệt"]),
    mk("b1", "B1", "b", "Bổ sung giá trị lớn", [["new_hire", false], ["within_standard", true], ["valuable", true]], ["Function Head"]),
    mk("b2", "B2", "b", "Bổ sung thông thường", [["new_hire", false], ["within_standard", true], ["valuable", false]], ["Line Manager"]),
    mk("c1", "C1", "c", "Ngoại lệ giá trị lớn", [["new_hire", false], ["within_standard", false], ["laptop_unqualified", false], ["valuable", true]], ["MD"]),
    mk("c2", "C2", "c", "Ngoại lệ thông thường", [["new_hire", false], ["within_standard", false], ["laptop_unqualified", false], ["valuable", false]], ["Function Head"]),
    mk("c3", "C3", "c", "Tận dụng laptop cũ", [["new_hire", false], ["within_standard", false], ["laptop_unqualified", true]], ["Function Head duyệt", "Head of IT duyệt"]),
  ],
};
const DEVICES = ["PC", "Laptop", "Màn hình", "Chuột", "Bàn phím", "Điện thoại IP Phone", "UPS", "Tay arm", "Headset"].map((label) => ({ label, product_types: [label] }));
const LEVEL_MATRIX = {
  devices: [{ label: "PC", note: "" }, { label: "Màn hình", note: "" }],
  levels: [
    { name: "Manager", group: "Manager / Senior Manager", titles: ["Manager"], bands: [], departments: [] },
    { name: "Mặc định", group: "", titles: [], bands: [], departments: [] },
  ],
  cells: [
    [{ on: true, quantity: 1, tier: "PC - Performance", reuse_only: false }, { on: true, quantity: 2, tier: "", reuse_only: true }],
    [{ on: false, quantity: 1, tier: "", reuse_only: false }, { on: true, quantity: 1, tier: "", reuse_only: false }],
  ],
  saved: false,
};
const POLICY_OUT = { policy: POLICY, devices: DEVICES, is_default: true, updated_by: null, level_matrix: LEVEL_MATRIX };
const item = (key: string, label: string, over: object = {}) => ({ key, label, auto: null, done: false, via: "none", by: null, note: "", ...over });
const MOVE = {
  id: 7, at: "2026-12-02T03:00:00+00:00", direction: "handover", asset: { id: "a1", name: "Laptop Dell", tag: "TAG1", fa_code: "FA1" },
  employee_id: "003551", person_name: "An", source: "job", request_ref: "RTR-1", type_key: "a1", type_auto: true, type_name: "Cấp từ kho" as string | null, type_code: "A1" as string | null, device: { key: "Laptop", name: "Laptop", valuable: true },
  status: { complete: false, missing: 2, frozen: false, device_mismatch: false, items: [item("approval:hrd", "HRD xác nhận RTR"), item("evidence:rtr", "RTR hợp lệ", { auto: "request" })] },
  reconciled_by: null, reconciled_at: null, reconcile_note: null,
};
const DONE = { ...MOVE, id: 8, reconciled_by: "fin@x", reconciled_at: "2026-12-03T03:00:00+00:00", type_name: "Onboarding cũ" as string | null, type_code: "A0" as string | null, device: null, status: { complete: true, missing: 0, frozen: true, device_mismatch: false, items: [] } };
const LEDGER = { items: [MOVE, DONE], summary: { total: 2, complete: 1, missing: 1, unclassified: 0, unreconciled: 1, new_after_reconcile: 0 }, truncated: false, ledger_warning: null as string | null };

let ledger = LEDGER;
beforeEach(() => {
  perms.clear();
  perms.add("lifecycle.grant.view");
  ledger = LEDGER;
  api.mockReset();
  api.mockImplementation(async (path: string) => {
    if (path.endsWith("/policy")) return POLICY_OUT;
    if (path.includes("/movements?")) return ledger;
    return {};
  });
});

const mount = (url = "/lifecycle/grants") =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}>
        <GrantsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
const calls = (method: string) => api.mock.calls.filter((c) => c[1]?.method === method);

const open = () => mount("/lifecycle/grants?tab=reconcile");

describe("Reconcile tab (Phase 90)", () => {
  it("shows the type as a badge with an edit button; the Select appears only after pressing it", async () => {
    perms.add("lifecycle.grant.classify");
    open();
    const edit = await screen.findByRole("button", { name: "Sửa loại cấp phát: Laptop Dell" });
    expect(screen.queryByRole("combobox", { name: /Loại cấp phát/ })).toBeNull();
    await userEvent.click(edit);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Loại cấp phát/ }), "b2");
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]).toEqual(["/api/lifecycle/grants/movements/7/type", { method: "PUT", json: { type_key: "b2" } }]);
    expect(screen.queryByRole("combobox", { name: /Loại cấp phát/ })).toBeNull();
  });

  it("returns focus to the row's edit button after the type is chosen or Esc closes the select", async () => {
    perms.add("lifecycle.grant.classify");
    open();
    const edit = () => screen.getByRole("button", { name: "Sửa loại cấp phát: Laptop Dell" });
    await userEvent.click(await screen.findByRole("button", { name: "Sửa loại cấp phát: Laptop Dell" }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Loại cấp phát/ }), "b2");
    await waitFor(() => expect(document.activeElement).toBe(edit()));
    await userEvent.click(edit());
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(document.activeElement).toBe(edit()));
  });

  it("keeps the reconcile action in the wrapping filter row, not the panel header", async () => {
    perms.add("lifecycle.grant.reconcile");
    open();
    const btn = await screen.findByRole("button", { name: /Đánh dấu đã đối soát/ });
    expect(btn.closest("header")).toBeNull();
    expect(btn.closest(".flex-wrap")).not.toBeNull();
  });

  it("has no edit button or classify link without the classify permission", async () => {
    perms.add("lifecycle.grant.reconcile");
    open();
    await screen.findAllByText("Laptop Dell");
    expect(screen.queryByRole("button", { name: /Sửa loại cấp phát/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Phân loại dòng này/ })).toBeNull();
  });

  it("links an unreconciled handover row to the quick classify tab", async () => {
    perms.add("lifecycle.grant.classify");
    open();
    const link = await screen.findByRole("link", { name: /Phân loại dòng này/ });
    expect(link.getAttribute("href")).toBe("/lifecycle/grants?tab=classify&movement=7");
    expect(screen.getAllByRole("link", { name: /Phân loại dòng này/ })).toHaveLength(1);
  });

  it("puts the source under the date instead of its own column", async () => {
    perms.add("lifecycle.grant.classify");
    open();
    await screen.findAllByText("Laptop Dell");
    expect(screen.queryByRole("columnheader", { name: "Nguồn" })).toBeNull();
    expect(screen.getAllByRole("columnheader", { name: "Ngày / nguồn" })).toHaveLength(1);
    expect(screen.getAllByText("RTR-1").length).toBeGreaterThan(0);
  });

  it("KPI cards filter the list and the failing ones are highlighted", async () => {
    perms.add("lifecycle.grant.classify");
    open();
    const missing = await screen.findByRole("button", { name: /lọc: Thiếu bằng chứng/ });
    expect(missing.className).toContain("text-failed");
    expect(screen.getByRole("button", { name: /lọc: Chưa đối soát/ }).className).not.toContain("text-failed");
    expect(screen.queryByRole("button", { name: /lọc: Đủ duyệt/ })).toBeNull();
    await userEvent.click(missing);
    await waitFor(() => expect(api.mock.calls.some((c) => String(c[0]).includes("status=missing"))).toBe(true));
    expect(screen.getByRole("button", { name: /lọc: Thiếu bằng chứng/ }).getAttribute("aria-pressed")).toBe("true");
  });

  it("tells an item waiting for the automatic sync from a truly missing one", async () => {
    perms.add("lifecycle.grant.classify");
    open();
    await userEvent.click((await screen.findAllByRole("button", { name: /chi tiết.*Laptop Dell/ }))[0]!);
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText("Chờ tự động")).toBeTruthy();
    expect(within(dlg).getByText("Thiếu")).toBeTruthy();
  });

  it("explains why the reconcile button is disabled", async () => {
    perms.add("lifecycle.grant.reconcile");
    open();
    const btn = await screen.findByRole("button", { name: /Đánh dấu đã đối soát/ });
    expect((btn as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Chọn ít nhất một dòng chưa đối soát.").id).toBe(btn.getAttribute("aria-describedby"));
    await userEvent.click(screen.getByRole("checkbox", { name: /Chọn dòng Laptop Dell/ }));
    expect(screen.queryByText("Chọn ít nhất một dòng chưa đối soát.")).toBeNull();
  });

  it("explains the device mismatch flag and drops the Phase 85 wording from the empty state", async () => {
    perms.add("lifecycle.grant.classify");
    ledger = { ...LEDGER, items: [{ ...MOVE, status: { ...MOVE.status, device_mismatch: true } }] };
    open();
    expect(await screen.findByText("Lệch nhóm thiết bị")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Lệch nhóm thiết bị/ })).toBeTruthy();
  });

  it("empty state does not mention Phase 85", async () => {
    perms.add("lifecycle.grant.classify");
    ledger = { ...LEDGER, items: [], summary: { total: 0, complete: 0, missing: 0, unclassified: 0, unreconciled: 0, new_after_reconcile: 0 } };
    open();
    await screen.findByText("Chưa có lần bàn giao / thu hồi nào trong kỳ");
    expect(screen.queryByText(/Phase 85/)).toBeNull();
  });

  it("uses the stacked card layout classes on small screens", async () => {
    perms.add("lifecycle.grant.classify");
    open();
    await screen.findAllByText("Laptop Dell");
    const table = screen.getByRole("table");
    expect(table.className).toContain("max-sm:block");
    expect(table.className).not.toContain("min-w-[1100px]");
  });
});
