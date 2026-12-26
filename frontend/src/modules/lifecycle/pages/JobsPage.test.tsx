import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api: apiMock, errorMessage: String }));
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: () => true }) }));

import { JobsPage } from "./JobsPage";

const wrap = (url = "/") => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[url]}><JobsPage /></MemoryRouter>
  </QueryClientProvider>
);

describe("JobsPage", () => {
  it("shows an error state with retry when the query fails", async () => {
    apiMock.mockRejectedValue(new Error("boom"));
    render(wrap());
    expect(await screen.findByRole("button", { name: /Thử lại/ })).toBeTruthy();
  });
  it("shows the truncation notice and reads the search from the URL", async () => {
    apiMock.mockResolvedValue({ total: 900, counts: {}, items: [] });
    render(wrap("/?q=0035"));
    expect(await screen.findByText(/Đang hiện/)).toBeTruthy();
    expect((screen.getByRole("searchbox") as HTMLInputElement).value).toBe("0035");
  });
  it("lists only the overdue Jobs the server names", async () => {
    const job = (id: string) => ({
      id, subject_label: `NV ${id}`, workflow_key: "lifecycle.offboard", status: "waiting", params: { effective_date: "2026-12-01" },
      progress: { done: 0, total: 2 }, steps: [], assignee: null, updated_at: "2026-12-02T00:00:00Z",
    });
    apiMock.mockImplementation((url: string) => Promise.resolve(url.includes("overdue-jobs") ? ["b"] : { total: 2, counts: { waiting: 2 }, items: [job("a"), job("b")] }));
    render(wrap("/?status=overdue"));
    expect((await screen.findAllByText("NV b")).length).toBeGreaterThan(0);
    expect(screen.queryByText("NV a")).toBeNull();
    expect(screen.getByRole("button", { name: /Quá thời hạn xử lý 1/ })).toHaveAttribute("aria-pressed", "true");
  });
});
