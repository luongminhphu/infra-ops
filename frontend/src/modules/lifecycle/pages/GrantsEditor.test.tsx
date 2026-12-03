import { act, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } }));
vi.mock("@/core/api/client", () => ({ api: vi.fn(), errorMessage: String, errorDetails: String }));

import { GrantsEditor } from "./GrantsEditor";
import type { PolicyOut } from "./grantsShared";

HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };

const data = {
  policy: {
    value_devices: [],
    contexts: [{ key: "a", name: "Onboard", summary: "" }],
    questions: [{ key: "q1", text: "Câu hỏi?", auto: "none" }],
    types: [{ key: "a1", code: "A1", context: "a", name: "Cấp từ kho", summary: "", when: [], approvals: [], self_approval: "", steps: [], evidence: [], requester: "", basis: "", source: "", fa_impact: "", note: "" }],
  },
  devices: [],
  level_matrix: { devices: [], levels: [], cells: [], saved: false },
  is_default: false,
  updated_by: null,
} as unknown as PolicyOut;

HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };

function setup(d: PolicyOut = data) {
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <GrantsEditor data={d} onClose={onClose} />
    </QueryClientProvider>,
  );
  return onClose;
}

describe("GrantsEditor unsaved changes", () => {
  it("closes at once when nothing changed", async () => {
    const onClose = setup();
    await userEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Bỏ các thay đổi chưa lưu?")).toBeNull();
  });

  it("counts changes, asks before discarding, and can keep editing", async () => {
    const onClose = setup();
    expect(screen.queryByText(/thay đổi chưa lưu/)).toBeNull();
    await userEvent.type(screen.getByLabelText(/^Tên tình huống/), " mới");
    expect(screen.getByText("1 thay đổi chưa lưu")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("Bỏ các thay đổi chưa lưu?")).toBeTruthy();
    const dialogs = screen.getAllByRole("button", { name: "Huỷ" });
    await userEvent.click(dialogs[dialogs.length - 1]!);
    expect(onClose).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    await userEvent.click(screen.getByRole("button", { name: "Bỏ thay đổi" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Esc (native cancel) is blocked and asks when dirty", async () => {
    const onClose = setup();
    const dlg = document.querySelector("dialog")!;
    expect(dlg.dispatchEvent(new Event("cancel", { cancelable: true }))).toBe(true);
    await userEvent.type(screen.getByLabelText(/^Tên tình huống/), "x");
    const ev = new Event("cancel", { cancelable: true });
    act(() => { dlg.dispatchEvent(ev); });
    expect(ev.defaultPrevented).toBe(true);
    expect(await screen.findByText("Bỏ các thay đổi chưa lưu?")).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("counts a pure reorder as an unsaved change", async () => {
    const t1 = data.policy.types[0]!;
    const two = { ...data, policy: { ...data.policy, types: [t1, { ...t1, key: "a2", code: "A2", name: "Mua mới" }] } } as PolicyOut;
    const onClose = setup(two);
    expect(screen.queryByText(/thay đổi chưa lưu/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Xuống: A1" }));
    expect(screen.getByText("1 thay đổi chưa lưu")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("Bỏ các thay đổi chưa lưu?")).toBeTruthy();
  });

  it("reopens the dialog when a native close happens with unsaved changes", async () => {
    const onClose = setup();
    await userEvent.type(screen.getByLabelText(/^Tên tình huống/), "x");
    const dlg = document.querySelector("dialog")!;
    act(() => { dlg.removeAttribute("open"); dlg.dispatchEvent(new Event("close")); });
    expect(dlg.hasAttribute("open")).toBe(true);
    expect(await screen.findByText("Bỏ các thay đổi chưa lưu?")).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });
});
