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
import { slugKey, type GrantPolicy, type GrantType } from "./grantsShared";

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

describe("slugKey", () => {
  it("strips accents and keeps keys unique", () => {
    expect(slugKey("Biên bản đã ký!", new Set())).toBe("bien_ban_da_ky");
    expect(slugKey("Biên bản đã ký", new Set(["bien_ban_da_ky"]))).toBe("bien_ban_da_ky_2");
    expect(slugKey("???", new Set())).toBe("muc");
  });
  it("caps the key length, suffix included", () => {
    const long = "x".repeat(50);
    const k = slugKey(long, new Set(), 32);
    expect(k).toHaveLength(32);
    expect(slugKey(long, new Set([k]), 32)).toHaveLength(32);
  });
});

describe("Matrix tab", () => {
  it("renders the 9 device columns with their group label", async () => {
    mount();
    const list = await screen.findByRole("list", { name: "Danh mục thiết bị" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(9);
    expect(within(list).getAllByText("Giá trị lớn")).toHaveLength(2);
    expect(within(list).getAllByText("Thông thường")).toHaveLength(7);
    expect(screen.queryByRole("link", { name: /Ma trận cấp phát thiết bị/ })).toBeNull();
  });

  it("links to the device settings only with the settings permission", async () => {
    perms.add("lifecycle.settings.manage");
    mount();
    const link = await screen.findByRole("link", { name: /Ma trận cấp phát thiết bị/ });
    expect(link.getAttribute("href")).toBe("/lifecycle/settings?tab=devices");
  });

  it("opens the read-only level matrix from the Adhoc/Exception split", async () => {
    mount();
    await userEvent.click(within(await screen.findByRole("group", { name: /^Phân biệt/ })).getByRole("button"));
    const dlg = await screen.findByRole("dialog", { name: /Ma trận phân cấp nhân viên \(chỉ xem\)/ });
    const table = within(dlg).getByRole("table", { name: /Thiết bị được cấp theo từng cấp bậc/ });
    expect(within(table).getByRole("rowheader", { name: /Manager/ })).toBeTruthy();
    expect(within(table).getByRole("columnheader", { name: /PC.*Giá trị lớn/ })).toBeTruthy();
    expect(within(table).getByText("PC - Performance")).toBeTruthy();
    expect(within(table).getAllByText("Chỉ máy cũ")).toHaveLength(1);
    expect(within(table).getAllByText("Không cấp")).toHaveLength(1);
    expect(within(dlg).getByText(/Chưa lưu ma trận/)).toBeTruthy();
    expect(within(dlg).queryByRole("link")).toBeNull();
  });

  it("level matrix links to the settings only with the settings permission", async () => {
    perms.add("lifecycle.settings.manage");
    mount();
    await userEvent.click(within(await screen.findByRole("group", { name: /^Phân biệt/ })).getByRole("button"));
    const dlg = await screen.findByRole("dialog", { name: /Ma trận phân cấp nhân viên/ });
    expect(within(dlg).getByRole("link").getAttribute("href")).toBe("/lifecycle/settings?tab=devices");
  });

  it("builds 3 lanes and 7 cards from the policy; picking a card shows its flow and approvals", async () => {
    mount();
    expect(await screen.findAllByRole("group", { name: /^Làn / })).toHaveLength(3);
    const cards = screen.getAllByRole("group", { name: /^Làn / }).flatMap((g) => within(g).getAllByRole("button"));
    expect(cards.filter((b) => /^(A|B|C)\d/.test(b.textContent ?? ""))).toHaveLength(7);
    await userEvent.click(screen.getByRole("button", { name: /A2.*Mua mới Onboard/ }));
    expect(screen.getByRole("button", { name: /A2.*Mua mới Onboard/ }).getAttribute("aria-expanded")).toBe("true");
    const flow = screen.getByRole("list", { name: "Quy trình" });
    expect(within(flow).getByText("Head of IT duyệt")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /A1.*Cấp từ kho/ }));
    expect(screen.getByText("Không cần phê duyệt mua sắm")).toBeTruthy();
  });

  it("says 'Phân loại thiết bị', shows summaries and no 'Điều kiện:' line", async () => {
    mount();
    await screen.findAllByRole("group", { name: /^Làn / });
    expect(screen.getAllByText("Phân loại thiết bị").length).toBeGreaterThan(0);
    expect(screen.queryByText(/Tự nhận theo loại thiết bị/)).toBeNull();
    expect(screen.queryByText(/Điều kiện:/)).toBeNull();
    expect(screen.queryByRole("list", { name: /^Tình huống làn/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /A2.*Mua mới Onboard/ }));
    expect(screen.getByText("Áp dụng khi: Khi A2 xảy ra")).toBeTruthy();
  });

  it("matrix table: 7 rows + 3 group rows, Có/Không/– cells, clicking a row selects it", async () => {
    mount();
    await userEvent.click(await screen.findByRole("button", { name: /Xem dạng bảng/ }));
    const table = within(await screen.findByRole("region", { name: "Bảng ma trận cấp phát" })).getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(1 + 3 + 7);
    const a2 = within(table).getByRole("button", { name: "A2" }).closest("tr")!;
    expect(within(a2).getByText("Không")).toBeTruthy();
    expect(within(a2).getAllByText("Có")).toHaveLength(1);
    expect(within(a2).getAllByText("Không xét")).toHaveLength(3);
    await userEvent.click(within(table).getByRole("button", { name: "C1" }));
    expect(within(table).getByRole("button", { name: "C1" }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Áp dụng khi: Khi C1 xảy ra")).toBeTruthy();
  });

  it("hides the edit button without the manage permission", async () => {
    mount();
    await screen.findAllByRole("group", { name: /^Làn / });
    expect(screen.queryByRole("button", { name: /Sửa ma trận/ })).toBeNull();
  });

  it("an unknown context does not crash the tree", async () => {
    const odd = { ...POLICY_OUT, policy: { ...POLICY, types: [...POLICY.types.slice(0, 1), { ...POLICY.types[1]!, context: "zzz" }] } };
    api.mockImplementation(async (path: string) => (path.endsWith("/policy") ? odd : {}));
    mount();
    expect(await screen.findAllByRole("group", { name: /^Làn / })).toHaveLength(1);
  });
});

describe("Warnings", () => {
  const withOut = (over: object) => api.mockImplementation(async (path: string) => (path.endsWith("/policy") ? { ...POLICY_OUT, ...over } : {}));

  it("warns about valuable labels that match no device column (matrix tab and editor)", async () => {
    withOut({ unknown_value_devices: ["Máy chiếu"] });
    perms.add("lifecycle.grant.manage");
    mount();
    expect(await screen.findByText(/Nhãn giá trị lớn không còn khớp cột nào.*Máy chiếu/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Sửa ma trận/ }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("tab", { name: /Câu hỏi, ngữ cảnh/ }));
    expect(within(screen.getByRole("dialog")).getByText(/Nhãn giá trị lớn không còn khớp cột nào.*Máy chiếu/)).toBeTruthy();
  });

  it("flags a shadowed situation in the tree and the editor list", async () => {
    const [a1, a2, ...rest] = POLICY.types;
    const b: GrantType = { ...a2!, key: "a3", code: "A3", name: "Bị che", when: [...a1!.when, { question: "valuable", answer: true }] };
    withOut({ policy: { ...POLICY, types: [a1!, a2!, b, ...rest] } });
    perms.add("lifecycle.grant.manage");
    mount();
    expect(await screen.findByText("Bị A1 che")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Sửa ma trận/ }));
    expect(within(await screen.findByRole("dialog")).getByRole("img", { name: "Bị A1 che" })).toBeTruthy();
  });
});

describe("Editor", () => {
  const open = async () => {
    perms.add("lifecycle.grant.manage");
    mount();
    await userEvent.click(await screen.findByRole("button", { name: /Sửa ma trận/ }));
    return screen.findByRole("dialog");
  };

  it("adds a situation with a condition: PUT has a slug key and the new one last", async () => {
    const dlg = await open();
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm tình huống" }));
    await userEvent.type(within(dlg).getByLabelText(/Mã hiển thị/), "B3");
    await userEvent.type(within(dlg).getByLabelText(/Tên tình huống/), "Cấp thêm màn hình");
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm điều kiện" }));
    await userEvent.selectOptions(within(dlg).getByLabelText("Câu hỏi điều kiện 1"), "within_standard");
    await userEvent.click(within(dlg).getByRole("button", { name: "Không" }));
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm phê duyệt" }));
    await userEvent.type(within(dlg).getByLabelText("Phê duyệt 1"), "Giám đốc IT");
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    const [path, init] = calls("PUT")[0]!;
    expect(path).toBe("/api/lifecycle/grants/policy");
    expect(init.json.types).toHaveLength(8);
    const added = init.json.types[7];
    expect(added).toMatchObject({ key: "cap_them_man_hinh", code: "B3", context: "a", when: [{ question: "within_standard", answer: false }] });
    expect(added.approvals).toEqual([{ key: "giam_doc_it", label: "Giám đốc IT" }]);
    expect(init.json.types[0].key).toBe("a1");
    expect(init.json.value_devices).toEqual(["PC", "Laptop"]);
  });

  it("sends the 'Áp dụng khi' summary", async () => {
    const dlg = await open();
    const f = within(dlg).getByLabelText(/Áp dụng khi/);
    await userEvent.clear(f);
    await userEvent.type(f, "Mô tả mới");
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]![1].json.types[0].summary).toBe("Mô tả mới");
  });

  it("moves a situation up inside its context", async () => {
    const dlg = await open();
    await userEvent.click(within(dlg).getByRole("button", { name: "Lên: A2" }));
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]![1].json.types.slice(0, 2).map((t: GrantType) => t.key)).toEqual(["a2", "a1"]);
  });

  it("blocks saving an empty name and does not allow removing a question in use", async () => {
    const dlg = await open();
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm tình huống" }));
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    expect(calls("PUT")).toHaveLength(0);
    expect(within(dlg).getByLabelText(/Tên tình huống/).getAttribute("aria-invalid")).toBe("true");
    await userEvent.click(within(dlg).getByRole("tab", { name: /Câu hỏi, ngữ cảnh/ }));
    expect((within(dlg).getByRole("button", { name: "Xoá câu hỏi 1" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm câu hỏi" }));
    expect((within(dlg).getByRole("button", { name: "Xoá câu hỏi 6" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("blocks a duplicate display code", async () => {
    const dlg = await open();
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm tình huống" }));
    await userEvent.type(within(dlg).getByLabelText(/Mã hiển thị/), "a1");
    await userEvent.type(within(dlg).getByLabelText(/Tên tình huống/), "Trùng mã");
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    expect(calls("PUT")).toHaveLength(0);
    expect(within(dlg).getByText("Mã đã dùng ở tình huống khác")).toBeTruthy();
  });

  it("caps new situation keys at 32 characters", async () => {
    const dlg = await open();
    await userEvent.click(within(dlg).getByRole("button", { name: "Thêm tình huống" }));
    await userEvent.type(within(dlg).getByLabelText(/Mã hiển thị/), "Z9");
    await userEvent.type(within(dlg).getByLabelText(/Tên tình huống/), "Một tình huống có tên dài hơn ba mươi hai ký tự");
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]![1].json.types[7].key.length).toBeLessThanOrEqual(32);
  });

  it("asks before saving when a saved situation was removed, and warns about orphaned rows", async () => {
    api.mockImplementation(async (path: string, init?: { method?: string }) =>
      path.endsWith("/policy") ? (init?.method === "PUT" ? { ...POLICY_OUT, orphaned: { b2: 3 } } : POLICY_OUT) : {},
    );
    const dlg = await open();
    await userEvent.click(within(dlg).getByRole("button", { name: /^B2/ }));
    await userEvent.click(within(dlg).getByRole("button", { name: "Xoá tình huống" }));
    await userEvent.click(within(screen.getAllByRole("dialog").at(-1)!).getByRole("button", { name: "Xoá tình huống" }));
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    expect(calls("PUT")).toHaveLength(0);
    const confirm = screen.getAllByRole("dialog").at(-1)!;
    expect(within(confirm).getByText(/Các tình huống sẽ bị xoá: B2/)).toBeTruthy();
    await userEvent.click(within(confirm).getByRole("button", { name: "Lưu ma trận" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    await waitFor(() => expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining("3 dòng chưa đối soát")));
  });

  it("notes the onboard auto situation and warns when deleting it", async () => {
    const stock = { ...POLICY, types: [{ ...POLICY.types[0]!, key: "a1_stock" }, ...POLICY.types.slice(1)] };
    api.mockImplementation(async (path: string) => (path.endsWith("/policy") ? { ...POLICY_OUT, policy: stock } : {}));
    const dlg = await open();
    expect(within(dlg).getByText("Job onboard tự gán tình huống này.")).toBeTruthy();
    await userEvent.click(within(dlg).getByRole("button", { name: "Xoá tình huống" }));
    expect(screen.getByText(/Job onboard tự gán: sau khi xoá/)).toBeTruthy();
  });

  it("toggles the valuable flag of a device column", async () => {
    const dlg = await open();
    await userEvent.click(within(dlg).getByRole("tab", { name: /Câu hỏi, ngữ cảnh/ }));
    await userEvent.click(within(dlg).getByRole("checkbox", { name: "Giá trị lớn: Màn hình" }));
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu ma trận" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]![1].json.value_devices).toEqual(["PC", "Laptop", "Màn hình"]);
  });
});

describe("Classify tab", () => {
  const ask = async (...a: ("Có" | "Không" | "Laptop" | "Chuột")[]) => {
    for (const v of a) {
      if (v === "Laptop" || v === "Chuột") await userEvent.selectOptions(screen.getByRole("combobox", { name: /^Thiết bị:/ }), v);
      else await userEvent.click(screen.getAllByRole("button", { name: new RegExp(`^${v}:`) })[0]!);
    }
  };
  const run = async (code: string, ...a: Parameters<typeof ask>) => {
    mount("/lifecycle/grants?tab=classify");
    await screen.findByText("Câu hỏi");
    await ask(...a);
    expect(screen.getByRole("heading", { name: new RegExp(`^Kết quả: ${code} `) })).toBeTruthy();
  };
  it("A1", () => run("A1", "Có", "Có"));
  it("A2", () => run("A2", "Có", "Không"));
  it("B1 via the Laptop column", () => run("B1", "Không", "Có", "Laptop"));
  it("B2 by hand", () => run("B2", "Không", "Có", "Không"));
  it("C3", () => run("C3", "Không", "Không", "Có"));
  it("C1", () => run("C1", "Không", "Không", "Không", "Laptop"));
  it("C2 via the Chuột column, then Làm lại resets", async () => {
    await run("C2", "Không", "Không", "Không", "Chuột");
    expect(screen.getByRole("button", { name: /Sao chép checklist/ })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Làm lại/ }));
    expect(screen.queryByRole("heading", { name: /Kết quả/ })).toBeNull();
  });
  it("asks only the questions that still matter", async () => {
    mount("/lifecycle/grants?tab=classify");
    await screen.findByText("Câu hỏi");
    await ask("Có", "Có");
    expect(screen.queryByText("Trong tiêu chuẩn cấp bậc?")).toBeNull();
  });
});

describe("Reconcile tab", () => {
  it("renders rows and summary; reconciled row has no Select", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/lifecycle/grants?tab=reconcile");
    expect(await screen.findAllByText("Laptop Dell")).toHaveLength(2);
    expect(screen.getByText("Chưa đối soát", { selector: "dd ~ *, dt" })).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: /Loại cấp phát/ })).toBeNull();
    expect(screen.getAllByRole("button", { name: /Sửa loại cấp phát/ })).toHaveLength(1);
    expect(screen.getByText("Đã đối soát")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Đánh dấu đã đối soát/ })).toBeNull();
  });

  it("classify Select sends PUT type", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/lifecycle/grants?tab=reconcile");
    await userEvent.click(await screen.findByRole("button", { name: "Sửa loại cấp phát: Laptop Dell" }));
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: /Loại cấp phát/ }), "b2");
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]).toEqual(["/api/lifecycle/grants/movements/7/type", { method: "PUT", json: { type_key: "b2" } }]);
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

  it("hides the Đối soát tab and its help line without classify or reconcile, and falls back to the matrix", async () => {
    mount("/lifecycle/grants?tab=reconcile");
    expect(await screen.findByRole("list", { name: "Danh mục thiết bị" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Đối soát" })).toBeNull();
  });

  it("shows the Đối soát tab to a role with only reconcile (Finance)", async () => {
    perms.add("lifecycle.grant.reconcile");
    mount("/lifecycle/grants?tab=reconcile");
    expect(await screen.findByRole("tab", { name: "Đối soát" })).toBeTruthy();
    expect(await screen.findAllByText("Laptop Dell")).toBeTruthy();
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
    perms.add("lifecycle.grant.classify");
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
    await userEvent.click(await screen.findByRole("button", { name: "Sửa loại cấp phát: Laptop Dell" }));
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: /Loại cấp phát/ }), "b2");
    expect(calls("PUT")).toHaveLength(0);
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText("Đổi loại sẽ xoá 1 mục đã xác nhận.")).toBeTruthy();
    await userEvent.click(within(dlg).getByRole("button", { name: "Đổi loại" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
  });

  it("a frozen row shows its stored type name", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/lifecycle/grants?tab=reconcile");
    await screen.findAllByText("Laptop Dell");
    expect(screen.getAllByText("Onboarding cũ").length).toBeGreaterThan(0);
  });

  it("groups the type Select by context and shows the device group and the mismatch flag", async () => {
    perms.add("lifecycle.grant.classify");
    ledger = { ...LEDGER, items: [{ ...MOVE, status: { ...MOVE.status, device_mismatch: true } }, { ...DONE, id: 9, device: null, type_key: "gone", type_name: null, type_code: null }] };
    mount("/lifecycle/grants?tab=reconcile");
    await userEvent.click(await screen.findByRole("button", { name: "Sửa loại cấp phát: Laptop Dell" }));
    const sel = await screen.findByRole("combobox", { name: /Loại cấp phát/ });
    expect(sel.querySelectorAll("optgroup")).toHaveLength(3);
    expect(within(sel).getByRole("option", { name: "A2 · Mua mới Onboard" })).toBeTruthy();
    expect(screen.getByText("Lệch nhóm thiết bị")).toBeTruthy();
    expect(screen.getByText("Giá trị lớn")).toBeTruthy();
    expect(screen.getByText("Chưa xác định nhóm")).toBeTruthy();
  });

  it("a type no longer in the matrix gets the neutral badge", async () => {
    perms.add("lifecycle.grant.classify");
    ledger = { ...LEDGER, items: [{ ...MOVE, type_key: "gone", type_name: null, type_code: null }] };
    mount("/lifecycle/grants?tab=reconcile");
    expect(await screen.findByText("Không còn trong ma trận")).toBeTruthy();
  });

  it("shows the empty state", async () => {
    perms.add("lifecycle.grant.classify");
    ledger = { ...LEDGER, items: [], summary: { total: 0, complete: 0, missing: 0, unclassified: 0, unreconciled: 0, new_after_reconcile: 0 } };
    mount("/lifecycle/grants?tab=reconcile");
    expect(await screen.findByText("Chưa có lần bàn giao / thu hồi nào trong kỳ")).toBeTruthy();
  });

  it("draws the decision block that splits Adhoc from Exception above their lanes", async () => {
    mount();
    const block = await screen.findByRole("group", { name: /Phân biệt .* và / });
    expect(within(block).getByText(/Có/)).toBeTruthy();
    expect(within(block).getByText(/Không/)).toBeTruthy();
  });
});
