import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("./SdpMissingIdsPage", () => ({ SdpMissingIdsPage: () => <p>SDP-BODY</p> }));
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: () => false }) }));
vi.mock("@/core/api/client", () => ({ api: vi.fn().mockReturnValue(new Promise(() => {})), errorMessage: String }));

import { lifecycleModule } from "../index";
import { ReconciliationPage } from "./ReconciliationPage";

window.matchMedia ??= (() => ({ matches: false, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;

const Where = () => <p data-testid="loc">{useLocation().pathname + useLocation().search}</p>;
const mount = (url: string) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/lifecycle/reconciliation" element={<ReconciliationPage />} />
          {lifecycleModule.routes.filter((r) => r.path === "lifecycle/sdp-missing-ids").map((r) => <Route key={r.path} path={"/" + r.path} element={r.element} />)}
        </Routes>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe("Reconciliation tabs", () => {
  it("opens the SDP tab from ?tab= and switches via the URL", async () => {
    mount("/lifecycle/reconciliation?tab=sdp-missing-ids");
    expect(screen.getByText("SDP-BODY")).toBeTruthy();
    await userEvent.click(screen.getByRole("tab", { name: "Theo Mã NV" }));
    expect(screen.queryByText("SDP-BODY")).toBeNull();
    expect(screen.getByTestId("loc").textContent).toBe("/lifecycle/reconciliation");
    await userEvent.click(screen.getByRole("tab", { name: "User SDP thiếu Mã NV" }));
    expect(screen.getByTestId("loc").textContent).toBe("/lifecycle/reconciliation?tab=sdp-missing-ids");
  });
  it("falls back to the first tab for an unknown value", () => {
    mount("/lifecycle/reconciliation?tab=zzz");
    expect(screen.getByRole("tab", { name: "Theo Mã NV" }).getAttribute("aria-selected")).toBe("true");
  });
  it("redirects the old route", () => {
    mount("/lifecycle/sdp-missing-ids");
    expect(screen.getByTestId("loc").textContent).toBe("/lifecycle/reconciliation?tab=sdp-missing-ids");
  });
});
