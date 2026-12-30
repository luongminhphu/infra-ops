import { describe, expect, it } from "vitest";
import { placePopover } from "./popover";

const box = (left: number, top: number, w = 150, h = 120) => ({ left, top, right: left + w, bottom: top + h });
const size = { width: 416, height: 600 };

describe("placePopover", () => {
  it("prefers the right, then the left, and points the arrow at the middle of the anchor", () => {
    const view = { width: 1366, height: 768 };
    const r = placePopover(box(300, 500), size, view);
    expect(r).toMatchObject({ side: "right", left: 462 });
    expect(r.top + r.arrow).toBe(560);
    expect(r.top + 600).toBeLessThanOrEqual(760);
    expect(placePopover(box(1200, 500), size, view)).toMatchObject({ side: "left", left: 1200 - 12 - 416 });
  });

  it("goes below or above (the roomier one) when neither side is wide enough, inside the window", () => {
    const view = { width: 768, height: 1024 };
    expect(placePopover(box(200, 100, 400), size, view)).toMatchObject({ side: "bottom", top: 232 });
    const up = placePopover(box(200, 800, 400), size, view);
    expect(up).toMatchObject({ side: "top", top: 800 - 12 - 600 });
    expect(up.left + up.arrow).toBe(400);
  });

  it("caps the height to the room and keeps the arrow off the corners", () => {
    const view = { width: 1366, height: 500 };
    const r = placePopover(box(300, 440, 150, 50), size, view);
    expect(r).toMatchObject({ top: 8, maxHeight: 484, arrow: 457 });
    expect(placePopover(box(300, 490, 150, 50), size, view).arrow).toBe(464);
  });
});
