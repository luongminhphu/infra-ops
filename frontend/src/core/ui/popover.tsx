import { useEffect, useId, useLayoutEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { Button } from "./button";

export type PopoverSide = "right" | "left" | "bottom" | "top";
interface Box { top: number; left: number; right: number; bottom: number }

const GAP = 12; // room for the arrow between the anchor and the bubble
const EDGE = 8; // the bubble never touches the edge of the window
const CORNER = 20; // the arrow stays clear of the rounded corners
const SHEET_BELOW = 640; // Tailwind `sm`

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(v, hi));

/** Beside the anchor when a side is wide enough (full window height for the content), else on the roomier of below / above.
 * `arrow` is the distance of the arrow from the bubble's top (left / right) or left edge (below / above). */
export function placePopover(a: Box, size: { width: number; height: number }, view: { width: number; height: number }) {
  const cx = (a.left + a.right) / 2;
  const cy = (a.top + a.bottom) / 2;
  const fits = (room: number) => room >= size.width + GAP + EDGE;
  const side: PopoverSide = fits(view.width - a.right) ? "right" : fits(a.left) ? "left" : view.height - a.bottom >= a.top ? "bottom" : "top";
  if (side === "right" || side === "left") {
    const maxHeight = view.height - 2 * EDGE;
    const h = Math.min(size.height, maxHeight);
    const top = clamp(cy - h / 2, EDGE, view.height - EDGE - h);
    return { side, top, left: side === "right" ? a.right + GAP : a.left - GAP - size.width, maxHeight, arrow: clamp(cy - top, CORNER, h - CORNER) };
  }
  const maxHeight = Math.max(160, (side === "bottom" ? view.height - a.bottom : a.top) - GAP - EDGE);
  const h = Math.min(size.height, maxHeight);
  const left = clamp(cx - size.width / 2, EDGE, view.width - EDGE - size.width);
  return { side, top: side === "bottom" ? a.bottom + GAP : a.top - GAP - h, left, maxHeight, arrow: clamp(cx - left, CORNER, size.width - CORNER) };
}

/**
 * Non-modal bubble whose arrow points at the control that opened it (Apple HIG "Popovers"); on phones a modal bottom
 * sheet with a close button. A click outside, Esc, or moving focus away closes it. The trigger owns the state: give it
 * aria-haspopup="dialog" + aria-expanded and toggle on click (a press on the anchor is left to the trigger).
 * Keep it mounted with its last content after closing so it can fade out. Do not nest a HelpTip or another popover in it.
 */
export function Popover({ open, anchor, onClose, title, description, children }: {
  open: boolean;
  anchor: HTMLElement | null;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
}) {
  const titleId = useId();
  const root = useRef<HTMLDialogElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });

  useLayoutEffect(() => {
    const el = root.current;
    if (!open || !anchor || !el) return;

    const narrow = window.innerWidth < SHEET_BELOW;
    // Browsers without the Popover API get the modal sheet at any width.
    const sheet = narrow || !el.showPopover;
    const place = () => {
      const a = anchor.getBoundingClientRect();
      if (!anchor.isConnected || a.bottom < 0 || a.top > window.innerHeight) return close.current();
      // Natural height without resetting max-height, which would lose the scroll position.
      const height = head.current!.offsetHeight + body.current!.scrollHeight + 2;
      const p = placePopover(a, { width: el.offsetWidth, height }, { width: window.innerWidth, height: window.innerHeight });
      el.dataset.side = p.side;
      el.style.top = `${p.top}px`;
      el.style.left = `${p.left}px`;
      el.style.maxHeight = `${p.maxHeight}px`;
      el.style.setProperty("--arrow", `${p.arrow}px`);
    };
    if (sheet) {
      el.dataset.side = "sheet";
      el.removeAttribute("style");
      el.showModal();
    } else {
      el.dataset.side = "right";
      // "manual", not "auto": light dismiss would close on press and the click on the same trigger would open it again.
      el.showPopover();
      place();
    }
    body.current!.scrollTop = 0;
    body.current!.focus({ preventScroll: true });

    const onOutside = (e: Event) => {
      const t = e.target as Node;
      // The target of a press on the sheet's backdrop is the dialog itself.
      if (sheet ? t === el : !el.contains(t) && !anchor.contains(t)) close.current();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        anchor.focus({ preventScroll: true });
        close.current();
      }
      if (e.key !== "Tab" || sheet) return;
      // Tab past either end: step back to the trigger first, so the browser moves on from there.
      const stops = [...el.querySelectorAll<HTMLElement>("a[href], button, input, select, textarea, [tabindex='0']")].filter((x) => x.getClientRects().length > 0);
      if (document.activeElement === stops.at(e.shiftKey ? 0 : -1)) anchor.focus({ preventScroll: true });
    };
    const onScroll = (e: Event) => {
      if (el.contains(e.target as Node)) return;
      // The page scrolls: follow the trigger. A box around the trigger scrolls: it may slide under the box's edge, so close.
      if (e.target === document) place();
      else if ((e.target as Node).contains(anchor)) close.current();
    };
    const onResize = () => {
      // Height alone changes when a phone hides its address bar: the sheet stays.
      if (window.innerWidth < SHEET_BELOW !== narrow) close.current();
      else if (!sheet) place();
    };
    document.addEventListener("pointerdown", onOutside);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onResize);
    if (!sheet) {
      document.addEventListener("focusin", onOutside);
      window.addEventListener("scroll", onScroll, true);
    }
    return () => {
      document.removeEventListener("pointerdown", onOutside);
      document.removeEventListener("focusin", onOutside);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
      const inside = el.contains(document.activeElement);
      if (sheet) el.close();
      else el.hidePopover();
      if (inside) anchor.focus({ preventScroll: true });
    };
  }, [open, anchor]);

  return (
    // React 18 does not know `popover`; the spread passes the native attribute through.
    <dialog ref={root} {...{ popover: "manual" }} onCancel={onClose} aria-labelledby={titleId} className="popover m-0 border border-line-strong bg-surface text-ink shadow-xl">
      <div ref={head} className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 id={titleId} className="text-lg font-semibold text-pretty">{title}</h2>
          {description && <div className="mt-0.5 text-sm text-muted text-pretty">{description}</div>}
        </div>
        <Button variant="ghost" size="icon" aria-label="Đóng" onClick={onClose} className="-mt-1 -mr-1 shrink-0 sm:hidden">
          <X className="size-4" aria-hidden="true" />
        </Button>
      </div>
      {/* Scrollable region must be keyboard-focusable (WCAG 2.1.1). */}
      <div ref={body} tabIndex={0} role="region" aria-labelledby={titleId} className="min-h-0 overflow-y-auto overscroll-contain rounded-b-md px-4 py-3 focus-visible:-outline-offset-2">
        {children}
      </div>
      <span aria-hidden="true" className="popover-arrow bg-surface border-line-strong" />
    </dialog>
  );
}
