import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

let perms = new Set(["lifecycle.attendance.export", "lifecycle.attendance.send"]);
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.has(p), me: { nav: [] } }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }));

import { AttendanceGroupsTab, periodOptions, type AttendanceDraft } from "./AttendanceGroupsTab";
import { AttendanceMailPage } from "./AttendanceMailPage";

HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };

const draft = (o: Partial<AttendanceDraft> = {}): AttendanceDraft => ({
  id: "d1", group_id: "g1", group_name: "Khối VP", period: "11/2026", status: "draft", status_detail: null, employee_count: 12, missing_count: 1,
  warnings: ["Va chạm Mã NV 00123"], to: ["a@x.vn", "b@x.vn"], cc: ["c@x.vn"], subject: "Chấm công Khối VP", body: "Nội dung", synced_at: "2026-11-26T01:00:00Z",
  created_at: "2026-11-26T02:00:00Z", downloaded_at: null, sent_at: null, sent_via: null, rejected: [], has_file: true, filename: "cham-cong-Khối VP-11-2026.xlsx", sent_by_name: null, ...o,
});
const none = draft({ id: null, group_id: "g2", group_name: "Kho", status: "none", has_file: false, to: [], cc: [], warnings: [], employee_count: 3, missing_count: 0 });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function stub(list: AttendanceDraft[], extra?: (url: string, init?: RequestInit) => Response | undefined) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => extra?.(url, init) ?? json(list)));
}
const calls = (method: string) => vi.mocked(fetch).mock.calls.filter((c) => ((c[1] as RequestInit | undefined)?.method ?? "GET") === method && !String(c[0]).includes("drafts?"));
const wrap = (ui: React.ReactNode, url = "/") => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter initialEntries={[url]}>{ui}</MemoryRouter></QueryClientProvider>);
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); perms = new Set(["lifecycle.attendance.export", "lifecycle.attendance.send"]); });

describe("periodOptions", () => {
  it("defaults to this month from the 26th, last month before", () => {
    expect(periodOptions("2026-11-26")[0]).toEqual({ value: "11/2026", label: "11/2026 (26/10 – 25/11)" });
    expect(periodOptions("2026-11-25")[0]!.value).toBe("10/2026");
    expect(periodOptions("2026-01-10")[0]!.value).toBe("12/2025");
    expect(periodOptions("2026-11-26")).toHaveLength(12);
  });
});

describe("AttendanceGroupsTab", () => {
  it("lists groups with status and warnings, and asks the API for the default period", async () => {
    stub([draft({ status: "sent", sent_at: "2026-11-27T03:00:00Z", sent_via: "eml" }), none]);
    wrap(<AttendanceGroupsTab />);
    expect(await screen.findByText(/Đã gửi 27\/11\/2026 \(qua Outlook\)/)).toBeTruthy();
    expect(screen.getByText("Chưa soạn")).toBeTruthy();
    expect(screen.getByText("Chưa có người nhận")).toBeTruthy();
    expect(screen.getByText(/Dữ liệu BioStar đồng bộ thành công lần cuối 26\/11\/2026 08:00/)).toBeTruthy();
    expect(screen.getByText("Va chạm Mã NV 00123")).toBeTruthy();
    // A sent draft cannot be composed again; the unsent group can.
    expect(screen.queryByRole("button", { name: "Soạn lại nhóm Khối VP" })).toBeNull();
    expect(screen.getByRole("button", { name: "Soạn nhóm Kho" })).toBeTruthy();
    expect(String(vi.mocked(fetch).mock.calls[0]![0])).toContain("/drafts?period=");
  });

  it("composes each unsent group separately with the selected period", async () => {
    stub([draft(), none], (_url, init) => (init?.method === "POST" ? json([draft(), { ...none, status: "draft" }]) : undefined));
    wrap(<AttendanceGroupsTab />);
    await userEvent.click(await screen.findByRole("button", { name: "Soạn tất cả" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(2));
    const [url, init] = calls("POST")[0]!;
    expect(String(url)).toBe("/api/lifecycle/attendance/drafts/compose");
    const body = JSON.parse((init as RequestInit).body as string);
    expect(body.period).toMatch(/^\d\d\/\d{4}$/);
    expect(body.group_ids).toEqual(["g1"]);
  });

  it("composes all groups one by one with progress, continuing after a failed group", async () => {
    const third = { ...none, group_id: "g3", group_name: "Bảo vệ" };
    stub([none, third, draft({ status: "sent", sent_at: "2026-11-27T03:00:00Z", sent_via: "eml" })], (_u, init) => {
      if (init?.method !== "POST") return undefined;
      const ids = JSON.parse(init.body as string).group_ids;
      return ids[0] === "g2" ? json({ error: { code: "boom", message: "Lỗi soạn" } }, 500) : json([{ ...third, status: "draft" }]);
    });
    wrap(<AttendanceGroupsTab />);
    await userEvent.click(await screen.findByRole("button", { name: "Soạn tất cả" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(2));
    // Sent groups are skipped; every request carries a single group.
    expect(calls("POST").map((c) => JSON.parse((c[1] as RequestInit).body as string).group_ids)).toEqual([["g2"], ["g3"]]);
    const { toast } = await import("sonner");
    await waitFor(() => expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining("Đã soạn 1/2 nhóm; lỗi: Kho")));
  });

  it("stops composing all on no_member_snapshot", async () => {
    stub([none, { ...none, group_id: "g3", group_name: "Bảo vệ" }], (_u, init) =>
      init?.method === "POST" ? json({ error: { code: "no_member_snapshot", message: "Chưa có dữ liệu BioStar" } }, 400) : undefined);
    wrap(<AttendanceGroupsTab />);
    await userEvent.click(await screen.findByRole("button", { name: "Soạn tất cả" }));
    const { toast } = await import("sonner");
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Chưa có dữ liệu BioStar"));
    expect(calls("POST")).toHaveLength(1);
  });

  it("asks before recomposing a downloaded draft, then retries with force", async () => {
    stub([draft({ downloaded_at: "2026-11-27T01:00:00Z" })], (_u, init) => {
      if (init?.method !== "POST") return undefined;
      return JSON.parse(init.body as string).force ? json([draft()]) : json({ error: { code: "draft_downloaded", message: "x" } }, 409);
    });
    wrap(<AttendanceGroupsTab />);
    await userEvent.click(await screen.findByRole("button", { name: "Soạn lại nhóm Khối VP" }));
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText(/đã được tải về để gửi bằng Outlook/)).toBeTruthy();
    expect(calls("POST")).toHaveLength(1);
    await userEvent.click(within(dlg).getByRole("button", { name: "Soạn lại" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(2));
    expect(JSON.parse((calls("POST")[1]![1] as RequestInit).body as string)).toMatchObject({ group_ids: ["g1"], force: true });
  });

  it("hides compose and email actions without the send permission", async () => {
    perms = new Set(["lifecycle.attendance.export"]);
    stub([draft(), none]);
    wrap(<AttendanceGroupsTab />);
    await screen.findByText("Khối VP");
    expect(screen.queryByRole("button", { name: "Soạn tất cả" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Soạn/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Mở email/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Tải Excel nhóm Khối VP" })).toBeTruthy();
  });
});

describe("AttendanceGroupsTab (more)", () => {
  it("shows a partial send as a warning badge", async () => {
    stub([draft({ status: "sent", sent_at: "2026-11-27T03:00:00Z", sent_via: "smtp", rejected: ["c@x.vn"] })]);
    wrap(<AttendanceGroupsTab />);
    expect(await screen.findByText(/Đã gửi một phần/)).toBeTruthy();
  });

  it("shows recipient counts for someone without the send permission", async () => {
    perms = new Set(["lifecycle.attendance.export"]);
    const { to: _t, cc: _c, subject: _s, rejected: _r, ...rest } = draft();
    stub([{ ...rest, to_count: 2, cc_count: 1 } as AttendanceDraft]);
    wrap(<AttendanceGroupsTab />);
    expect(await screen.findByText("Khối VP")).toBeTruthy();
    expect(screen.queryByText("Chưa có người nhận")).toBeNull();
  });

  it("compose all skips sent, unknown and cancelled drafts", async () => {
    const others = (["sent", "unknown", "cancelled"] as const).map((status, i) => draft({ id: `x${i}`, group_id: `x${i}`, status }));
    stub([...others, none], (_url, init) => (init?.method === "POST" ? json([{ ...none, status: "draft" }]) : undefined));
    wrap(<AttendanceGroupsTab />);
    await userEvent.click(await screen.findByRole("button", { name: "Soạn tất cả" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(JSON.parse((calls("POST")[0]![1] as RequestInit).body as string).group_ids).toEqual(["g2"]);
  });
});

describe("AttendanceMailPage", () => {
  const page = () => wrap(<AttendanceMailPage />, "/mail?period=11%2F2026&group=g1");

  it("shows To/CC read only and saves subject/body with PATCH", async () => {
    stub([draft()], (_url, init) => (init?.method === "PATCH" ? json(draft({ body: "Mới" })) : undefined));
    page();
    const to = (await screen.findByLabelText("Gửi tới")) as HTMLInputElement;
    expect(to.readOnly).toBe(true);
    expect(to.value).toBe("a@x.vn, b@x.vn");
    expect((screen.getByLabelText("CC") as HTMLInputElement).readOnly).toBe(true);
    const save = screen.getByRole("button", { name: /Lưu nháp/ }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    const body = screen.getByLabelText("Nội dung");
    await userEvent.clear(body);
    await userEvent.type(body, "Mới");
    // Unsaved changes block sending.
    expect((screen.getByRole("button", { name: "Gửi qua SMTP" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: /Lưu nháp/ }));
    await waitFor(() => expect(calls("PATCH")).toHaveLength(1));
    const [url, init] = calls("PATCH")[0]!;
    expect(String(url)).toBe("/api/lifecycle/attendance/drafts/d1");
    expect(JSON.parse((init as RequestInit).body as string)).toEqual({ subject: "Chấm công Khối VP", body: "Mới" });
  });

  it("sends through the confirm dialog and shows partial rejection", async () => {
    stub([draft()], (url, init) =>
      init?.method === "POST" && url.endsWith("/send") ? json(draft({ status: "sent", sent_at: "2026-11-27T03:00:00Z", sent_via: "smtp", sent_by: "an", sent_by_name: "Nguyễn An", rejected: ["c@x.vn"], status_detail: "Gửi được 2/3 địa chỉ." })) : undefined);
    page();
    await userEvent.click(await screen.findByRole("button", { name: "Gửi qua SMTP" }));
    const dlg = await screen.findByRole("dialog");
    // Sending is not destructive: the confirm button is not the danger style.
    expect(within(dlg).getByRole("button", { name: "Gửi" }).className).not.toMatch(/danger|failed/);
    expect(within(dlg).getByText(/Bạn cũng được CC một bản/)).toBeTruthy();
    expect(within(dlg).getByText(/Gửi tới 2 người nhận \(CC 1\), kèm file cham-cong-Khối VP-11-2026\.xlsx/)).toBeTruthy();
    expect(calls("POST")).toHaveLength(0);
    await userEvent.click(within(dlg).getByRole("button", { name: "Gửi" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(String(calls("POST")[0]![0])).toBe("/api/lifecycle/attendance/drafts/d1/send");
    expect(await screen.findByText(/Gửi được 2\/3 địa chỉ\. Máy chủ từ chối/)).toBeTruthy();
    expect(screen.getByText("c@x.vn")).toBeTruthy();
    // Sent: form is read only and the sent line is shown.
    expect(screen.getByText(/Đã gửi 27\/11\/2026 10:00 bởi Nguyễn An qua SMTP/)).toBeTruthy();
    expect((screen.getByLabelText("Nội dung") as HTMLTextAreaElement).readOnly).toBe(true);
    expect(screen.queryByRole("button", { name: "Gửi qua SMTP" })).toBeNull();
  });

  it("explains no_smtp_profile and links to the SMTP page only with connections.manage", async () => {
    perms.add("core.connections.manage");
    stub([draft()], (url, init) =>
      init?.method === "POST" && url.endsWith("/send") ? json({ error: { code: "no_smtp_profile", message: "x" } }, 400) : undefined);
    page();
    await userEvent.click(await screen.findByRole("button", { name: "Gửi qua SMTP" }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Gửi" }));
    expect(await screen.findByText(/Chưa cấu hình SMTP dùng chung/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Mở Cấu hình SMTP" }).getAttribute("href")).toBe("/settings/smtp");
  });

  it("offers mark-sent for an unknown result and calls mark-sent", async () => {
    stub([draft({ status: "unknown" })], (url, init) =>
      init?.method === "POST" && url.endsWith("/mark-sent") ? json(draft({ status: "sent", sent_at: "2026-11-27T03:00:00Z", sent_via: "manual" })) : undefined);
    page();
    expect(await screen.findByText(/Kiểm bản CC trong Hộp thư đến/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Đánh dấu đã gửi" }));
    expect(calls("POST")).toHaveLength(0); // asks first
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Đánh dấu đã gửi" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(String(calls("POST")[0]![0])).toBe("/api/lifecycle/attendance/drafts/d1/mark-sent");
  });

  it("resends an unknown draft only after the confirmation, with confirm_resend", async () => {
    stub([draft({ status: "unknown" })], (url, init) =>
      init?.method === "POST" && url.endsWith("/send") ? json(draft({ status: "sent", sent_at: "2026-11-27T03:00:00Z", sent_via: "smtp" })) : undefined);
    page();
    await userEvent.click(await screen.findByRole("button", { name: "Gửi lại qua SMTP" }));
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText(/Chỉ gửi lại khi chắc chắn chưa ai nhận/)).toBeTruthy();
    expect(calls("POST")).toHaveLength(0);
    await userEvent.click(within(dlg).getByRole("button", { name: "Gửi lại" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(JSON.parse((calls("POST")[0]![1] as RequestInit).body as string)).toEqual({ confirm_resend: true });
  });

  it("explains sender_no_email", async () => {
    stub([draft()], (url, init) =>
      init?.method === "POST" && url.endsWith("/send") ? json({ error: { code: "sender_no_email", message: "x" } }, 400) : undefined);
    page();
    await userEvent.click(await screen.findByRole("button", { name: "Gửi qua SMTP" }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Gửi" }));
    expect(await screen.findByText(/chưa có địa chỉ email hợp lệ/)).toBeTruthy();
  });
  it("blocks saving an empty body and shows the field error", async () => {
    stub([draft()]);
    page();
    const body = await screen.findByLabelText("Nội dung");
    await userEvent.clear(body);
    await userEvent.tab();
    expect(await screen.findByText("Nhập nội dung email.")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Lưu nháp/ }));
    expect(calls("PATCH")).toHaveLength(0);
  });

  it("does not offer mark-sent while sending", async () => {
    stub([draft({ status: "sending", downloaded_at: "2026-11-26T03:00:00Z" })]);
    page();
    await screen.findAllByText("Đang gửi");
    expect(screen.queryByRole("button", { name: "Đánh dấu đã gửi" })).toBeNull();
  });

  it("refetches before the send confirmation and after a refused send", async () => {
    stub([draft()], (url, init) =>
      init?.method === "POST" && url.endsWith("/send") ? json({ error: { code: "draft_not_sendable", message: "x" } }, 409) : undefined);
    page();
    const listCalls = () => vi.mocked(fetch).mock.calls.filter((c) => String(c[0]).includes("drafts?")).length;
    await userEvent.click(await screen.findByRole("button", { name: "Gửi qua SMTP" }));
    await screen.findByRole("dialog");
    expect(listCalls()).toBe(2);
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Gửi" }));
    await waitFor(() => expect(listCalls()).toBe(3));
  });
});
