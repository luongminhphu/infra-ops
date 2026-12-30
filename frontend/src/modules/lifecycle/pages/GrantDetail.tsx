import type { ReactNode } from "react";
import { CircleCheck, TriangleAlert, Zap } from "lucide-react";
import { cn } from "@/core/lib/cn";
import type { GrantType, Tone } from "./grantsShared";

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="space-y-1.5">
    <h3 className="text-sm font-semibold text-muted">{title}</h3>
    {children}
  </section>
);

/** What one grant situation asks for: its flow first, then approvals, evidence and notes. */
export function GrantDetail({ type: t, tone }: { type: GrantType; tone: Tone }) {
  const facts = (
    [
      ["Ghi chú vận hành", t.note],
      ["Nguồn thiết bị", t.source],
      ["Sổ TSCĐ (Finance)", t.fa_impact],
      ["Người yêu cầu", t.requester],
      ["Căn cứ cấp", t.basis],
    ] as const
  ).filter(([, v]) => v);
  return (
    <div className="space-y-4">
      <Section title="Quy trình">
        <ol aria-label="Quy trình">
          {t.steps.map((s, i) => (
            <li key={i} className="relative flex gap-3 pb-2.5 last:pb-0">
              {i < t.steps.length - 1 && <span aria-hidden="true" className="absolute top-6 bottom-0 left-3 w-px bg-line-strong" />}
              <span className={cn("tabular flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold", /duyệt|fad/i.test(s) ? cn(tone.bg, tone.fg) : "bg-surface-2 text-muted")}>{i + 1}</span>
              <span className={cn("min-w-0 pt-0.5", /duyệt|fad/i.test(s) && "font-semibold")}>{s}</span>
            </li>
          ))}
          {t.steps.length === 0 && <li className="text-muted">Chưa khai báo quy trình.</li>}
        </ol>
      </Section>
      <Section title="Phê duyệt">
        {t.approvals.length === 0 ? (
          <p className="flex items-center gap-1.5 text-done">
            <CircleCheck className="size-4" aria-hidden="true" />
            Không cần phê duyệt mua sắm
          </p>
        ) : (
          <ol className="list-decimal pl-5">{t.approvals.map((a) => <li key={a.key}>{a.label}</li>)}</ol>
        )}
        {t.self_approval && (
          <p className="flex items-start gap-2 rounded-sm bg-waiting-soft px-2.5 py-2 text-sm text-waiting">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            {t.self_approval}
          </p>
        )}
      </Section>
      {t.evidence.length > 0 && (
        <Section title="Bằng chứng bắt buộc">
          <ul className="space-y-1.5">
            {t.evidence.map((e) => (
              <li key={e.key} className="flex items-start gap-2">
                <CircleCheck className="mt-0.5 size-4 shrink-0 text-done" aria-hidden="true" />
                <span>
                  {e.label}
                  {e.auto !== "none" && <span className="ml-1.5 inline-flex items-center gap-0.5 rounded-full bg-surface-2 px-1.5 text-xs text-muted"><Zap className="size-3" aria-hidden="true" />Tự động</span>}
                </span>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {facts.length > 0 && (
        <dl className="divide-y divide-line rounded-sm bg-surface-2 px-3">
          {facts.map(([k, v]) => (
            <div key={k} className="py-2">
              <dt className="text-xs text-muted">{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}
