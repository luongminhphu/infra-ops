import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: () => true, me: { nav: [] } }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from "sonner";
import { AttendanceGroupsPanel } from "./AttendanceGroupsPanel";
import { SettingsPage } from "./SettingsPage";

HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const att = {
  groups: [{ id: "g1", name: "Khối VP", biostar_groups: ["VP"], to: ["a@x.vn"], cc: [] }],
  smtp_configured: false, mail_subject: "Chấm công {{ nhom }}", mail_body: "Nội dung mẫu dài", auto_draft: false,
};
const info = { synced_at: "2026-11-26T01:00:00Z", error: null, groups: [{ id: "g1", name: "Khối VP", too_large: false, members: [1, 2], collisions: [] }], unassigned: { count: 3, groups: { KHO: 3 } } };
const bio = { items: [{ name: "VP", users: 2 }, { name: "KHO", users: 3 }], errors: [] };

function stub(extra?: (url: string) => Response | undefined) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => extra?.(url) ?? (
    url.includes("attendance/settings") ? json(att) : url.includes("attendance/groups") ? json(info) : url.includes("user-groups") ? json(bio) : json({}))));
}
const wrap = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
const puts = () => vi.mocked(fetch).mock.calls.filter((c) => (c[1] as RequestInit | undefined)?.method === "PUT");
afterEach(() => vi.unstubAllGlobals());

describe("AttendanceGroupsPanel", () => {
  it("shows summary, unassigned warning and sync time", async () => {
    stub();
    wrap(<AttendanceGroupsPanel />);
    expect(await screen.findByText("1 nhóm BioStar · 2 người")).toBeTruthy();
    expect(screen.getByText(/3 người thuộc nhóm BioStar chưa nằm trong nhóm chấm công nào/)).toBeTruthy();
    expect(screen.getByText(/Thành viên theo đồng bộ BioStar lúc 26\/11\/2026 08:00/)).toBeTruthy();
  });

  it("creates a group with the right PUT payload and disables BioStar groups used elsewhere", async () => {
    stub();
    wrap(<AttendanceGroupsPanel />);
    await screen.findByText("1 nhóm BioStar · 2 người");
    await userEvent.click(screen.getByRole("button", { name: "Tạo nhóm" }));
    const dlg = await screen.findByRole("dialog");
    const vp = await within(dlg).findByRole("button", { name: /VP.*đã thuộc Khối VP/ });
    expect((vp as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(within(dlg).getByLabelText(/Tên nhóm/), "Kho");
    await userEvent.click(within(dlg).getByRole("button", { name: /KHO/ }));
    await userEvent.type(within(dlg).getByLabelText(/Gửi tới/), "b@x.vn");
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu nhóm chấm công" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    const body = JSON.parse((puts()[0]![1] as RequestInit).body as string);
    expect(body.groups).toHaveLength(2);
    expect(body.groups[1]).toEqual({ name: "Kho", biostar_groups: ["KHO"], to: ["b@x.vn"], cc: [] });
    expect(body.mail_subject).toBe(att.mail_subject);
  });

  it("shows an invalid email error only after blur and blocks saving", async () => {
    stub();
    wrap(<AttendanceGroupsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: /^Sửa/ }));
    const dlg = await screen.findByRole("dialog");
    const to = within(dlg).getByLabelText(/Gửi tới/);
    await userEvent.type(to, "{Control>}a{/Control}sai-email");
    expect(screen.getByText(/Địa chỉ email không hợp lệ/).getAttribute("data-visible")).toBe("false");
    await userEvent.tab();
    await waitFor(() => expect(screen.getByText(/Địa chỉ email không hợp lệ: sai-email/).getAttribute("data-visible")).toBe("true"));
    await userEvent.click(within(dlg).getByRole("button", { name: "Lưu nhóm chấm công" }));
    expect(puts()).toHaveLength(0);
  });

  it("asks for confirmation before deleting", async () => {
    stub();
    wrap(<AttendanceGroupsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: /^Xoá/ }));
    expect(puts()).toHaveLength(0);
    await userEvent.click(await screen.findByRole("button", { name: "Xoá nhóm" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(JSON.parse((puts()[0]![1] as RequestInit).body as string).groups).toEqual([]);
  });

  it("saving here does not mark the settings page dirty", async () => {
    stub((url) => (url.includes("/lifecycle/settings") ? json({
      values: { rtr_requester_name: "RTR", allocation_matrix: { cells: [], levels: [], devices: [] }, change_type_map: {}, field_labels: {}, transfer_new_labels: {}, transfer_old_labels: {}, ...Object.fromEntries(["asset_product_types", "sdp_closed_statuses", "sdp_cancelled_statuses", "biostar_excluded_groups", "hr_review_to", "hr_review_cc", "device_tiers", "allocation_standard", "ad_ou_map", "naming_order", "stock_sites", "biostar_access_group_ids", "biostar_sources"].map((k) => [k, []])) },
      profiles: [], field_titles: {}, default_labels: {},
    }) : undefined));
    render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={["/?tab=biostar"]}><SettingsPage /></MemoryRouter></QueryClientProvider>);
    await userEvent.click(await screen.findByRole("button", { name: /^Xoá/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Xoá nhóm" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(screen.queryByText(/Có thay đổi chưa lưu/)).toBeNull();
  });
  it("builds the PUT from freshly fetched settings and sends known_group_ids", async () => {
    const other = { id: "g2", name: "Kho", biostar_groups: ["KHO"], to: [], cc: [] };
    let gets = 0;
    stub((url) => (url.endsWith("attendance/settings") ? json(++gets > 1 ? { ...att, groups: [...att.groups, other], mail_subject: "Mới" } : att) : undefined));
    wrap(<AttendanceGroupsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: /^Xoá/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Xoá nhóm" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    const body = JSON.parse((puts()[0]![1] as RequestInit).body as string);
    expect(body.groups).toEqual([other]); // the group added elsewhere is kept
    expect(body.mail_subject).toBe("Mới");
    expect(body.known_group_ids).toEqual(["g1", "g2"]);
  });

  it("reports settings_changed from the server", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) =>
      init?.method === "PUT" ? new Response(JSON.stringify({ error: { code: "settings_changed", message: "Cấu hình nhóm vừa được người khác thay đổi" } }), { status: 409, headers: { "content-type": "application/json" } })
        : url.includes("attendance/settings") ? json(att) : url.includes("attendance/groups") ? json(info) : url.includes("user-groups") ? json(bio) : json({})));
    wrap(<AttendanceGroupsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: /^Xoá/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Xoá nhóm" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("người khác thay đổi")));
  });

  it("keeps the e-mail fields being edited when a group is saved, and marks them unsaved", async () => {
    stub();
    wrap(<AttendanceGroupsPanel />);
    await userEvent.click(await screen.findByText("Email báo cáo"));
    const subject = await screen.findByLabelText("Tiêu đề mẫu");
    await userEvent.type(subject, " X");
    expect(screen.getByRole("button", { name: /Lưu email báo cáo/ }).textContent).toContain("•");
    await userEvent.click(screen.getByRole("button", { name: /^Xoá/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Xoá nhóm" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(JSON.parse((puts()[0]![1] as RequestInit).body as string).mail_subject).toBe(att.mail_subject); // not the unsaved text
    await waitFor(() => expect((screen.getByLabelText("Tiêu đề mẫu") as HTMLInputElement).value).toBe(`${att.mail_subject} X`));
  });

  it("has no SMTP picker and warns when SMTP is not configured", async () => {
    stub();
    wrap(<AttendanceGroupsPanel />);
    await userEvent.click(await screen.findByText("Email báo cáo"));
    expect(screen.queryByLabelText("Kết nối gửi thư (SMTP)")).toBeNull();
    expect(await screen.findByText(/Chưa cấu hình SMTP nên chưa gửi/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Mở Cấu hình SMTP" }).getAttribute("href")).toBe("/settings/smtp");
  });

  describe("group tree", () => {
    const n = (id: string, name: string, path: string[], parent: string | null, total: number, root = false) =>
      ({ key: `s|${id}`, source: "s", id, name, path, path_label: path.join(" / "), depth: root ? 0 : path.length, parent_key: parent ? `s|${parent}` : null, users_direct: total, users_total: total, is_root: root });
    const nodes = [
      n("1", "All Users", [], null, 20, true),
      n("2", "FL-02", ["FL-02"], "1", 5), n("3", "MAN", ["FL-02", "MAN"], "2", 2),
      n("4", "FL-05", ["FL-05"], "1", 9), n("5", "MAN", ["FL-05", "MAN"], "4", 4), n("6", "IT", ["FL-05", "IT"], "4", 5),
      n("7", "VP", ["VP"], "1", 2), n("8", "IT", ["IT"], "1", 3),
    ];
    const treeBio = { ...bio, tree: nodes, tree_missing: false };
    const open = async (extra?: (url: string) => Response | undefined) => {
      stub((url) => (url.includes("user-groups") ? json(treeBio) : extra?.(url)));
      wrap(<AttendanceGroupsPanel />);
      await screen.findByText(/nhóm BioStar · /);
      await userEvent.click(screen.getByRole("button", { name: "Tạo nhóm" }));
      const dlg = await screen.findByRole("dialog");
      await userEvent.type(within(dlg).getByLabelText(/Tên nhóm/), "X");
      return dlg;
    };
    const save = async (dlg: HTMLElement) => {
      await userEvent.click(within(dlg).getByRole("button", { name: "Lưu nhóm chấm công" }));
      await waitFor(() => expect(puts()).toHaveLength(1));
      return JSON.parse((puts()[0]![1] as RequestInit).body as string).groups.at(-1).biostar_groups;
    };

    it("choosing a parent includes its children and sends the absolute path", async () => {
      const dlg = await open();
      await userEvent.click(within(dlg).getByRole("button", { name: "Mở rộng FL-05" }));
      await userEvent.click(within(dlg).getByRole("checkbox", { name: /^FL-05/ }));
      const it = within(dlg).getByRole("checkbox", { name: /^IT\s*\(5\)/ }) as HTMLInputElement;
      expect(it.checked && it.disabled).toBe(true);
      expect(within(dlg).getAllByText(/đã gồm trong FL-05/).length).toBe(2);
      expect(await save(dlg)).toEqual(["/ FL-05"]);
    });

    it("sends the path when the leaf name is not unique, and the root cannot be chosen", async () => {
      const dlg = await open();
      expect((within(dlg).getByRole("checkbox", { name: /^All Users/ }) as HTMLInputElement).disabled).toBe(true);
      expect(within(dlg).getByText(/gồm mọi người/)).toBeTruthy();
      await userEvent.click(within(dlg).getByRole("button", { name: "Mở rộng FL-05" }));
      await userEvent.click(within(dlg).getByRole("checkbox", { name: /^MAN/ }));
      expect(await save(dlg)).toEqual(["/ FL-05 / MAN"]);
    });

    it("sends '/ IT' for the level-1 group, distinct from '/ FL-05 / IT'", async () => {
      const dlg = await open();
      await userEvent.click(within(dlg).getByRole("checkbox", { name: /^IT\s*\(3\)/ }));
      expect(await save(dlg)).toEqual(["/ IT"]);
    });

    it("disables nodes of another group, directly or through the parent", async () => {
      const dlg = await open();
      // "VP" belongs to Khối VP; the filter keeps the ancestors of a match
      await userEvent.type(within(dlg).getByLabelText("Lọc nhóm BioStar"), "vp");
      expect((within(dlg).getByRole("checkbox", { name: /^VP/ }) as HTMLInputElement).disabled).toBe(true);
      expect(within(dlg).getByText(/– thuộc Khối VP/)).toBeTruthy();
      expect(within(dlg).queryByRole("checkbox", { name: /^FL-05/ })).toBeNull();
    });

    it("falls back to the flat list with a notice when the tree is missing", async () => {
      stub((url) => (url.includes("user-groups") ? json({ ...bio, tree: [], tree_missing: true }) : undefined));
      wrap(<AttendanceGroupsPanel />);
      await userEvent.click(await screen.findByRole("button", { name: "Tạo nhóm" }));
      const dlg = await screen.findByRole("dialog");
      expect(await within(dlg).findByText(/Cần đồng bộ lại BioStar để có cây nhóm/)).toBeTruthy();
      expect(within(dlg).getByRole("button", { name: /KHO/ })).toBeTruthy();
    });

    it("warns when the tree could not be read and when users cannot be placed", async () => {
      stub((url) => (url.includes("attendance/groups") ? json({
        ...info, tree_missing: true, tree_error: "biostar", unmatched_users: 4,
      }) : undefined));
      wrap(<AttendanceGroupsPanel />);
      expect(await screen.findByText(/Không đọc được cây nhóm BioStar \(biostar\) – nhóm cha chỉ gồm người nằm trực tiếp/)).toBeTruthy();
      expect(screen.getByText(/4 người không xác định được nhóm \(thiếu mã nhóm hoặc tên nhóm trùng\)/)).toBeTruthy();
    });

    it("shows overlaps, missing selectors, excluded count and tree_missing", async () => {
      stub((url) => (url.includes("attendance/groups") ? json({
        ...info, tree_missing: true,
        groups: [{ ...info.groups[0], missing: ["VP"] }],
        overlaps: [{ kind: "parent_child", node_path: "FL-05 / IT", group: "B", other_group: "A" }],
        unassigned: { count: 3, groups: { "FL-05 / IT": 3 }, excluded: 2 },
      }) : undefined));
      wrap(<AttendanceGroupsPanel />);
      expect(await screen.findByText(/“IT” \(FL-05 \/ IT\) thuộc cả “B” và “A” – tính cho “B”/)).toBeTruthy();
      expect(screen.getByText(/VP – không còn trên BioStar/)).toBeTruthy();
      expect(screen.getByText(/trong đó 2 thuộc nhóm loại trừ khỏi đối soát/)).toBeTruthy();
      expect(screen.getByText(/Cần đồng bộ lại BioStar để có cây nhóm/)).toBeTruthy();
    });

    it("shows group_overlap at the BioStar field", async () => {
      vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) =>
        init?.method === "PUT" ? new Response(JSON.stringify({ error: { code: "group_overlap", message: "Chồng lấn", details: [{ loc: ["groups", 1, "biostar_groups"], msg: "IT đã thuộc FL-05 của nhóm Khối VP" }] } }), { status: 400, headers: { "content-type": "application/json" } })
          : url.includes("attendance/settings") ? json(att) : url.includes("attendance/groups") ? json(info) : url.includes("user-groups") ? json(treeBio) : json({})));
      wrap(<AttendanceGroupsPanel />);
      await screen.findByText(/nhóm BioStar · /);
      await userEvent.click(screen.getByRole("button", { name: "Tạo nhóm" }));
      const dlg = await screen.findByRole("dialog");
      await userEvent.type(within(dlg).getByLabelText(/Tên nhóm/), "X");
      await userEvent.click(within(dlg).getByRole("checkbox", { name: /^FL-02/ }));
      await userEvent.click(within(dlg).getByRole("button", { name: "Lưu nhóm chấm công" }));
      expect(await within(dlg).findByText(/IT đã thuộc FL-05 của nhóm Khối VP/)).toBeTruthy();
    });
  });

  it("Enter in the panel does not submit the page settings", async () => {
    stub((url) => (url.includes("/lifecycle/settings") ? json({
      values: { rtr_requester_name: "RTR", allocation_matrix: { cells: [], levels: [], devices: [] }, change_type_map: {}, field_labels: {}, transfer_new_labels: {}, transfer_old_labels: {}, ...Object.fromEntries(["asset_product_types", "sdp_closed_statuses", "sdp_cancelled_statuses", "biostar_excluded_groups", "hr_review_to", "hr_review_cc", "device_tiers", "allocation_standard", "ad_ou_map", "naming_order", "stock_sites", "biostar_access_group_ids", "biostar_sources"].map((k) => [k, []])) },
      profiles: [], field_titles: {}, default_labels: {},
    }) : undefined));
    render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={["/?tab=biostar"]}><SettingsPage /></MemoryRouter></QueryClientProvider>);
    await userEvent.click(await screen.findByText("Email báo cáo"));
    await userEvent.type(await screen.findByLabelText("Tiêu đề mẫu"), " X{Enter}");
    expect(puts().filter((c) => String(c[0]).endsWith("/api/lifecycle/settings"))).toHaveLength(0);
    expect((screen.getByRole("button", { name: "Lưu cấu hình" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
