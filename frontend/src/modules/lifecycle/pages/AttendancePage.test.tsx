import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: () => true, me: { nav: [] } }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }));

import { AttendancePage } from "./AttendancePage";

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

function stubExport(headers: Record<string, string>) {
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => undefined }));
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (String(url).endsWith("/export")) return new Response("xlsx", { status: 200, headers });
    if (String(url).endsWith("/status")) return json({ ready: true, message: null });
    return json({ items: [], total: 0 });
  }));
}

async function runExport(headers: Record<string, string>) {
  stubExport(headers);
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><AttendancePage /></MemoryRouter></QueryClientProvider>);
  await userEvent.type(screen.getByRole("textbox", { name: /Mã nhân viên/ }), "003551, 003475");
  await userEvent.click(await screen.findByRole("button", { name: /Xuất Excel/ }));
}

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("AttendancePage last-5-digit collisions", () => {
  it("warns with the colliding IDs and how many more there are", async () => {
    await runExport({ "X-Requested": "2", "X-Collisions": "3", "X-Collision-Ids": "003551,013551" });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Trùng 5 số cuối");
    expect(alert.textContent).toContain("003551");
    expect(alert.textContent).toContain("013551");
    expect(alert.textContent).toContain("và 1 mã khác");
    expect(alert.querySelector("svg")).toBeTruthy();
  });

  it("shows no collision warning when the header is absent", async () => {
    await runExport({ "X-Requested": "2" });
    await screen.findByText(/Đủ dữ liệu/);
    expect(screen.queryByText(/Trùng 5 số cuối/)).toBeNull();
  });
});
