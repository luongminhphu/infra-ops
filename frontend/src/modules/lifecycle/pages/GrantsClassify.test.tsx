import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useSearchParams } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const perms = new Set<string>();
vi.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => ({ can: (p: string) => perms.has(p) }) }));
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));
const api = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api, errorMessage: String, errorDetails: String }));

HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };

import { GrantsClassify } from "./GrantsClassify";
import type { GrantType, PolicyOut } from "./grantsShared";

const mk = (key: string, code: string, when: [string, boolean][]): GrantType => ({
  key, code, context: "a", name: `Tên ${code}`, summary: "", when: when.map(([question, answer]) => ({ question, answer })), self_approval: "",
  approvals: [], steps: ["Bước"], evidence: [], requester: "", basis: "", source: "", fa_impact: "", note: "",
});
const DATA = {
  policy: {
    value_devices: [],
    contexts: [{ key: "a", name: "Onboard", summary: "" }],
    questions: [
      { key: "q1", text: "Câu một?", auto: "none" },
      { key: "q2", text: "Câu hai?", auto: "none" },
    ],
    types: [mk("t1", "X1", [["q1", true], ["q2", true]]), mk("t2", "X2", [["q1", true], ["q2", false]]), mk("t3", "X3", [["q1", false]])],
  },
  devices: [],
} as unknown as PolicyOut;

const Url = () => <output data-testid="url">{useSearchParams()[0].toString()}</output>;
const ROW = {
  id: 7, asset: { id: "a1", name: "Laptop Dell", tag: null, fa_code: null }, person_name: "An", type_key: null as string | null, type_name: null as string | null, type_code: null as string | null,
  status: { items: [] as { via: string }[] },
};
const mount = (url: string, rows: unknown[] = []) => {
  const qc = new QueryClient();
  if (rows.length) qc.setQueryData(["lifecycle", "grants", "movements", "month=2026-12"], { items: rows });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <GrantsClassify data={DATA} />
        <Url />
      </MemoryRouter>
    </QueryClientProvider>,
  );
};
const answer = (v: "Có" | "Không") => userEvent.click(screen.getByRole("button", { name: new RegExp(`^${v}: `) }));

beforeEach(() => {
  perms.clear();
  api.mockReset();
  api.mockResolvedValue({});
});

describe("GrantsClassify", () => {
  it("re-answers an earlier question and drops the later answers", async () => {
    mount("/x");
    await answer("Có");
    await answer("Có");
    expect(screen.getByRole("heading", { name: "Kết quả: X1 · Tên X1" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Sửa câu trả lời: Câu một?" }));
    expect(screen.queryByRole("heading", { name: /^Kết quả/ })).toBeNull();
    expect(screen.queryByText("Câu hai?")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Có: Câu một\?/ }));
    await answer("Không");
    expect(screen.getByRole("heading", { name: "Kết quả: X3 · Tên X3" })).toBeTruthy();
  });

  it("assigns the result to the ledger row with ?movement=ID", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/x?tab=classify&movement=7");
    await answer("Có");
    await answer("Không");
    await userEvent.click(screen.getByRole("button", { name: "Gán X2 cho dòng này" }));
    await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
    expect(api).toHaveBeenCalledWith("/api/lifecycle/grants/movements/7/type", { method: "PUT", json: { type_key: "t2" } });
  });

  it("after assigning, goes to the Đối soát tab (movement dropped) and names the row", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/x?tab=classify&movement=7", [ROW]);
    await answer("Có");
    await answer("Không");
    await userEvent.click(screen.getByRole("button", { name: "Gán X2 cho dòng này" }));
    await waitFor(() => expect(screen.getByTestId("url").textContent).toBe("tab=reconcile"));
    expect(toast.success).toHaveBeenCalledWith("Đã gán X2 cho Laptop Dell – An");
  });

  it("falls back to the row id when the list was never loaded", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/x?tab=classify&movement=7");
    await answer("Có");
    await answer("Không");
    await userEvent.click(screen.getByRole("button", { name: "Gán X2 cho dòng này" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Đã gán X2 cho dòng #7"));
  });

  it("asks before replacing manual ticks or a different type, and writes only after confirming", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/x?tab=classify&movement=7", [{ ...ROW, type_key: "t1", type_name: "Tên X1", type_code: "X1", status: { items: [{ via: "manual" }] } }]);
    await answer("Có");
    await answer("Không");
    await userEvent.click(screen.getByRole("button", { name: "Gán X2 cho dòng này" }));
    expect(api).not.toHaveBeenCalled();
    expect(screen.getByText("Đổi loại cấp phát")).toBeTruthy();
    expect(screen.getByText(/xoá 1 mục đã xác nhận/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Đổi loại" }));
    await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
  });

  it("assigns without asking when the row has no type and no manual ticks", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/x?tab=classify&movement=7", [ROW]);
    await answer("Có");
    await answer("Không");
    await userEvent.click(screen.getByRole("button", { name: "Gán X2 cho dòng này" }));
    expect(screen.queryByText("Đổi loại cấp phát")).toBeNull();
    await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
  });

  it("hides the assign button without ?movement or without the classify permission", async () => {
    perms.add("lifecycle.grant.classify");
    mount("/x");
    await answer("Không");
    expect(screen.queryByRole("button", { name: /cho dòng này/ })).toBeNull();
  });

  it("hides the assign button without the permission", async () => {
    mount("/x?movement=7");
    await answer("Không");
    expect(screen.getByRole("heading", { name: /^Kết quả/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /cho dòng này/ })).toBeNull();
  });
});
