import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

let nav: unknown[] = [];
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ me: { nav } }) }));

import { ToolsPage } from "./ToolsPage";

const core = { module: "core", label: "Hệ thống", items: [{ label: "Trang chủ", path: "/", icon: "x", permission: "x" }] };
const renderAt = () =>
  render(
    <MemoryRouter initialEntries={["/tools"]}>
      <Routes>
        <Route path="/" element={<p>TRANG CHỦ</p>} />
        <Route path="/tools" element={<ToolsPage />} />
      </Routes>
    </MemoryRouter>,
  );

describe("ToolsPage", () => {
  it("redirects home when the user has no tool pages", () => {
    nav = [core, { module: "lifecycle", label: "L", items: [{ label: "Ma trận", path: "/lifecycle/grants", icon: "x", permission: "x", section: "playbook" }] }];
    renderAt();
    expect(screen.getByText("TRANG CHỦ")).toBeInTheDocument();
  });
  it("lists tools otherwise", () => {
    nav = [core, { module: "lifecycle", label: "L", items: [{ label: "Đối soát", path: "/lifecycle/reconciliation", icon: "x", permission: "x", section: "tools" }] }];
    renderAt();
    expect(screen.getByRole("link", { name: /Đối soát/ })).toBeInTheDocument();
  });
});
