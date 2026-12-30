import { act, render, screen, within } from "@testing-library/react";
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
  const card = (name: RegExp) => screen.findByRole("button", { name });
  const bubble = (name: RegExp) => screen.getByRole("dialog", { name });

  it("a card opens its bubble and moves focus into it; Esc closes it and returns focus to the card", async () => {
    mount();
    const a2 = await card(/A2.*Mua mới Onboard/);
    expect(screen.queryByRole("dialog")).toBeNull();
    await userEvent.click(a2);
    const b = bubble(/A2.*Mua mới Onboard/);
    expect(within(b).getByRole("list", { name: "Quy trình" })).toBeTruthy();
    expect(b.contains(document.activeElement)).toBe(true);
    expect(a2.getAttribute("aria-expanded")).toBe("true");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(a2);
    expect(a2.getAttribute("aria-expanded")).toBe("false");
  });

  it("the same card toggles; another card swaps in one click; a click outside closes", async () => {
    mount();
    const a2 = await card(/A2.*Mua mới Onboard/);
    await userEvent.click(a2);
    await userEvent.click(a2);
    expect(screen.queryByRole("dialog")).toBeNull();
    await userEvent.click(a2);
    await userEvent.click(await card(/C1.*Ngoại lệ giá trị lớn/));
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    bubble(/C1/);
    expect(a2.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(screen.getByText("Sơ đồ phân loại"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("tabbing out of the bubble closes it without pulling focus back", async () => {
    mount();
    const a2 = await card(/A2.*Mua mới Onboard/);
    await userEvent.click(a2);
    const next = screen.getByRole("button", { name: /Xem dạng bảng/ });
    act(() => next.focus());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(next);
  });

  it("Tab leaves the bubble from the card it belongs to", async () => {
    // No layout in jsdom: everything is visible but the sheet's close button (hidden by CSS in a bubble).
    const rects = vi.spyOn(Element.prototype, "getClientRects").mockImplementation(function (this: Element) {
      return (this.getAttribute("aria-label") === "Đóng" ? [] : [{}]) as unknown as DOMRectList;
    });
    try {
      mount();
      const a1 = await card(/A1.*Cấp từ kho/);
      await userEvent.click(a1);
      await userEvent.tab();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(document.activeElement).toBe(await card(/A2.*Mua mới Onboard/));
      await userEvent.keyboard("{Enter}");
      await userEvent.tab({ shift: true });
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(document.activeElement).toBe(a1);
    } finally {
      rects.mockRestore();
    }
  });

  it("on a phone it is a modal sheet: stays when only the height changes, closes by its button", async () => {
    const width = window.innerWidth;
    const modal = vi.spyOn(HTMLDialogElement.prototype, "showModal");
    try {
      window.innerWidth = 390;
      mount();
      const a2 = await card(/A2.*Mua mới Onboard/);
      await userEvent.click(a2);
      expect(modal).toHaveBeenCalledTimes(1);
      act(() => void window.dispatchEvent(new Event("resize")));
      expect(a2.getAttribute("aria-expanded")).toBe("true");
      await userEvent.click(screen.getByRole("button", { name: "Đóng", hidden: true }));
      expect(a2.getAttribute("aria-expanded")).toBe("false");
    } finally {
      window.innerWidth = width;
      modal.mockRestore();
    }
  });

  it("does not steal focus on first render", async () => {
    mount();
    await screen.findAllByRole("group", { name: /^Làn / });
    expect(document.activeElement).toBe(document.body);
  });

  it("the matrix table is collapsed until 'Xem dạng bảng' is pressed, and its codes open the same bubble", async () => {
    mount();
    const toggle = await screen.findByRole("button", { name: /Xem dạng bảng/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("table")).toBeNull();
    await userEvent.click(toggle);
    expect(screen.getByRole("button", { name: /Ẩn dạng bảng/ }).getAttribute("aria-expanded")).toBe("true");
    const table = within(screen.getByRole("region", { name: "Bảng ma trận cấp phát" })).getByRole("table");
    await userEvent.click(within(table).getByRole("button", { name: "C1" }));
    bubble(/C1/);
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
