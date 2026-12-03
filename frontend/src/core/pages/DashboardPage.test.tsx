import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api, errorMessage: String, errorDetails: String }));
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: () => false }) }));

import { DashboardPage } from "./DashboardPage";

describe("DashboardPage", () => {
  it("says there are no figures when no widget is allowed", async () => {
    api.mockImplementation(async (p: string) => (p === "/api/core/dashboard" ? [] : { items: [], failed: [] }));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><DashboardPage /></MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Chưa có số liệu bạn được xem.")).toBeInTheDocument();
  });
});
