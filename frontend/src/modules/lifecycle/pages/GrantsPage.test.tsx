import { render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const perms = new Set<string>();
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.has(p) }) }));
const api = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api, errorMessage: String, errorDetails: String }));

import { GrantsPage } from "./GrantsPage";
import { slugKey, type GrantType } from "./grantsShared";

window.matchMedia ??= (() => ({ matches: false, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;

HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };

const mk = (key: GrantType["key"], name: string, approvals: [string, string][], evidence: [string, string, GrantType["evidence"][0]["auto"]][]): GrantType => ({
  key, name, summary: `Tóm tắt ${name}`, recipients: "Người nhận", requester: "HRD", scope: "Phạm vi", basis: "Căn cứ",
  approvals: approvals.map(([k, label]) => ({ key: k, label })), escalation: "", source: "Kho", fa_impact: "Sổ",
  evidence: evidence.map(([k, label, auto]) => ({ key: k, label, auto })),
});
const TYPES: GrantType[] = [
  mk("onboarding", "Onboarding", [["hrd", "HRD xác nhận RTR"]], [["rtr", "RTR hợp lệ", "request"]]),
  mk("transfer", "Điều chuyển", [["hrd", "HRD"]], []),
  mk("adhoc", "Bổ sung", [["fh", "Function Head"]], [["ticket", "Ticket", "none"]]),
  mk("replacement", "Thay thế", [["itm", "IT Manager"]], [["tech", "Phiếu đánh giá", "none"]]),
  mk("utilization", "Tận dụng", [], []),
  mk("exception", "Ngoại lệ", [["ceo", "Giám đốc điều hành"]], [["quote", "Báo giá", "none"]]),
];
const item = (key: string, label: string, over: object = {}) => ({ key, label, auto: null, done: false, via: "none", by: null, note: "", ...over });
const MOVE = {
  id: 7, at: "2026-12-02T03:00:00+00:00", direction: "handover", asset: { id: "a1", name: "Laptop Dell", tag: "TAG1", fa_code: "FA1" },
  employee_id: "003551", person_name: "An", source: "job", request_ref: "RTR-1", type_key: "onboarding", type_auto: true, type_name: null,
  status: { complete: false, missing: 2, frozen: false, items: [item("approval:hrd", "HRD xác nhận RTR"), item("evidence:rtr", "RTR hợp lệ", { auto: "request" })] },
  reconciled_by: null, reconciled_at: null, reconcile_note: null,
};
const DONE = { ...MOVE, id: 8, reconciled_by: "fin@x", reconciled_at: "2026-12-03T03:00:00+00:00", type_name: "Onboarding", status: { complete: true, missing: 0, frozen: true, items: [] } };
const LEDGER = { items: [MOVE, DONE], summary: { total: 2, complete: 1, missing: 1, unclassified: 0, unreconciled: 1, new_after_reconcile: 0 }, truncated: false, ledger_warning: null as string | null };

let ledger = LEDGER;
beforeEach(() => {
  perms.clear();
  perms.add("lifecycle.grant.view");
  ledger = LEDGER;
  api.mockReset();
  api.mockImplementation(async (path: string) => {
    if (path.endsWith("/policy")) return { policy: { types: TYPES }, is_default: true, updated_by: null };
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

describe("slugKey", () => {
  it("strips accents and keeps keys unique", () => {
    expect(slugKey("Biên bản đã ký!", new Set())).toBe("bien_ban_da_ky");
    expect(slugKey("Biên bản đã ký", new Set(["bien_ban_da_ky"]))).toBe("bien_ban_da_ky_2");
    expect(slugKey("???", new Set())).toBe("muc");
  });
});

describe("Matrix tab", () => {
  it("renders the 6 types and the view switch hides columns", async () => {
    mount();
    const group = await screen.findByRole("group", { name: "Loại cấp phát" });
    expect(within(group).getAllByRole("button")).toHaveLength(6);
    expect(screen.getByRole("columnheader", { name: "Căn cứ cấp" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Finance" }));
    expect(screen.queryByRole("columnheader", { name: "Căn cứ cấp" })).toBeNull();
    expect(screen.getByRole("columnheader", { name: "Phê duyệt" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "IT Helpdesk" }));
    expect(screen.queryByRole("columnheader", { name: "Phê duyệt" })).toBeNull();
    expect(screen.getByRole("button", { name: "IT Helpdesk" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("hides the edit button without the manage permission", async () => {
    mount();
    await screen.findByRole("group", { name: "Loại cấp phát" });
    expect(screen.queryByRole("button", { name: /Sửa ma trận/ })).toBeNull();
  });

  it("saves a renamed item (old key kept) and a new approval (slug key)", async () => {
    perms.add("lifecycle.grant.manage");
    mount();
    await userEvent.click(await screen.findByRole("button", { name: /Sửa ma trận/ }));
    const dlg = await screen.findByRole("dialog");
    const label = within(dlg).getByLabelText("Phê duyệt 1");
    await userEvent.clear(label);
    await userEvent.type(label, "HRD duyệt RTR");
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm phê duyệt" }));
    await userEvent.type(within(dlg).getByLabelText("Phê duyệt 2"), "Giám đốc IT");
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    const [path, init] = calls("PUT")[0]!;
    expect(path).toBe("/api/lifecycle/grants/policy");
    const first = init.json.types[0];
    expect(init.json.types).toHaveLength(6);
    expect(first.approvals).toEqual([{ key: "hrd", label: "HRD duyệt RTR" }, { key: "giam_doc_it", label: "Giám đốc IT" }]);
  });

  it("blocks saving an empty label", async () => {
    perms.add("lifecycle.grant.manage");
    mount();
    await userEvent.click(await screen.findByRole("button", { name: /Sửa ma trận/ }));
    const dlg = await screen.findByRole("dialog");
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm phê duyệt" }));
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    expect(calls("PUT")).toHaveLength(0);
    expect(within(dlg).getByLabelText("Phê duyệt 2").getAttribute("aria-invalid")).toBe("true");
  });
});

describe("Classify tab", () => {
  const answer = async (...a: ("Có" | "Không")[]) => {
    for (const v of a) await userEvent.click(screen.getAllByRole("button", { name: new RegExp(`^${v}:`) })[0]!);
  };
  it("Không, Không, Có gives Thay thế", async () => {
    mount("/lifecycle/grants?tab=classify");
    await screen.findByText("Câu hỏi");
    await answer("Không", "Không", "Có");
    expect(screen.getByRole("heading", { name: "Kết quả: Thay thế" })).toBeTruthy();
    expect(screen.getByText("IT Manager")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /SDP/ })).toBeNull();
  });
  it("all Không gives Ngoại lệ and Làm lại resets", async () => {
    mount("/lifecycle/grants?tab=classify");
    await screen.findByText("Câu hỏi");
    await answer("Không", "Không", "Không", "Không", "Không");
    expect(screen.getByRole("heading", { name: "Kết quả: Ngoại lệ" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Làm lại/ }));
    expect(screen.queryByRole("heading", { name: /Kết quả/ })).toBeNull();
  });
});

describe("Reconcile tab", () => {
  it("renders rows and summary; reconciled row has no Select", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/lifecycle/grants?tab=reconcile");
    expect(await screen.findAllByText("Laptop Dell")).toHaveLength(2);
    expect(screen.getByText("Chưa đối soát", { selector: "dd ~ *, dt" })).toBeTruthy();
    expect(screen.getAllByRole("combobox", { name: /Loại cấp phát/ })).toHaveLength(1);
    expect(screen.getByText("Đã đối soát")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Đánh dấu đã đối soát/ })).toBeNull();
  });

  it("classify Select sends PUT type", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/lifecycle/grants?tab=reconcile");
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: /Loại cấp phát/ }), "replacement");
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]).toEqual(["/api/lifecycle/grants/movements/7/type", { method: "PUT", json: { type_key: "replacement" } }]);
  });

  it("manual tick of an automatic item requires a note", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/lifecycle/grants?tab=reconcile");
    await userEvent.click((await screen.findAllByRole("button", { name: /(chi tiết|chưa phân loại).*Laptop Dell/ }))[0]!);
    const dlg = await screen.findByRole("dialog");
    await userEvent.click(within(dlg).getByRole("button", { name: "Đã có: RTR hợp lệ" }));
    expect(calls("PUT")).toHaveLength(0);
    expect(within(dlg).getByLabelText(/Ghi chú: RTR hợp lệ/).getAttribute("aria-invalid")).toBe("true");
    await userEvent.type(within(dlg).getByLabelText(/Ghi chú: RTR hợp lệ/), "INC-9");
    await userEvent.click(within(dlg).getByRole("button", { name: "Đã có: RTR hợp lệ" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]).toEqual(["/api/lifecycle/grants/movements/7/checks/evidence%3Artr", { method: "PUT", json: { done: true, note: "INC-9" } }]);
  });

  it("reconcile needs the permission, a note for missing rows, and posts ids", async () => {
    perms.add("lifecycle.grant.reconcile");
    mount("/lifecycle/grants?tab=reconcile");
    await userEvent.click(await screen.findByRole("checkbox", { name: /Chọn dòng Laptop Dell/ }));
    await userEvent.click(screen.getByRole("button", { name: /Đánh dấu đã đối soát/ }));
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText(/1 dòng chưa đủ/)).toBeTruthy();
    await userEvent.click(within(dlg).getByRole("button", { name: "Đánh dấu đã đối soát" }));
    expect(calls("POST")).toHaveLength(0);
    await userEvent.type(within(dlg).getByLabelText(/Ghi chú/), "Đã có ticket");
    await userEvent.click(within(dlg).getByRole("button", { name: "Đánh dấu đã đối soát" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(calls("POST")[0]).toEqual(["/api/lifecycle/grants/reconcile", { method: "POST", json: { ids: [7], note: "Đã có ticket" } }]);
  });

  it("shows the ledger warning and the new-rows banner", async () => {
    ledger = { ...LEDGER, ledger_warning: "Không ghi được sổ bàn giao – xem log.", summary: { ...LEDGER.summary, new_after_reconcile: 3 } };
    mount("/lifecycle/grants?tab=reconcile");
    expect(await screen.findByText(/Lần đồng bộ gần nhất chưa ghi được sổ bàn giao: Không ghi được/)).toBeTruthy();
    expect(screen.getByText("Có 3 dòng mới sau lần đối soát gần nhất của kỳ này.")).toBeTruthy();
    expect(screen.getAllByRole("status").length).toBeGreaterThanOrEqual(2);
  });

  it("changing the type of a row with manual ticks asks first", async () => {
    perms.add("lifecycle.grant.classify");
    const ticked = { ...MOVE, status: { ...MOVE.status, items: [item("approval:hrd", "HRD xác nhận RTR", { done: true, via: "manual", by: "x" })] } };
    ledger = { ...LEDGER, items: [ticked] };
    mount("/lifecycle/grants?tab=reconcile");
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: /Loại cấp phát/ }), "replacement");
    expect(calls("PUT")).toHaveLength(0);
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText("Đổi loại sẽ xoá 1 mục đã xác nhận.")).toBeTruthy();
    await userEvent.click(within(dlg).getByRole("button", { name: "Đổi loại" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
  });

  it("a frozen row shows its stored type name", async () => {
    mount("/lifecycle/grants?tab=reconcile");
    await screen.findAllByText("Laptop Dell");
    expect(screen.getAllByText("Onboarding").length).toBeGreaterThan(0);
  });

  it("shows the empty state", async () => {
    ledger = { ...LEDGER, items: [], summary: { total: 0, complete: 0, missing: 0, unclassified: 0, unreconciled: 0, new_after_reconcile: 0 } };
    mount("/lifecycle/grants?tab=reconcile");
    expect(await screen.findByText("Chưa có lần bàn giao / thu hồi nào trong kỳ")).toBeTruthy();
  });
});
