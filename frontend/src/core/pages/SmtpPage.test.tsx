import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api: apiMock, errorMessage: String }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { SmtpPage } from "./SmtpPage";

const base = {
  configured: true, version: 3, profile_id: "p1", profile_name: "SMTP", enabled: true, environment: "prod",
  host: "smtp.x.vn", port: 587, security: "starttls", verify_tls: true, username: "u", has_password: true,
  from_address: "ops@x.vn", from_name: "Ops", updated_at: null, other_profiles: [],
};
const calls = (method: string) => apiMock.mock.calls.filter((c) => (c[1] as { method?: string } | undefined)?.method === method);

function renderPage(data: object = base, extra?: (url: string, init: { method?: string }) => unknown) {
  apiMock.mockImplementation(async (url: string, init: { method?: string } = {}) => extra?.(url, init) ?? data);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><SmtpPage /></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("SmtpPage", () => {
  beforeEach(() => apiMock.mockReset());

  it("shows saved values without the password and a placeholder", async () => {
    renderPage();
    expect(((await screen.findByLabelText(/Máy chủ SMTP/)) as HTMLInputElement).value).toBe("smtp.x.vn");
    const pw = screen.getByLabelText("Mật khẩu") as HTMLInputElement;
    expect(pw.value).toBe("");
    expect(pw.placeholder).toContain("đã lưu");
  });

  it("saves with version, empty password to keep it, and disables the password when clearing", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Lưu SMTP" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(JSON.parse(JSON.stringify((calls("PUT")[0]![1] as { json: unknown }).json))).toEqual({
      version: 3, host: "smtp.x.vn", port: 587, security: "starttls", verify_tls: true, username: "u",
      password: "", clear_password: false, from_address: "ops@x.vn", from_name: "Ops",
    });
    await userEvent.click(screen.getByRole("checkbox", { name: "Xoá mật khẩu đã lưu" }));
    expect((screen.getByLabelText("Mật khẩu") as HTMLInputElement).disabled).toBe(true);
  });

  it("blocks save on an invalid host and shows the field error", async () => {
    renderPage({ ...base, host: "" });
    await userEvent.click(await screen.findByRole("button", { name: "Lưu SMTP" }));
    expect(await screen.findByText(/Nhập tên máy chủ hợp lệ/)).toBeTruthy();
    expect(calls("PUT")).toHaveLength(0);
  });

  it("checks unsaved values and lists every step", async () => {
    renderPage(base, (url) =>
      String(url).endsWith("/check")
        ? { ok: false, elapsed_ms: 42, steps: [
            { key: "connect", label: "Kết nối", status: "ok", detail: "", hint: "" },
            { key: "auth", label: "Đăng nhập SMTP", status: "fail", detail: "Máy chủ từ chối đăng nhập.", hint: "Kiểm tra mật khẩu" },
          ] }
        : undefined);
    const host = await screen.findByLabelText(/Máy chủ SMTP/);
    await userEvent.clear(host);
    await userEvent.type(host, "new.x.vn");
    await userEvent.click(screen.getByRole("button", { name: "Kiểm tra kết nối" }));
    expect(await screen.findByText("Kiểm tra thất bại")).toBeTruthy();
    expect(screen.getByText("Đăng nhập SMTP")).toBeTruthy();
    expect(screen.getByText("Kiểm tra mật khẩu")).toBeTruthy();
    expect(screen.getByText("Lỗi")).toBeTruthy();
    const check = calls("POST").find((c) => String(c[0]).endsWith("/check"))!;
    expect((check[1] as { json: { host: string } }).json.host).toBe("new.x.vn");
    expect(calls("PUT")).toHaveLength(0);
  });

  it("disables the test mail until configured", async () => {
    renderPage({ ...base, configured: false, profile_id: null, version: null, host: "", from_address: "", has_password: false });
    const btn = await screen.findByRole("button", { name: "Gửi thử" });
    await userEvent.type(screen.getByLabelText("Địa chỉ nhận"), "a@x.vn");
    expect((btn as HTMLButtonElement).disabled).toBe(true);
  });

  it("warns about disabled and other SMTP profiles", async () => {
    renderPage({ ...base, enabled: false, other_profiles: ["SMTP cũ", "SMTP 2"] });
    expect(await screen.findByText(/đang tắt ở/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Kết nối hệ thống" }).getAttribute("href")).toBe("/settings/connections/p1");
    expect(screen.getByText(/không được dùng: SMTP cũ, SMTP 2/)).toBeTruthy();
  });
});
