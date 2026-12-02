import { TriangleAlert } from "lucide-react";
import { cn } from "@/core/lib/cn";
import { shadowedBy, toneOf, type GrantCondition, type GrantPolicy } from "./grantsShared";

const same = (a: GrantCondition, b: GrantCondition) => a.question === b.question && a.answer === b.answer;
const yn = (b: boolean) => (b ? "Có" : "Không");
const NUM = ["①", "②", "③", "④", "⑤", "⑥"];

/** Decision diagram built from the data: a root question, one lane per context, then the situations of the lane. */
export function GrantsTree({ policy, selected, onSelect }: { policy: GrantPolicy; selected: string; onSelect: (key: string) => void }) {
  const shadow = shadowedBy(policy.types);
  const text = new Map(policy.questions.map((q) => [q.key, q]));
  const rootKey = policy.types.find((t) => t.when.length > 0)?.when[0]!.question;
  const root = rootKey ? text.get(rootKey) : undefined;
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
  return (
    <div className="space-y-3">
      {root && (
        <div className="flex justify-center">
          <div className="max-w-lg rounded-md border-2 border-primary bg-surface-2 px-4 py-2.5 text-center">
            <span className="block text-xs text-muted">Câu hỏi 1</span>
            <strong className="font-semibold">{root.text}</strong>
          </div>
        </div>
      )}
      <div
        className="grid grid-cols-1 items-stretch gap-4 lg:[grid-template-columns:var(--lanes)]"
        style={{ "--lanes": lanes.map((l) => `minmax(0,${l.ts.length}fr)`).join(" ") } as React.CSSProperties}
      >
        {lanes.map(({ c, ts, common, own, asked }) => {
          const tone = toneOf(policy.contexts, c.key);
          return (
            <div key={c.key} role="group" aria-label={`Làn ${c.name}`} className="flex min-w-0 flex-col gap-2">
              <div className="flex min-h-12 items-end justify-center">
                {common.length > 0 && (
                  <span className="rounded-full border border-line-strong bg-surface px-2.5 py-0.5 text-center text-xs font-medium">
                    {common.map((w) => (w.question === rootKey ? yn(w.answer) : `${yn(w.answer)}: ${text.get(w.question)?.text ?? w.question}`)).join(" · ")}
                  </span>
                )}
              </div>
              <div className={cn("flex min-h-14 items-center gap-2.5 rounded-md px-3 py-2", tone.bg)}>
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
                  <div key={k} className="flex flex-col items-center gap-1.5">
                    <span aria-hidden="true" className="h-3 w-0.5 bg-line-strong" />
                    <div className="flex min-h-16 w-full max-w-sm flex-col items-center justify-center rounded-md border border-dashed border-line-strong bg-surface-2 px-3 py-2 text-center font-medium">
                      {q?.auto === "valuable_device" && <span className="block text-xs font-normal text-muted">Tự nhận theo loại thiết bị</span>}
                      <span>
                        {asked.length > 1 && <span aria-hidden="true">{NUM[i]} </span>}
                        {q?.text ?? k}
                      </span>
                    </div>
                  </div>
                );
              })}
              {Array.from({ length: maxAsked - asked.length }, (_, i) => (
                <div key={`pad-${i}`} aria-hidden="true" className="hidden min-h-[4.875rem] lg:block" />
              ))}
              <div
                className="mt-auto grid grid-cols-1 gap-2 pt-1 sm:[grid-template-columns:var(--leaves)]"
                style={{ "--leaves": `repeat(${ts.length},minmax(0,1fr))` } as React.CSSProperties}
              >
                {ts.map((t) => (
                  <div key={t.key} className="flex flex-col gap-1">
                    <span className="flex min-h-8 items-end justify-center text-center text-xs font-medium text-muted">
                      <span aria-hidden="true">
                        {own(t).length === 0
                          ? " "
                          : own(t).map((w) => (asked.length > 1 ? `${NUM[asked.indexOf(w.question)] ?? ""} ${yn(w.answer)}` : yn(w.answer))).join(" · ")}
                      </span>
                      <span className="sr-only">{own(t).map((w) => `${yn(w.answer)}: ${text.get(w.question)?.text ?? w.question}`).join(" · ")}</span>
                    </span>
                    <button
                      type="button"
                      aria-pressed={selected === t.key}
                      onClick={() => onSelect(t.key)}
                      className={cn(
                        "flex h-full cursor-pointer flex-col items-start gap-1 rounded-md border-2 bg-surface p-2.5 text-left",
                        selected === t.key ? tone.ring : "border-line hover:border-line-strong",
                      )}
                    >
                      <span className={cn("rounded-full px-2 text-sm font-semibold", tone.fg, tone.bg)}>{t.code}</span>
                      <strong className="font-semibold">{t.name}</strong>
                      {shadow.has(t.key) && (
                        <span className="flex items-center gap-1 text-xs text-waiting">
                          <TriangleAlert className="size-3.5 shrink-0" aria-hidden="true" />
                          Bị {shadow.get(t.key)} che
                        </span>
                      )}
                      <span className="text-xs text-muted">{t.approvals.length > 0 ? `${t.approvals.length} cấp duyệt` : "Không cần duyệt mua sắm"}</span>
                    </button>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
