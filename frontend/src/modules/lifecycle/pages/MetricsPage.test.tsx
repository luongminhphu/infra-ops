import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api, errorMessage: String }));
const perms = new Set<string>();
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.has(p) }) }));

import { MetricsPage } from "./MetricsPage";

const metric = { target: 95, limit: 1, on_time: 0, missed: 0, pending: 0, late_request: 0, unknown: 0, rate: null };
const kase = { state: "missed", effective_date: "2026-12-01", job_id: null, reason: "Chưa khoá" };
const DATA = {
  from: "2026-10-01",
  to: "2026-12-26",
  alerts: { enabled: false, smtp: false, recipients: 0 },
  accounts_measured: false,
  metrics: [
    { ...metric, key: "lock", target: 100, on_time: 199, missed: 1, rate: 0.995 },
    { ...metric, key: "onboard", limit: null, pending: 2 },
    { ...metric, key: "assets", limit: 5, on_time: 19, missed: 1, rate: 0.95 },
  ],
  cases: [
    { ...kase, metric: "lock", employee_id: "003551", full_name: "Người Khoá", request: "R1", job_id: "j1" },
    { ...kase, metric: "assets", employee_id: "000002", full_name: "Người Tài Sản", request: "R2" },
  ],
  cases_total: 5,
  backlog: [{ name: null, open: 2, late: 1, failed: 0 }],
  waiting_steps: [{ workflow_key: "lifecycle.offboard", step: "Chưa bắt đầu", count: 2, failed: 0 }],
};

function setup(extra: object = {}) {
  api.mockResolvedValue({ ...DATA, ...extra });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter><MetricsPage /></MemoryRouter>
    </QueryClientProvider>,
  );
}
const card = (name: RegExp) => within(screen.getByRole("region", { name }));

beforeEach(() => perms.clear());

describe("MetricsPage", () => {
  it("floors the rate, shows a dash without data and marks the target", async () => {
    setup();
    await screen.findByText("199/200 đúng hạn", { exact: false });
    expect(card(/khoá đúng giờ/).getByText("99%")).toBeInTheDocument();
    expect(card(/Onboard/).getByText(/Chỉ xét thiết bị/)).toBeInTheDocument();
    expect(card(/khoá đúng giờ/).queryByText(/Chỉ xét thiết bị/)).toBeNull();
    expect(card(/khoá đúng giờ/).getByText("Chưa đạt")).toBeInTheDocument();
    expect(card(/Trả đủ tài sản/).getByText("Đạt")).toBeInTheDocument();
    const onboard = card(/Onboard sẵn sàng/);
    expect(onboard.getByText("—")).toBeInTheDocument();
    expect(onboard.getByText("Chưa có dữ liệu", { exact: false })).toBeInTheDocument();
    expect(onboard.queryByText(/Đạt|Chưa đạt/)).toBeNull();
    expect(onboard.getByText("2 chưa tới hạn")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Quý này" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Chưa ai nhận")).toBeInTheDocument();
    expect(screen.getByText(/Chỉ hiện 2 trong 5/)).toBeInTheDocument();
  });

  it("warns that alert e-mails cannot go out, with no settings link without permission", async () => {
    setup();
    expect(await screen.findByText(/công tắc gửi thông báo đang tắt/)).toBeInTheDocument();
    expect(screen.getByText(/chưa cấu hình SMTP/)).toBeInTheDocument();
    expect(screen.getByText(/chưa có người nhận/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Mở Thông báo|Mở Cấu hình SMTP/ })).toBeNull();
  });

  it("links to the settings with permission and stays quiet when alerts work", async () => {
    perms.add("core.connections.manage");
    setup({ alerts: { enabled: true, smtp: false, recipients: 1 }, accounts_measured: true });
    expect(await screen.findByRole("link", { name: "Mở Cấu hình SMTP" })).toHaveAttribute("href", "/settings/smtp");
    expect(screen.queryByText(/đang tắt/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Sửa thời hạn và mục tiêu" })).toBeNull();
  });

  it("links to the targets for those who may edit them and shows an earlier onboard limit", async () => {
    perms.add("lifecycle.settings.manage");
    setup({ metrics: [{ ...metric, key: "onboard", limit: 2 }] });
    expect(await screen.findByRole("link", { name: "Sửa thời hạn và mục tiêu" })).toHaveAttribute("href", "/lifecycle/settings#metric-targets");
    expect(card(/trước ngày vào 2 ngày/)).toBeTruthy();
  });

  it("filters cases by metric", async () => {
    setup();
    await screen.findByText("Người Khoá");
    expect(screen.getByRole("link", { name: "Mở Job" })).toHaveAttribute("href", "/lifecycle/jobs/j1");
    await userEvent.click(screen.getByRole("button", { name: "Trả tài sản" }));
    expect(screen.queryByText("Người Khoá")).toBeNull();
    expect(screen.getByText("Người Tài Sản")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Onboard" }));
    expect(screen.getByText("Không có trường hợp nào")).toBeInTheDocument();
  });
});
