import { render, screen, within } from "@testing-library/react";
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
import type { GrantPolicy, GrantType } from "./grantsShared";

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

beforeEach(() => {
  perms.clear();
  perms.add("lifecycle.grant.view");
  api.mockReset();
  api.mockImplementation(async (path: string) => (path.endsWith("/policy") ? POLICY_OUT : {}));
});

const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={["/lifecycle/grants"]}>
        <GrantsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe("Matrix tab layout (Phase 90)", () => {
  it("picking a situation focuses the detail heading", async () => {
    mount();
    await userEvent.click(await screen.findByRole("button", { name: /A2.*Mua mới Onboard/ }));
    const h = screen.getByRole("heading", { level: 2, name: /A2/ });
    expect(document.activeElement).toBe(h);
  });

  it("below 2xl a pick scrolls the detail heading to the top; at 2xl it only focuses it", async () => {
    const scroll = vi.fn();
    HTMLElement.prototype.scrollIntoView = scroll;
    const mm = window.matchMedia;
    try {
      mount();
      await userEvent.click(await screen.findByRole("button", { name: /A2.*Mua mới Onboard/ }));
      expect(scroll).toHaveBeenCalledWith({ block: "start", behavior: "smooth" });
      scroll.mockClear();
      window.matchMedia = (() => ({ matches: true })) as unknown as typeof window.matchMedia;
      await userEvent.click(screen.getByRole("button", { name: /A1.*Cấp từ kho/ }));
      expect(scroll).not.toHaveBeenCalled();
      expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: /A1/ }));
    } finally {
      window.matchMedia = mm;
      // @ts-expect-error restore jsdom default (no scrollIntoView)
      delete HTMLElement.prototype.scrollIntoView;
    }
  });

  it("does not steal focus on first render", async () => {
    mount();
    await screen.findAllByRole("group", { name: /^Làn / });
    expect(document.activeElement).toBe(document.body);
  });

  it("the matrix table is collapsed until 'Xem dạng bảng' is pressed, and picking from it focuses the detail", async () => {
    mount();
    const toggle = await screen.findByRole("button", { name: /Xem dạng bảng/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("table")).toBeNull();
    await userEvent.click(toggle);
    expect(screen.getByRole("button", { name: /Ẩn dạng bảng/ }).getAttribute("aria-expanded")).toBe("true");
    const table = within(screen.getByRole("region", { name: "Bảng ma trận cấp phát" })).getByRole("table");
    await userEvent.click(within(table).getByRole("button", { name: "C1" }));
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: /C1/ }));
  });

  it("does not repeat the lane situation list and explains the terms", async () => {
    mount();
    await screen.findAllByRole("group", { name: /^Làn / });
    expect(screen.queryByRole("list", { name: /^Tình huống làn/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Hướng dẫn: Thuật ngữ" })).toBeTruthy();
  });

  it("Sửa ma trận is a secondary button (not the primary action)", async () => {
    perms.add("lifecycle.grant.manage");
    mount();
    const b = await screen.findByRole("button", { name: /Sửa ma trận/ });
    expect(b.className).not.toMatch(/bg-primary\b/);
  });

  it("the level-matrix button is not in the device panel header (390px title squeeze)", async () => {
    mount();
    const list = await screen.findByRole("list", { name: "Danh mục thiết bị" });
    const header = list.closest("section")!.querySelector("header")!;
    expect(within(header).queryByRole("button")).toBeNull();
    expect(within(list.closest("section")!).getByRole("button", { name: /ma trận phân cấp nhân viên/ })).toBeTruthy();
  });
});
