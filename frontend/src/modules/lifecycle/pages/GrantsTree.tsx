import { ArrowDown, Grid3x3, TriangleAlert } from "lucide-react";
import { cn } from "@/core/lib/cn";
import { shadowedBy, toneOf, type GrantCondition, type GrantPolicy } from "./grantsShared";

const same = (a: GrantCondition, b: GrantCondition) => a.question === b.question && a.answer === b.answer;
const yn = (b: boolean) => (b ? "Có" : "Không");
const NUM = ["①", "②", "③", "④", "⑤", "⑥"];

/** Decision diagram built from the data: one lane per context (its summary says when it applies), then the questions
 * that tell the situations of that lane apart. Conditions shared by the whole lane define the context, so they are not repeated. */
export function GrantsTree({ policy, selected, onSelect, onOpenMatrix }: { policy: GrantPolicy; selected: string; onSelect: (key: string, anchor: HTMLElement) => void; onOpenMatrix?: () => void }) {
  const shadow = shadowedBy(policy.types);
  const text = new Map(policy.questions.map((q) => [q.key, q]));
  const lanes = policy.contexts
    .map((c) => {
      const ts = policy.types.filter((t) => t.context === c.key);
      const common = (ts[0]?.when ?? []).filter((w) => ts.every((t) => t.when.some((x) => same(x, w))));
      const own = (t: (typeof ts)[number]) => t.when.filter((w) => !common.some((x) => same(x, w)));
      const asked = [...new Set(ts.flatMap((t) => own(t).map((w) => w.question)))];
      return { c, ts, common, own, asked };
    })
    .filter((l) => l.ts.length > 0);

  const maxAsked = Math.max(0, ...lanes.map((l) => l.asked.length));
  // Two neighbouring lanes whose shared conditions differ only in the answer to one question (e.g. B Adhoc vs C Exception:
  // "within standard?") get a decision block above them, so the split between the contexts is drawn, not implied.
  const splits = lanes.flatMap((l, i) => {
    const r = lanes[i + 1];
    if (!r) return [];
    const diff = l.common.filter((w) => !r.common.some((x) => same(x, w)));
    const rdiff = r.common.filter((w) => !l.common.some((x) => same(x, w)));
    const [a] = diff;
    const [b] = rdiff;
    if (diff.length !== 1 || rdiff.length !== 1 || !a || !b || a.question !== b.question) return [];
    return [{ at: i, q: text.get(a.question)?.text ?? a.question, left: { lane: l, answer: a.answer }, right: { lane: r, answer: b.answer } }];
  });
  const splitAt = new Map(splits.map((x) => [x.at, x]));
  return (
    <div className="space-y-3">
      <div
        className="group/lanes grid grid-cols-1 items-stretch gap-x-4 gap-y-3 lg:[grid-template-columns:var(--lanes)]"
        style={{ "--lanes": lanes.map((l) => `minmax(0,${l.ts.length}fr)`).join(" ") } as React.CSSProperties}
      >
        {lanes.map(({ c, ts, own, asked }, li) => {
          const tone = toneOf(policy.contexts, c.key);
          const split = splitAt.get(li);
          const branch = (side: { lane: (typeof lanes)[number]; answer: boolean }) => {
            const t = toneOf(policy.contexts, side.lane.c.key);
            return (
              <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold", t.fg, t.bg)}>
                {yn(side.answer)}
                <ArrowDown className="size-3.5" aria-hidden="true" />
                {side.lane.c.key.slice(0, 1).toUpperCase()} · {side.lane.c.name}
              </span>
            );
          };
          return [
            split && (
              <div
                key={`split-${c.key}`}
                role="group"
                aria-label={`Phân biệt ${split.left.lane.c.name} và ${split.right.lane.c.name}`}
                className="relative rounded-lg border-2 border-dashed border-line-strong bg-surface p-3 lg:row-start-1 lg:[grid-column:var(--span)]"
                style={{ "--span": `${li + 1} / span 2` } as React.CSSProperties}
              >
                <p className="text-center text-xs text-muted">
                  Phân biệt {split.left.lane.c.name} và {split.right.lane.c.name}
                </p>
                <p className="mt-0.5 text-center font-semibold">{split.q}</p>
                <div className="mt-2 grid grid-cols-2 gap-2 lg:[grid-template-columns:var(--halves)]" style={{ "--halves": `${split.left.lane.ts.length}fr ${split.right.lane.ts.length}fr` } as React.CSSProperties}>
                  <div className="flex justify-center">{branch(split.left)}</div>
                  <div className="flex justify-center">{branch(split.right)}</div>
                </div>
                {onOpenMatrix && (
                  <div className="mt-2 flex justify-center">
                    {/* the pseudo-element stretches the real button over the whole block */}
                    <button type="button" onClick={onOpenMatrix} className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium text-primary underline after:absolute after:inset-0 after:content-['']">
                      <Grid3x3 className="size-3.5" aria-hidden="true" />
                      Xem ma trận phân cấp nhân viên
                    </button>
                  </div>
                )}
              </div>
            ),
            <div
              key={c.key}
              role="group"
              aria-label={`Làn ${c.name}`}
              style={{ "--rows": `${splits.length > 0 ? 2 : 1} / span ${3 + maxAsked}` } as React.CSSProperties}
              className={cn(
                // A lane is a tinted swimlane; hovering / focusing one lifts it and dims the others (selected lane stays lit).
                // At lg the lanes share one row grid (subgrid): head, list, each question, labels and cards line up and match heights.
                "relative flex min-w-0 flex-col gap-2 rounded-lg border-2 bg-surface-2 p-2.5 lg:grid lg:grid-rows-subgrid lg:gap-y-2 lg:[grid-row:var(--rows)] motion-safe:transition-[opacity,border-color,box-shadow] motion-safe:duration-200",
                "hover:shadow-md focus-within:shadow-md",
                // Dimming is a surface-coloured veil (not text opacity), so the text keeps its contrast; it never blocks clicks.
                "after:pointer-events-none after:absolute after:inset-0 after:rounded-lg after:bg-surface after:opacity-0 after:content-[''] motion-safe:after:transition-opacity",
                tone.lane,
                ts.some((t) => t.key === selected)
                  ? cn(tone.ring, "shadow-sm")
                  : "border-transparent lg:group-hover/lanes:[&:not(:hover):not(:focus-within)]:after:opacity-45",
              )}
            >
              <div className={cn("flex h-full items-center gap-2.5 rounded-md px-3 py-2", tone.bg)}>
                <span aria-hidden="true" className={cn("flex size-7 shrink-0 items-center justify-center rounded-sm border bg-surface font-semibold", tone.fg, tone.ring)}>
                  {c.key.slice(0, 1).toUpperCase()}
                </span>
                <span className="flex min-w-0 flex-col">
                  <strong className={cn("font-semibold", tone.fg)}>{c.name}</strong>
                  {c.summary && <span className="text-xs text-muted">{c.summary}</span>}
                </span>
              </div>
              {asked.map((k, i) => {
                const q = text.get(k);
                return (
                  <div key={k} className="flex">
                    <div className="flex h-full w-full flex-col items-center justify-center rounded-md border border-dashed border-line-strong bg-surface px-3 py-2 text-center font-medium">
                      {q?.auto === "valuable_device" && <span className="block text-xs font-normal text-muted">Phân loại thiết bị</span>}
                      <span>
                        {asked.length > 1 && <span aria-hidden="true">{NUM[i]} </span>}
                        {q?.text ?? k}
                      </span>
                    </div>
                  </div>
                );
              })}
              {Array.from({ length: maxAsked - asked.length }, (_, i) => (
                <div key={`pad-${i}`} aria-hidden="true" className="hidden lg:block" />
              ))}
              <div
                aria-hidden="true"
                className="hidden items-end gap-2 sm:grid sm:[grid-template-columns:var(--leaves)]"
                style={{ "--leaves": `repeat(${ts.length},minmax(0,1fr))` } as React.CSSProperties}
              >
                {ts.map((t) => (
                  <span key={t.key} className="text-center text-xs font-medium text-muted">
                    {own(t).length === 0
                      ? " "
                      : own(t).map((w) => (asked.length > 1 ? `${NUM[asked.indexOf(w.question)] ?? ""} ${yn(w.answer)}` : yn(w.answer))).join(" · ")}
                  </span>
                ))}
              </div>
              <div
                className="grid grid-cols-1 gap-2 sm:[grid-template-columns:var(--leaves)]"
                style={{ "--leaves": `repeat(${ts.length},minmax(0,1fr))` } as React.CSSProperties}
              >
                {ts.map((t) => (
                  <button
                    key={t.key}
                    type="button"
                    aria-haspopup="dialog"
                    aria-expanded={selected === t.key}
                    onClick={(e) => onSelect(t.key, e.currentTarget)}
                    className={cn(
                      "flex h-full cursor-pointer flex-col items-start gap-1 rounded-md border-2 bg-surface p-2.5 text-left motion-safe:transition-[border-color,box-shadow,scale] motion-safe:duration-150 motion-safe:active:scale-[0.98]",
                      selected === t.key ? cn(tone.ring, "shadow-md") : "border-line hover:border-line-strong hover:shadow-md",
                    )}
                  >
                    <span className={cn("rounded-full px-2 text-sm font-semibold", tone.fg, tone.bg)}>{t.code}</span>
                    <strong className="font-semibold">{t.name}</strong>
                    <span className="sr-only">{own(t).map((w) => `${yn(w.answer)}: ${text.get(w.question)?.text ?? w.question}`).join(" · ")}</span>
                    {shadow.has(t.key) && (
                      <span className="flex items-center gap-1 text-xs text-waiting">
                        <TriangleAlert className="size-3.5 shrink-0" aria-hidden="true" />
                        Bị {shadow.get(t.key)} che
                      </span>
                    )}
                    <span className="mt-auto text-xs text-muted">{t.approvals.length > 0 ? `${t.approvals.length} cấp duyệt` : "Không cần duyệt mua sắm"}</span>
                  </button>
                ))}
              </div>
            </div>,
          ];
        })}
      </div>
    </div>
  );
}
