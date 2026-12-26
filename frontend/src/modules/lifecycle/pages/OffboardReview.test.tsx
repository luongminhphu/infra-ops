import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeAll, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ assign: true, api: vi.fn() }));
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: () => h.assign }) }));
vi.mock("@/core/api/client", () => ({ api: h.api, errorMessage: String }));

import { OffboardReviewPage } from "./OffboardReviewPage";

const item = { employee_id: "003551", full_name: "An", department: "", effective_date: "2026-11-30", request: "1", request_status: "", job_status: "completed", job_id: "j1", assets_in_use: 0, biostar: "", biostar_active: false, done: false, account_locked: false, can_confirm_account: true, closed_on: null };
h.api.mockImplementation((url: string) => Promise.resolve(url.includes("?month=") ? { month: "2026-11", from: "2026-11-01", to: "2026-11-30", items: [item], pending: 1, hr_review_to: [] } : undefined));
const show = () => render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><OffboardReviewPage /></MemoryRouter></QueryClientProvider>);

describe("offboard review account confirmation", () => {
  beforeAll(() => {
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  });
  it("posts the required note", async () => {
    h.assign = true;
    show();
    // Phone card and table row both render in jsdom.
    fireEvent.click((await screen.findAllByRole("button", { name: "Xác nhận đã khoá", hidden: true }))[0]!);
    expect(screen.getAllByText(/Tài khoản AD\/email: chưa xác nhận khoá/).length).toBeGreaterThan(0);
    const ok = screen.getByRole("button", { name: "Xác nhận", hidden: true }) as HTMLButtonElement;
    expect(ok.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Ghi chú/), { target: { value: "đã xem ADUC" } });
    fireEvent.click(ok);
    await vi.waitFor(() => expect(h.api).toHaveBeenCalledWith("/api/lifecycle/offboard-review/j1/confirm-account", { method: "POST", json: { note: "đã xem ADUC" } }));
  });
  it("offers nothing without lifecycle.job.assign", async () => {
    h.assign = false;
    show();
    await screen.findAllByText(/chưa xác nhận khoá/);
    expect(screen.queryByRole("button", { name: "Xác nhận đã khoá" })).toBeNull();
  });
});
