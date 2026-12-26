import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { ConnectionProfile, ConnectorType } from "@/core/api/types";
import { isoDateVn } from "@/core/lib/format";
import { toVnDate } from "@/core/ui/date-input";

// The field inserts the slashes itself.
const digits = (iso: string) => toVnDate(iso).replaceAll("/", "");

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("@/core/api/client", () => ({ api: apiMock, errorMessage: String }));
vi.mock("sonner", () => ({ toast: { success: vi.fn() } }));

import { CredentialDialog } from "./CredentialDialog";

const GRAPH = {
  system_type: "msgraph", expiry_required: true, credential_help: { read: "Cần User.Read.All." },
  auth_types: [
    {
      key: "oauth2_client_credentials", label: "Client secret",
      fields: [
        { name: "client_id", label: "Client ID", secret: false, required: true, multiline: false, help: "" },
        { name: "client_secret", label: "Client secret", secret: true, required: true, multiline: false, help: "" },
      ],
    },
  ],
} as unknown as ConnectorType;
const profile = { id: "p1", credentials: { read: null, write: { public: { client_id: "ABC" } } } } as unknown as ConnectionProfile;

function renderDialog() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CredentialDialog open onClose={() => {}} profile={profile} type={GRAPH} purpose="read" />
    </QueryClientProvider>,
  );
}
const save = () => userEvent.click(screen.getByRole("button", { name: "Lưu credential" }));

describe("CredentialDialog", () => {
  beforeAll(() => {
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; };
  });
  beforeEach(() => {
    apiMock.mockReset().mockResolvedValue({}); // braces: a returned function would run as teardown
  });

  it("requires a future expiry date for Graph and shows the permission help", async () => {
    renderDialog();
    expect(screen.getByText("Cần User.Read.All.")).toBeTruthy();
    await userEvent.type(screen.getByLabelText(/Client ID/), "me");
    await userEvent.type(screen.getByLabelText(/^Client secret/), "s3cret");
    await save();
    expect(screen.getByText("Nhập ngày hết hạn.")).toBeTruthy();
    const date = screen.getByLabelText(/Ngày hết hạn/);
    await userEvent.type(date, digits(isoDateVn()));
    expect(screen.getByText("Ngày hết hạn phải sau hôm nay.")).toBeTruthy();
    await save();
    expect(apiMock).not.toHaveBeenCalled();
    await userEvent.clear(date);
    await userEvent.type(date, digits(isoDateVn(1)));
    await save();
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(1));
  });

  it("warns, without blocking, when Read and Write use the same account", async () => {
    renderDialog();
    const warning = /dùng chung tài khoản/;
    expect(screen.queryByText(warning)).toBeNull();
    await userEvent.type(screen.getByLabelText(/Client ID/), "abc");
    expect(screen.getByText(warning)).toBeTruthy();
  });
});
