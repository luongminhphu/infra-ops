import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api, errorMessage: String, errorDetails: String }));
const perms = new Set(["workload.stats.view", "workload.tickets.view_all"]);
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.has(p) }) }));

import { StatsPage } from "./StatsPage";

const row = { received: 1, completed: 1, completed_on_time: 1, completed_late: 0, on_time_rate: 1, avg_hours: 2, open: 0, overdue: 0 };
const STATS = { from: "2026-12-01", to: "2026-12-03", bucket: "day", totals: row, series: [], technicians: [{ ...row, technician_id: "7", name: "An Operator" }] };

describe("StatsPage", () => {
  it("builds the Operator select from the stats response without calling /technicians", async () => {
    api.mockResolvedValue(STATS);
    render(<QueryClientProvider client={new QueryClient()}><StatsPage /></QueryClientProvider>);
    expect(await screen.findByRole("option", { name: "An Operator" })).toBeInTheDocument();
    expect(screen.getByText("Theo Operator")).toBeInTheDocument();
    expect(api.mock.calls.map((c) => String(c[0])).some((u) => u.includes("/technicians"))).toBe(false);
  });

  it("changing the period resets the Operator filter", async () => {
    api.mockResolvedValue(STATS);
    render(<QueryClientProvider client={new QueryClient()}><StatsPage /></QueryClientProvider>);
    await screen.findByRole("option", { name: "An Operator" });
    const select = screen.getByRole("combobox") as HTMLSelectElement;
    await userEvent.selectOptions(select, "7");
    expect(select.value).toBe("7");
    await userEvent.click(screen.getByRole("button", { name: "Tuần này" }));
    await waitFor(() => expect(select.value).toBe(""));
  });
});
