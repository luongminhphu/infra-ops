import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: () => true, me: { nav: [] } }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { SettingsPage } from "./SettingsPage";

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const LISTS = ["asset_product_types", "sdp_closed_statuses", "sdp_cancelled_statuses", "biostar_excluded_groups", "hr_review_to", "hr_review_cc", "device_tiers", "allocation_standard", "ad_ou_map", "naming_order", "stock_sites", "biostar_access_group_ids", "biostar_sources"];
const values = (extra: object = {}) => ({
  ...Object.fromEntries(LISTS.map((k) => [k, []])),
  rtr_requester_name: "RTR",
  reviewer_name: "",
  microsoft_enabled: false,
  dry_run_enabled: false,
  allocation_matrix: { cells: [], levels: [], devices: [] },
  change_type_map: {},
  field_labels: {},
  transfer_new_labels: {},
  transfer_old_labels: {},
  ...extra,
});
const settings = (extra?: object) => ({ values: values(extra), profiles: [], field_titles: { band: "Band" }, default_labels: { band: "Band" } });

function setup(path = "/", extra?: object) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (url.includes("/lifecycle/settings") && !url.includes("stock") ? json(settings(extra)) : json({ items: [], errors: [], sites: [], no_site: 0, user_groups: [], access_groups: [] }))));
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}><SettingsPage /></MemoryRouter>
    </QueryClientProvider>,
  );
}
const putBody = () => JSON.parse(((vi.mocked(fetch).mock.calls.find((c) => (c[1] as RequestInit | undefined)?.method === "PUT")![1] as RequestInit).body as string));

afterEach(() => vi.unstubAllGlobals());

describe("lifecycle settings tabs", () => {
  it("opens the tab named in ?tab=", async () => {
    setup("/?tab=documents");
    expect(await screen.findByLabelText("Người kiểm tra (Nội dung B)")).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Biên bản & email HR/ }).getAttribute("aria-selected")).toBe("true");
  });

  it("keeps typed values across tabs, marks the tab dirty and enables Hoàn tác only then", async () => {
    setup();
    const undo = await screen.findByRole("button", { name: "Hoàn tác thay đổi" });
    expect((undo as HTMLButtonElement).disabled).toBe(true);
    await userEvent.click(screen.getByRole("tab", { name: /Biên bản & email HR/ }));
    await userEvent.type(screen.getByLabelText("Người kiểm tra (Nội dung B)"), "Bình");
    await userEvent.click(screen.getByRole("tab", { name: /Chung/ }));
    expect(screen.getByText(/Có thay đổi chưa lưu/)).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Biên bản & email HR.*có thay đổi chưa lưu/ })).toBeTruthy();
    expect((screen.getByRole("button", { name: "Hoàn tác thay đổi" }) as HTMLButtonElement).disabled).toBe(false);
    await userEvent.click(screen.getByRole("tab", { name: /Biên bản & email HR/ }));
    expect((screen.getByLabelText("Người kiểm tra (Nội dung B)") as HTMLInputElement).value).toBe("Bình");
    await userEvent.click(screen.getByRole("button", { name: "Hoàn tác thay đổi" }));
    expect((screen.getByLabelText("Người kiểm tra (Nội dung B)") as HTMLInputElement).value).toBe("");
  });

  it("saves the same payload as before, edits from several tabs included", async () => {
    setup();
    await userEvent.click(await screen.findByRole("tab", { name: /Biên bản & email HR/ }));
    await userEvent.type(screen.getByLabelText("Gửi đến (To)"), "hr@x.vn, b@x.vn");
    await userEvent.click(screen.getByRole("tab", { name: /Chung/ }));
    await userEvent.click(screen.getByRole("button", { name: "Lưu cấu hình" }));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some((c) => (c[1] as RequestInit | undefined)?.method === "PUT")).toBe(true));
    const body = putBody();
    expect(body).toEqual({ ...values(), hr_review_to: ["hr@x.vn", "b@x.vn"] }); // same fields and shape as before the tab split
    expect(body.rtr_requester_name).toBe("RTR");
  });

  it("hides the Microsoft details while the integration is off", async () => {
    setup("/?tab=microsoft");
    expect(await screen.findByText(/Đang tắt: các bước AD/)).toBeTruthy();
    expect(screen.queryByLabelText("Tên miền UPN")).toBeNull();
    await userEvent.click(screen.getByRole("switch", { name: /Bật tích hợp Microsoft/ }));
    expect(screen.getByLabelText("Tên miền UPN")).toBeTruthy();
  });
});
