import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ me: { nav: [{ module: "lifecycle", label: "Vòng đời", items: [{ label: "Đối soát theo Mã NV", path: "/lifecycle/reconciliation", icon: "git-compare-arrows" }] }] } }),
}));

import { useTools } from "./Tools";

describe("useTools", () => {
  it("aliases the retired SDP-missing-IDs key to the reconciliation tab", () => {
    const { result } = renderHook(() => useTools());
    const t = result.current.get("lifecycle.sdp-missing-ids");
    expect(t?.path).toBe("/lifecycle/reconciliation?tab=sdp-missing-ids");
    expect(t?.label).toBe("User SDP thiếu Mã NV");
  });
});
