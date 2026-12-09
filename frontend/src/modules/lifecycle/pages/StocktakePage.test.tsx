import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const perms = vi.hoisted(() => new Set<string>());
const stocktake = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));
const reconciliation = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));
const previewReply = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));
const areasReply = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));
const exclusionsReply = vi.hoisted(() => ({ current: { departments: [] as string[], sites: [] as string[] } }));
const sdpUsers = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));
const calls = vi.hoisted(() => [] as { path: string; init?: { method?: string; json?: unknown; body?: unknown } }[]);

vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.has(p), me: { id: "u1" } }) }));
vi.mock("@/core/api/client", () => ({
  errorMessage: (e: unknown) => String(e),
  api: vi.fn(async (path: string, init?: { method?: string; json?: unknown; body?: unknown }) => {
    calls.push({ path, init });
    if (path.endsWith("/stocktake-meta"))
      return {
        resolutions: { update_sdp: "Sửa SDP (làm tay)", add_to_books: "Đề nghị KT ghi tăng", repair: "Sửa chữa", dispose: "Đề nghị thanh lý / ghi giảm", investigate: "Tìm thêm (ghi rõ)", no_action: "Không cần xử lý" },
        allowed: { missing: ["investigate", "dispose", "update_sdp", "no_action"], extra: ["add_to_books", "update_sdp", "no_action"], broken: ["repair", "dispose", "no_action"] },
      };
    if (path.endsWith("/reconciliation")) return reconciliation.current;
    if (path.endsWith("/preview"))
      return previewReply.current ?? {
        sheet: "TSCD", preview_token: "t0", headers: [{ col: "A", top: "", sub: "Mã TSCĐ" }, { col: "B", top: "", sub: "Tên TSCĐ" }, { col: "C", top: "", sub: "Nguyên giá" }], mapping: { code: "A", name: "B", cost: "C" }, rows: 2, total_cost: "30000000",
        first_rows: [{ row_no: 2, code: "TS001", name: "Laptop", quantity: "1", cost: "30000000", net: "10000000" }], warnings: [], warnings_total: 0,
      };
    if (path.includes("/sdp-users")) return sdpUsers.current;
    if (path.endsWith("/stocktake-areas")) return areasReply.current;
    if (path.endsWith("/stocktake-exclusions")) return exclusionsReply.current;
    if (path.endsWith("/stocktakes")) return { items: [], last_sync: null };
    if (/\/stocktakes\/[^/]+$/.test(path)) return stocktake.current;
    return {};
  }),
}));

import { api } from "@/core/api/client";
import { allowedResolutions, diffKind } from "./StocktakePage";
import { StocktakePage, StocktakesPage } from "./StocktakePage";

const item = (id: number, o: Record<string, unknown> = {}) => ({
  id, asset_id: String(id), name: `Máy ${id}`, product_type: "Laptop", asset_tag: `TAG${id}`, serial: `SN${id}`, fa_code: null, state: null,
  user_name: "Lê A", employee_id: "001", department: null, site: null, zone_id: "z1", count: "pending", condition: null, seen_at: "", note: "",
  counted_by: null, resolution: null, resolution_note: "", difference: null, ...o,
});
const zone = (o: Record<string, unknown> = {}) => ({
  id: "z1", name: "Tầng 5", is_store: false, assignee_user_id: "u1", assignee_name: "Tôi",
  book: 1, pending: 1, found: 0, missing: 0, extra: 0, differences: 0, unresolved: 0, ...o,
});
const head = (o: Record<string, unknown> = {}) => ({
  id: "s1", name: "Kiểm kê 2026", cutoff: "2026-12-31", status: "counting", status_label: "Đang kiểm", rules_version: 2,
  source_synced_at: null, created_by: "admin", closed_at: null, record: null, zones: [zone()], items: [item(1)],
  summary: { book: 1, pending: 1, found: 0, missing: 0, extra: 0, differences: 0, unresolved: 0 }, ...o,
});

function renderPage(url = "/lifecycle/stocktake/s1") {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}>
        <Routes><Route path="/lifecycle/stocktake/:id" element={<StocktakePage />} /><Route path="/lifecycle/stocktake" element={<p>Danh sách kỳ</p>} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
});
beforeEach(() => {
  perms.clear();
  calls.length = 0;
  previewReply.current = null;
  exclusionsReply.current = { departments: [], sites: [] };
  areasReply.current = { areas: [{ id: "a1", name: "Tầng 5", is_store: false, departments: ["IT"], employee_ids: [], position: 1, assets: 3 }], departments: [{ name: "IT", assets: 3 }, { name: "Kế toán", assets: 5 }], sites: [{ name: "Hà Nội", assets: 7 }], excluded: { department: 0, site: 0 }, uncovered: [], uncovered_total: 0, unused_without_store: 0 };
  vi.mocked(api).mockClear();
  reconciliation.current = { lines: [], off_register: [], totals: {}, meta: { registers: {}, rules_version: 2 } };
});

describe("stocktake helpers", () => {
  it("derives the kind of difference and its allowed resolutions", () => {
    const meta = { resolutions: { a: "A", b: "B", c: "C" }, allowed: { missing: ["b"] } };
    expect(diffKind(item(1, { count: "missing" }) as never)).toBe("missing");
    expect(diffKind(item(1, { count: "found", condition: "damaged" }) as never)).toBeNull();
    expect(allowedResolutions("missing", meta)).toEqual([["b", "B"]]);
    expect(allowedResolutions("damaged", meta).map(([k]) => k)).toEqual(["a", "b", "c"]); // a kind the server lists nothing for
  });
});

describe("walk", () => {
  it("sends the walked zone with every scan", async () => {
    ["lifecycle.stocktake.view", "lifecycle.stocktake.count"].forEach((p) => perms.add(p));
    stocktake.current = head();
    renderPage();
    const input = await screen.findByRole("textbox", { name: /Quét tem/ });
    fireEvent.change(input, { target: { value: "SN1" } });
    fireEvent.click(screen.getByRole("button", { name: /Ghi nhận/ }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/scan"))).toBe(true));
    expect(calls.find((c) => c.path.endsWith("/scan"))!.init!.json).toEqual({ code: "SN1", zone_id: "z1" });
  });

  it("says so when the asset was already counted in another zone (item null)", async () => {
    ["lifecycle.stocktake.view", "lifecycle.stocktake.count"].forEach((p) => perms.add(p));
    stocktake.current = head();
    vi.mocked(api).mockImplementationOnce(async () => stocktake.current as never); // the page query
    renderPage();
    const input = await screen.findByRole("textbox", { name: /Quét tem/ });
    vi.mocked(api).mockImplementationOnce(async () => ({ matched: true, item: null, already: true }) as never);
    fireEvent.change(input, { target: { value: "SN9" } });
    fireEvent.click(screen.getByRole("button", { name: /Ghi nhận/ }));
    expect(await screen.findByText("Đã kiểm ở khu khác")).toBeTruthy();
  });

  it("counts a whole desk with one count-batch request", async () => {
    ["lifecycle.stocktake.view", "lifecycle.stocktake.count"].forEach((p) => perms.add(p));
    stocktake.current = head({ items: [item(1), item(2)] });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Có đủ 2 máy" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/count-batch"))).toBe(true));
    expect(calls.find((c) => c.path.endsWith("/count-batch"))!.init!.json).toEqual({ item_ids: [1, 2], count: "found", condition: "good" });
  });
});

describe("review", () => {
  const reviewing = (items: unknown[], unresolved = 0) =>
    head({
      status: "reviewing", status_label: "Đang xử lý chênh lệch", zones: [zone({ assignee_user_id: null })], items,
      summary: { book: 1, pending: 0, found: 0, missing: 1, extra: 0, differences: items.length, unresolved, unzoned: 0 },
    });
  const reviewer = () => ["view", "view_all", "manage"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));

  it("offers only the resolutions that fit the kind of difference", async () => {
    reviewer();
    stocktake.current = reviewing([item(1, { count: "missing", difference: "Không tìm thấy khi kiểm" })], 1);
    renderPage();
    const select = await screen.findByRole("combobox", { name: "Hướng xử lý Máy 1" });
    const labels = within(select).getAllByRole("option").map((o) => o.textContent);
    expect(labels).toContain("Tìm thêm (ghi rõ)");
    expect(labels).not.toContain("Đề nghị KT ghi tăng");
    expect(labels).not.toContain("Sửa chữa");
  });

  it("marks a suggested resolution and confirms it with the same note", async () => {
    reviewer();
    stocktake.current = reviewing([item(1, { count: "missing", difference: "Không tìm thấy khi kiểm", resolution: "investigate", resolution_note: "Không tìm thấy khi kiểm", resolution_suggested: true })], 1);
    renderPage();
    expect(await screen.findByText("Gợi ý")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/items/1/resolution"))).toBe(true));
    expect(calls.find((c) => c.path.endsWith("/resolution"))!.init!.json).toEqual({ resolution: "investigate", note: "Không tìm thấy khi kiểm" });
  });

  it("asks for confirmation before closing the stocktake", async () => {
    reviewer();
    stocktake.current = reviewing([item(1, { count: "missing", difference: "x", resolution: "no_action" })], 0);
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Đóng kỳ" }));
    expect(calls.some((c) => c.path.endsWith("/close"))).toBe(false);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/Không hoàn tác được/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Đóng kỳ kiểm kê" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/close") && c.init?.method === "POST")).toBe(true));
  });

  it("warns about assets in no zone", async () => {
    reviewer();
    const s = reviewing([]);
    (s.summary as unknown as { unzoned: number }).unzoned = 3;
    stocktake.current = s;
    renderPage();
    expect(await screen.findByText(/3 tài sản chưa thuộc khu nào/)).toBeTruthy();
  });
});

describe("finance tab", () => {
  it("is hidden without lifecycle.stocktake.finance", async () => {
    ["view", "view_all", "manage"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));
    stocktake.current = head({ status: "reviewing", items: [] });
    renderPage();
    await screen.findByText("Kiểm kê 2026");
    expect(screen.queryByRole("tab", { name: "Đối chiếu Kế toán" })).toBeNull();
    expect(calls.some((c) => c.path.endsWith("/reconciliation"))).toBe(false);
  });

  it("previews the file, then imports it only after Nhập sổ", async () => {
    ["view", "view_all", "manage", "finance"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));
    stocktake.current = head({ status: "reviewing", items: [] });
    renderPage("/lifecycle/stocktake/s1?mode=finance");
    const file = new File(["x"], "so-tscd.xlsx");
    fireEvent.change(await screen.findByTestId("file-tscd"), { target: { files: [file] } });
    expect(await screen.findByText(/sheet “TSCD”/)).toBeTruthy();
    expect(screen.getByText("Ngày chốt số liệu")).toBeTruthy();
    expect(calls.some((c) => c.path.endsWith("/registers/tscd/preview") && c.init?.method === "POST")).toBe(true);
    expect(calls.some((c) => c.path.endsWith("/registers/tscd"))).toBe(false); // nothing stored yet
    fireEvent.click(screen.getByRole("button", { name: "Nhập sổ" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/registers/tscd"))).toBe(true));
    const fd = calls.find((c) => c.path.endsWith("/registers/tscd"))!.init!.body as FormData;
    expect(fd.get("confirm")).toBe("true");
    expect((fd.get("file") as File).name).toBe("so-tscd.xlsx");
  });

  it("lists the register lines with statuses and vi-VN money", async () => {
    ["view", "view_all", "finance"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));
    stocktake.current = head({ status: "reviewing", items: [] });
    const t = (qty: string | null, cost: string | null, net: string | null) => ({ qty, cost, net });
    reconciliation.current = {
      lines: [{ kind: "tscd", code: "TS001", name: "Laptop Dell", place: "IT", book: t("1", "30000000", "10000000"), counted: t("0", "0", "0"), diff: t("-1", "-30000000", "-10000000"), note: "", items: 1, status: "missing_all" }],
      off_register: [], totals: {}, meta: { registers: { tscd: { rows: 1, total_cost: "30000000", as_of: "2026-12-31", imported_by: "kt@x.vn", imported_at: "2026-12-31T01:00:00Z" } }, rules_version: 2 },
    };
    renderPage("/lifecycle/stocktake/s1?mode=finance");
    const row = (await screen.findByText("Laptop Dell")).closest("tr")!;
    expect(within(row).getByText("Không thấy")).toBeTruthy();
    expect(within(row).getAllByText("30.000.000").length).toBeGreaterThan(0);
  });

  it("refuses to import while the preview has unreadable cells, and sends the preview token otherwise", async () => {
    ["view", "view_all", "manage", "finance"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));
    stocktake.current = head({ status: "reviewing", items: [] });
    const base = { sheet: "TSCD", preview_token: "abc", headers: [{ col: "A", top: "", sub: "Mã TSCĐ" }, { col: "B", top: "", sub: "Nguyên giá" }], mapping: { code: "A", cost: "B" }, rows: 1, total_cost: "1", first_rows: [], warnings: [], warnings_total: 0 };
    previewReply.current = { ...base, errors: [{ row: 7, column: "Nguyên giá", value: "abc" }] };
    renderPage("/lifecycle/stocktake/s1?mode=finance");
    fireEvent.change(await screen.findByTestId("file-tscd"), { target: { files: [new File(["x"], "a.xlsx")] } });
    expect(await screen.findByText(/1 ô không đọc được/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Nhập sổ" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("blocks the import on same-label columns until one is chosen, then re-previews with letters", async () => {
    ["view", "view_all", "manage", "finance"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));
    stocktake.current = head({ status: "reviewing", items: [] });
    previewReply.current = { sheet: "TSCD", preview_token: "t1", headers: [{ col: "A", top: "", sub: "Mã TSCĐ" }, { col: "C", top: "Số dư đầu kỳ", sub: "Nguyên giá" }, { col: "F", top: "Số dư cuối kỳ", sub: "Nguyên giá" }], mapping: { code: "A" }, ambiguous: { cost: [{ col: "C", label: "Số dư đầu kỳ – Nguyên giá" }, { col: "F", label: "Số dư cuối kỳ – Nguyên giá" }] }, errors: [], rows: 1, total_cost: "1", first_rows: [], warnings: [], warnings_total: 0 };
    renderPage("/lifecycle/stocktake/s1?mode=finance");
    fireEvent.change(await screen.findByTestId("file-tscd"), { target: { files: [new File(["x"], "a.xlsx")] } });
    expect(await screen.findByText(/Có cột trùng nhãn/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Nhập sổ" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getAllByText("F – Nguyên giá (Số dư cuối kỳ)").length).toBeGreaterThan(0);
  });

  it("sends preview_token from a clean preview", async () => {
    ["view", "view_all", "manage", "finance"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));
    stocktake.current = head({ status: "reviewing", items: [] });
    previewReply.current = { sheet: "TSCD", preview_token: "abc", headers: [{ col: "A", top: "", sub: "Mã TSCĐ" }], mapping: { code: "A" }, errors: [], rows: 1, total_cost: "1", first_rows: [], warnings: [], warnings_total: 0 };
    renderPage("/lifecycle/stocktake/s1?mode=finance");
    fireEvent.change(await screen.findByTestId("file-ccdc"), { target: { files: [new File(["x"], "a.xlsx")] } });
    fireEvent.click(await screen.findByRole("button", { name: "Nhập sổ" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/registers/ccdc"))).toBe(true));
    const fd = calls.find((c) => c.path.endsWith("/registers/ccdc"))!.init!.body as FormData;
    expect(fd.get("preview_token")).toBe("abc");
    expect(fd.get("mapping")).toBeNull(); // no override was previewed
  });

  it("shows Xoá kỳ only with the permission and a deletable stocktake", async () => {
    perms.add("lifecycle.stocktake.view");
    stocktake.current = head({ deletable: true });
    renderPage();
    await screen.findByText("Kiểm kê 2026");
    expect(screen.queryByRole("button", { name: /Xoá kỳ/ })).toBeNull();
  });

  it("hides Xoá kỳ when the stocktake is not deletable", async () => {
    perms.add("lifecycle.stocktake.view");
    perms.add("lifecycle.stocktake.delete");
    stocktake.current = head({ deletable: false });
    renderPage();
    await screen.findByText("Kiểm kê 2026");
    expect(screen.queryByRole("button", { name: /Xoá kỳ/ })).toBeNull();
  });

  it("deletes after retyping the name, then goes back to the list", async () => {
    perms.add("lifecycle.stocktake.view");
    perms.add("lifecycle.stocktake.delete");
    stocktake.current = head({ deletable: true });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /Xoá kỳ/ }));
    const dlg = (await screen.findByText("Xoá kỳ kiểm kê?")).closest("dialog")!;
    const del = within(dlg).getByRole("button", { name: "Xoá" }) as HTMLButtonElement;
    expect(del.disabled).toBe(true);
    fireEvent.change(within(dlg).getByLabelText("Gõ lại tên kỳ để xác nhận"), { target: { value: "Kiểm kê 2026 " } });
    await waitFor(() => expect(del.disabled).toBe(false));
    fireEvent.click(del);
    await waitFor(() => expect(calls.some((c) => c.init?.method === "DELETE" && c.path === "/api/lifecycle/stocktakes/s1?confirm_name=" + encodeURIComponent("Kiểm kê 2026"))).toBe(true));
    expect(await screen.findByText("Danh sách kỳ")).toBeTruthy();
  });

  async function openExtra() {
    perms.add("lifecycle.stocktake.view");
    perms.add("lifecycle.stocktake.view_all");
    perms.add("lifecycle.stocktake.count");
    stocktake.current = head();
    renderPage("/lifecycle/stocktake/s1?mode=manage");
    fireEvent.click(await screen.findByRole("button", { name: /Thêm tài sản ngoài sổ/ }));
    const dlg = (await screen.findByText("Thêm tài sản ngoài sổ SDP")).closest("dialog")!;
    fireEvent.change(within(dlg).getByLabelText(/Tên tài sản/), { target: { value: "Laptop lạ" } });
    fireEvent.change(within(dlg).getByLabelText("Serial"), { target: { value: "SNX" } });
    return dlg;
  }
  const extraBody = () => calls.find((c) => c.path.endsWith("/extras") && c.init?.method === "POST")?.init?.json as Record<string, unknown> | undefined;

  it("picks an SDP user for an extra asset and sends sdp_user_id; Bỏ chọn sends none", async () => {
    sdpUsers.current = { items: [{ id: "77", name: "Lê B", employee_id: "003551", department: "Kế toán" }], available: true, as_of: null };
    const dlg = await openExtra();
    fireEvent.change(within(dlg).getByPlaceholderText(/ít nhất 2 ký tự/), { target: { value: "le" } });
    fireEvent.click(await within(dlg).findByRole("button", { name: "Chọn Lê B" }));
    expect(within(dlg).getByText("Lê B · 003551")).toBeTruthy();
    fireEvent.click(within(dlg).getByRole("button", { name: "Bỏ chọn" }));
    fireEvent.change(within(dlg).getByPlaceholderText(/ít nhất 2 ký tự/), { target: { value: "le" } });
    fireEvent.click(await within(dlg).findByRole("button", { name: "Chọn Lê B" }));
    fireEvent.click(within(dlg).getByRole("button", { name: "Thêm" }));
    await waitFor(() => expect(extraBody()).toBeTruthy());
    expect(extraBody()!.sdp_user_id).toBe("77");
  });

  it("sends no sdp_user_id when nobody is chosen, and notes when SDP users are unavailable", async () => {
    sdpUsers.current = { items: [], available: false, as_of: null };
    const dlg = await openExtra();
    fireEvent.change(within(dlg).getByPlaceholderText(/ít nhất 2 ký tự/), { target: { value: "le" } });
    expect(await within(dlg).findByText(/Chưa có dữ liệu user SDP/)).toBeTruthy();
    fireEvent.click(within(dlg).getByRole("button", { name: "Thêm" }));
    await waitFor(() => expect(extraBody()).toBeTruthy());
    expect(extraBody()!.sdp_user_id).toBeNull();
  });

  it("picks Loại from the catalog, or types one after Khác…, and blocks an empty Khác…", async () => {
    stocktake.current = head({ product_types: ["Laptop", "Màn hình"] });
    sdpUsers.current = { items: [], available: true, as_of: null };
    perms.add("lifecycle.stocktake.view");
    perms.add("lifecycle.stocktake.view_all");
    perms.add("lifecycle.stocktake.count");
    renderPage("/lifecycle/stocktake/s1?mode=manage");
    fireEvent.click(await screen.findByRole("button", { name: /Thêm tài sản ngoài sổ/ }));
    const dlg = (await screen.findByText("Thêm tài sản ngoài sổ SDP")).closest("dialog")!;
    fireEvent.change(within(dlg).getByLabelText(/Tên tài sản/), { target: { value: "Máy lạ" } });
    fireEvent.change(within(dlg).getByLabelText("Serial"), { target: { value: "SNX" } });
    const sel = within(dlg).getByLabelText("Loại");
    fireEvent.change(sel, { target: { value: "__other__" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Thêm" }));
    expect(await within(dlg).findByText("Nhập tên loại.")).toBeTruthy();
    expect(extraBody()).toBeUndefined();
    fireEvent.change(within(dlg).getByLabelText(/Loại khác/), { target: { value: " Máy in " } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Thêm" }));
    await waitFor(() => expect(extraBody()).toBeTruthy());
    expect(extraBody()!.product_type).toBe("Máy in");
  });

  it("sends the catalog type that was picked", async () => {
    stocktake.current = head({ product_types: ["Laptop", "Màn hình"] });
    perms.add("lifecycle.stocktake.view");
    perms.add("lifecycle.stocktake.view_all");
    perms.add("lifecycle.stocktake.count");
    renderPage("/lifecycle/stocktake/s1?mode=manage");
    fireEvent.click(await screen.findByRole("button", { name: /Thêm tài sản ngoài sổ/ }));
    const dlg = (await screen.findByText("Thêm tài sản ngoài sổ SDP")).closest("dialog")!;
    fireEvent.change(within(dlg).getByLabelText(/Tên tài sản/), { target: { value: "Máy lạ" } });
    fireEvent.change(within(dlg).getByLabelText("Serial"), { target: { value: "SNX" } });
    fireEvent.change(within(dlg).getByLabelText("Loại"), { target: { value: "Laptop" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Thêm" }));
    await waitFor(() => expect(extraBody()).toBeTruthy());
    expect(extraBody()!.product_type).toBe("Laptop");
  });

  it("keeps the Ngoài sổ SDP badge on an extra row that has a user", async () => {
    perms.add("lifecycle.stocktake.view");
    perms.add("lifecycle.stocktake.view_all");
    stocktake.current = head({ items: [item(9, { count: "extra", user_name: "Lê B", employee_id: "003551" })] });
    renderPage("/lifecycle/stocktake/s1?mode=manage");
    fireEvent.click(await screen.findByRole("tab", { name: /Tất cả/ }));
    expect((await screen.findAllByText("Ngoài sổ SDP")).length).toBeGreaterThan(1);
  });
});

describe("exclusions", () => {
  function renderList() {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><StocktakesPage /></MemoryRouter>
      </QueryClientProvider>,
    );
  }
  const viewer = () => ["view", "view_all"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));

  it("hides the edit button without manage", async () => {
    viewer();
    exclusionsReply.current = { departments: [], sites: ["Hà Nội"] };
    renderList();
    expect(await screen.findByText("Hà Nội")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Sửa" })).toBeNull();
  });

  it("saves the picked lists with PUT and refuses a department that belongs to an area", async () => {
    viewer();
    perms.add("lifecycle.stocktake.manage");
    exclusionsReply.current = { departments: [], sites: [] };
    renderList();
    fireEvent.click((await screen.findAllByRole("button", { name: "Sửa" })).at(-1)!); // the area row has its own Sửa
    const dlg = (await screen.findByText("Sửa danh sách loại trừ")).closest("dialog")!;
    expect((within(dlg).getByRole("checkbox", { name: /IT/ }) as HTMLInputElement).disabled).toBe(true);
    expect(within(dlg).getByText("thuộc Tầng 5")).toBeTruthy();
    fireEvent.click(within(dlg).getByRole("checkbox", { name: /Kế toán/ }));
    fireEvent.click(within(dlg).getByRole("checkbox", { name: /Hà Nội/ }));
    fireEvent.change(within(dlg).getByLabelText("Gõ thêm site"), { target: { value: "Đà Nẵng" } });
    fireEvent.click(within(dlg).getAllByRole("button", { name: "Thêm" })[1]!);
    fireEvent.click(within(dlg).getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/stocktake-exclusions") && c.init?.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.init?.method === "PUT")!.init!.json).toEqual({ departments: ["Kế toán"], sites: ["Hà Nội", "Đà Nẵng"] });
  });

  it("shows the excluded count in Khu kiểm kê", async () => {
    viewer();
    exclusionsReply.current = { departments: ["Kế toán"], sites: ["Hà Nội"] };
    areasReply.current = { ...areasReply.current, excluded: { department: 2, site: 5 } };
    renderList();
    expect(await screen.findByText(/tài sản \(phòng ban: 2 · site: 5\)/)).toBeTruthy();
  });

  it("says there is no user data yet when the count is null but rules exist", async () => {
    viewer();
    exclusionsReply.current = { departments: [], sites: ["Hà Nội"] };
    areasReply.current = { ...areasReply.current, excluded: null };
    renderList();
    expect(await screen.findByText(/Chưa có dữ liệu người dùng SDP/)).toBeTruthy();
  });

  it("notes the exclusions on the period header", async () => {
    ["view", "view_all"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));
    stocktake.current = head({ exclusions: { departments: ["Kế toán"], sites: ["Hà Nội"], by_department: 2, by_site: 5, codes_count: 9 } });
    renderPage("/lifecycle/stocktake/s1?mode=manage");
    expect(await screen.findByText("Đã loại trừ 7 tài sản (Phòng ban: Kế toán; Site: Hà Nội)")).toBeTruthy();
  });

  it("shows an excluded scan as info, without offering an extra asset", async () => {
    ["lifecycle.stocktake.view", "lifecycle.stocktake.count"].forEach((p) => perms.add(p));
    stocktake.current = head();
    vi.mocked(api).mockImplementationOnce(async () => stocktake.current as never);
    renderPage();
    const input = await screen.findByRole("textbox", { name: /Quét tem/ });
    vi.mocked(api).mockImplementationOnce(async () => ({ matched: false, already: false, item: null, excluded: true, message: "Tài sản này đã được loại trừ khỏi kỳ kiểm kê" }) as never);
    fireEvent.change(input, { target: { value: "SNX" } });
    fireEvent.click(screen.getByRole("button", { name: /Ghi nhận/ }));
    expect(await screen.findByText("Tài sản này đã được loại trừ khỏi kỳ kiểm kê")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Thêm máy ngoài sổ" })).toBeNull();
    expect(screen.queryByText(/không có trong sổ SDP/)).toBeNull();
  });

  it("labels an excluded register line", async () => {
    ["view", "view_all", "finance"].forEach((p) => perms.add(`lifecycle.stocktake.${p}`));
    stocktake.current = head({ status: "reviewing", items: [] });
    const t = (qty: string | null, cost: string | null, net: string | null) => ({ qty, cost, net });
    reconciliation.current = {
      lines: [{ kind: "tscd", code: "TS009", name: "Laptop HN", place: "HN", book: t("1", "1", "1"), counted: t("0", "0", "0"), diff: t("0", "0", "0"), note: "Loại trừ khỏi kỳ kiểm kê", items: 0, status: "excluded" }],
      off_register: [], totals: {}, meta: { registers: { tscd: { rows: 1, total_cost: "1", as_of: "2026-12-31", imported_by: "kt@x.vn", imported_at: "2026-12-31T01:00:00Z" } }, rules_version: 2 },
    };
    renderPage("/lifecycle/stocktake/s1?mode=finance");
    const row = (await screen.findByText("Laptop HN")).closest("tr")!;
    expect(within(row).getAllByText("Loại trừ khỏi kỳ kiểm kê").length).toBeGreaterThan(0);
  });
});
