import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api: apiMock, errorMessage: String, errorDetails: String }));
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: () => true }) }));

import { StockSitesPicker } from "./SettingsPage";
import { StockPage } from "./StockPage";
import { AssetPicker } from "./JobStepPanels";

const wrap = (ui: React.ReactNode) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter>{ui}</MemoryRouter>
  </QueryClientProvider>
);

describe("StockSitesPicker", () => {
  beforeEach(() => apiMock.mockReset());
  it("lists the seen sites with counts, ticks the configured ones and reports the choice", async () => {
    apiMock.mockResolvedValue({ as_of: "2026-11-28T01:00:00Z", sites: [{ name: "HN SITE", count: 3 }, { name: "HO SITE", count: 12 }], no_site: 2 });
    const onChange = vi.fn();
    render(wrap(<StockSitesPicker value={["ho site"]} onChange={onChange} />));
    const ho = (await screen.findByRole("checkbox", { name: /HO SITE/ })) as HTMLInputElement;
    expect(ho.checked).toBe(true); // matched without case
    expect(screen.getByText(/12 tài sản kho/)).toBeTruthy();
    expect(screen.getByText(/2 tài sản kho chưa có site/)).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: /HN SITE/ }));
    expect(onChange).toHaveBeenCalledWith(["ho site", "HN SITE"]);
    fireEvent.click(ho);
    expect(onChange).toHaveBeenLastCalledWith([]);
  });
  it("says the filter is off when nothing is ticked", async () => {
    apiMock.mockResolvedValue({ as_of: null, sites: [{ name: "HO SITE", count: 1 }], no_site: 0 });
    render(wrap(<StockSitesPicker value={[]} onChange={vi.fn()} />));
    expect(await screen.findByText(/Đang tắt/)).toBeTruthy();
  });
});

describe("StockPage out-of-scope line", () => {
  const stock = (extra: object) => ({
    as_of: "2026-11-28T01:00:00Z", items: [], can: { manage: true, dispose: false },
    states: { in_store: "In Store", pending: "Expired", disposed: "Disposed", inventory: "Inventory", in_repair: "In Repair" },
    stock_sites: ["HO SITE"], out_of_scope: { count: 0, held: 0, items: [] }, ...extra,
  });
  const alloc = { as_of: "2026-11-28T01:00:00Z", stock: [], requests: [], bands: [], matrix: false, no_band: 0, stock_sites: ["HO SITE"], out_of_scope: { count: 0, held: 0 } };
  const serve = (s: object) => apiMock.mockImplementation((...args: unknown[]) => Promise.resolve(String(args[0]).includes("/stock") ? s : alloc));
  beforeEach(() => apiMock.mockReset());
  it("shows how many stock assets are outside the sites, and how many are held for a Job", async () => {
    serve(stock({ out_of_scope: { count: 2, held: 1, items: [{ id: "a4", name: "PC", asset_tag: "PC0001", serial: null, product: "Dell", product_type: "Workstation", site: "HN SITE", status: "new" }, { id: "a5", name: "MN", asset_tag: "MN0005", serial: null, product: "Dell", product_type: "Monitor", site: null, status: "new" }] } }));
    render(wrap(<StockPage />));
    expect(await screen.findByText(/2 tài sản ở kho ngoài phạm vi \(HO SITE\) hoặc chưa có site/)).toBeTruthy();
    expect(screen.getByText(/1 tài sản đang giữ cho Job/)).toBeTruthy();
    expect(screen.getByText("Chưa có site")).toBeTruthy();
  });
  it("shows no line when the filter is off", async () => {
    serve(stock({ stock_sites: [], out_of_scope: { count: 0, held: 0, items: [] } }));
    render(wrap(<StockPage />));
    await screen.findByText(/Theo dữ liệu đồng bộ/);
    expect(screen.queryByText(/ngoài phạm vi/)).toBeNull();
  });
});

describe("AssetPicker empty state", () => {
  beforeAll(() => {
    // jsdom lacks the native <dialog> methods used by core Dialog.
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  });
  beforeEach(() => apiMock.mockReset());
  it("names the stock sites when nothing is pickable", async () => {
    apiMock.mockResolvedValue({ items: [], total: 0, as_of: null, types: [], stock_sites: ["HO SITE"] });
    render(wrap(<AssetPicker open onClose={vi.fn()} selected={[]} onPick={vi.fn()} />));
    expect(await screen.findByText(/Chỉ tài sản In Store thuộc site HO SITE chọn được/)).toBeTruthy();
  });
});
