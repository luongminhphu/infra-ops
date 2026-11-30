import { describe, expect, it } from "vitest";
import { filenameFromDisposition } from "./client";

describe("filenameFromDisposition", () => {
  it("reads the RFC 5987 UTF-8 name", () => {
    expect(filenameFromDisposition("attachment; filename*=UTF-8''Ch%E1%BA%A5m%20c%C3%B4ng.eml")).toBe("Chấm công.eml");
  });
  it("prefers filename* and falls back to the quoted name", () => {
    expect(filenameFromDisposition(`attachment; filename="a.xlsx"; filename*=UTF-8''b.xlsx`)).toBe("b.xlsx");
    expect(filenameFromDisposition('attachment; filename="a.xlsx"')).toBe("a.xlsx");
    expect(filenameFromDisposition("attachment; filename*=UTF-8''%E0%A4%A")).toBeUndefined();
    expect(filenameFromDisposition(null)).toBeUndefined();
  });
});
