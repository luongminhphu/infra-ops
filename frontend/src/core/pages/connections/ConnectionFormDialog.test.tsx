import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { ConnectionProfile, ConnectorType } from "@/core/api/types";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", async (original) => ({ ...(await original<object>()), api: apiMock }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }));

import { ApiError } from "@/core/api/client";
import { ConnectionFormDialog } from "./ConnectionFormDialog";

const base = { description: "", icon: "plug", base_url_hint: "", auth_types: [], fixed_base_url: "", expiry_required: false, credential_help: {} };
const ca = { type: "string", title: "CA nội bộ (PEM)", default: "", multiline: true };
const AD: ConnectorType = {
  ...base, system_type: "active_directory", display_name: "AD", url_schemes: ["ldaps"],
  config_schema: {
    required: ["base_dn"],
    properties: {
      base_dn: { type: "string", title: "Base DN", minLength: 3 },
      ca_bundle_pem: ca,
      timeout_seconds: { type: "integer", title: "Timeout (giây)", default: 30, minimum: 5, maximum: 300 },
    },
  },
};
const EXCHANGE: ConnectorType = { ...base, system_type: "exchange", display_name: "Exchange", url_schemes: ["https"], config_schema: { properties: {} } };
const GRAPH: ConnectorType = {
  ...base, system_type: "msgraph", display_name: "Graph", url_schemes: ["https"], fixed_base_url: "https://graph.microsoft.com/v1.0",
  config_schema: { properties: {} },
};
const PEM = "-----BEGIN CERTIFICATE-----\nAAAA\nBBBB\n-----END CERTIFICATE-----\n";

const profile = (over: Partial<ConnectionProfile>) =>
  ({
    id: "p1", system_type: "active_directory", name: "AD cũ", base_url: "ldaps://dc", environment: "prod", enabled: true,
    config: { base_dn: "DC=x,DC=local", ca_bundle_pem: "" }, notes: "", version: 1, credentials: { read: null, write: null }, ...over,
  }) as ConnectionProfile;

function renderForm(types: ConnectorType[], existing?: ConnectionProfile) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter><ConnectionFormDialog open onClose={() => {}} types={types} profile={existing} /></MemoryRouter>
    </QueryClientProvider>,
  );
}
const url = () => screen.getByLabelText(/Base URL/) as HTMLInputElement;
const sent = () => (apiMock.mock.calls[0]![1] as { json: { base_url: string; config: Record<string, unknown> } }).json;
const submit = () => userEvent.click(screen.getByRole("button", { name: /Tiếp: nhập credential|Lưu thay đổi/ }));

describe("ConnectionFormDialog", () => {
  beforeAll(() => {
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; };
  });
  beforeEach(() => {
    apiMock.mockReset().mockResolvedValue({ id: "p1" }); // braces: a returned function would run as teardown
  });

  it("creates an AD ldaps connection keeping the PEM line breaks", async () => {
    renderForm([AD]);
    await userEvent.type(screen.getByLabelText(/Tên kết nối/), "AD");
    await userEvent.type(url(), "ldaps://dc.x.local");
    await userEvent.type(screen.getByLabelText(/Base DN/), "DC=x,DC=local");
    fireEvent.change(screen.getByLabelText("CA nội bộ (PEM)"), { target: { value: PEM } });
    await userEvent.clear(screen.getByLabelText("Timeout (giây)"));
    await submit();
    await waitFor(() => expect(apiMock).toHaveBeenCalled());
    expect(sent().config).toEqual({ base_dn: "DC=x,DC=local", ca_bundle_pem: PEM });
  });

  it("blocks missing required fields and out-of-range numbers", async () => {
    renderForm([AD]);
    await userEvent.type(screen.getByLabelText(/Tên kết nối/), "AD");
    await userEvent.type(url(), "ldaps://dc");
    await userEvent.clear(screen.getByLabelText("Timeout (giây)"));
    await userEvent.type(screen.getByLabelText("Timeout (giây)"), "1");
    await submit();
    expect(screen.getByText("Nhập Base DN.")).toBeTruthy();
    expect(screen.getByText("Giá trị nhỏ nhất là 5.")).toBeTruthy();
    expect(apiMock).not.toHaveBeenCalled();
  });

  it.each([
    ["http://mail.x.vn/PowerShell", "Địa chỉ phải bắt đầu bằng https://"],
    ["https://u:p@mail.x.vn", "Không ghi tên đăng nhập hoặc mật khẩu trong địa chỉ."],
  ])("rejects %s for Exchange", async (value, message) => {
    renderForm([EXCHANGE]);
    await userEvent.type(screen.getByLabelText(/Tên kết nối/), "Ex");
    await userEvent.type(url(), value);
    await submit();
    expect(screen.getByText(message)).toBeTruthy();
    expect(apiMock).not.toHaveBeenCalled();
  });

  it("pins the Graph address, also for an old profile", async () => {
    renderForm([GRAPH], profile({ system_type: "msgraph", base_url: "https://evil.example", config: { authority_host: "https://evil.example" } }));
    expect(url().readOnly).toBe(true);
    expect(url().value).toBe(GRAPH.fixed_base_url);
    expect(screen.getByText(/Địa chỉ cố định của Microsoft/)).toBeTruthy();
    await submit();
    await waitFor(() => expect(apiMock).toHaveBeenCalled());
    expect(sent().base_url).toBe(GRAPH.fixed_base_url);
    expect(sent().config).toEqual({});
  });

  it("puts server errors on their field and drops them on edit", async () => {
    apiMock.mockRejectedValue(
      new ApiError(400, "invalid_config", "Cấu hình kết nối không hợp lệ.", [
        { loc: ["config", "base_dn"], msg: "Base DN không đúng định dạng." },
        { loc: ["config", "ghost"], msg: "Khoá lạ." },
      ]),
    );
    renderForm([AD], profile({}));
    await submit();
    expect(await screen.findByText("Base DN không đúng định dạng.")).toBeTruthy();
    expect(screen.getByLabelText(/Base DN/).getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByRole("alert").textContent).toBe("Cấu hình kết nối không hợp lệ. Khoá lạ.");
    await userEvent.type(screen.getByLabelText(/Base DN/), "x");
    expect(screen.queryByText("Base DN không đúng định dạng.")).toBeNull();
  });

  it("warns that changing the CA clears stored credentials", () => {
    renderForm([AD], profile({ credentials: { read: {} as never, write: null } }));
    const warning = /Đổi CA sẽ xoá credential đã lưu/;
    expect(screen.queryByText(warning)).toBeNull();
    fireEvent.change(screen.getByLabelText("CA nội bộ (PEM)"), { target: { value: PEM } });
    expect(screen.getByText(warning)).toBeTruthy();
  });
});
