import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleAlert, Pencil, Plus, Trash2, TriangleAlert, ChevronRight } from "lucide-react";
import { toast } from "sonner";
import { api, errorDetails } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { cn } from "@/core/lib/cn";
import { Button } from "@/core/ui/button";
import { Dialog } from "@/core/ui/dialog";
import { Field, Input, Select } from "@/core/ui/field";
import { Panel } from "@/core/ui/feedback";
import {
  API,
  POLICY_KEY,
  TYPE_STYLE,
  slugKey,
  type EvidenceAuto,
  type GrantEvidence,
  type GrantItem,
  type GrantType,
  type PolicyOut,
  type TypeKey,
} from "./grantsShared";

type ViewKey = "all" | "it" | "fin";
const VIEWS: { key: ViewKey; label: string; hint: string; show: Record<"who" | "basis" | "approve" | "fa", boolean> }[] = [
  { key: "all", label: "Tất cả", hint: "Đủ các cột của ma trận.", show: { who: true, basis: true, approve: true, fa: true } },
  { key: "it", label: "IT Helpdesk", hint: "Ai yêu cầu, căn cứ, bằng chứng cần thu trước khi bàn giao.", show: { who: true, basis: true, approve: false, fa: false } },
  { key: "fin", label: "Finance", hint: "Ai duyệt, nguồn thiết bị, sổ TSCĐ thay đổi gì, bằng chứng để đối soát.", show: { who: false, basis: false, approve: true, fa: true } },
];
const AUTO_LABEL: Record<EvidenceAuto, string> = { none: "Không (IT tick)", request: "Job từ request", handover_signed: "Biên bản bàn giao đã ký" };

function TypeBadge({ t, className }: { t: Pick<GrantType, "key" | "name">; className?: string }) {
  const s = TYPE_STYLE[t.key];
  return (
    <span className={cn("inline-flex h-6 items-center gap-1 rounded-full px-2 text-sm font-medium whitespace-nowrap", s.fg, s.bg, className)}>
      <s.icon className="size-3.5" aria-hidden="true" />
      {t.name}
    </span>
  );
}
export { TypeBadge };

export function GrantsMatrix({ types }: { types: GrantType[] }) {
  const { can } = useAuth();
  const [view, setView] = useState<ViewKey>("all");
  const [sel, setSel] = useState<TypeKey>("onboarding");
  const [editing, setEditing] = useState(false);
  const v = VIEWS.find((x) => x.key === view)!;
  const t = types.find((x) => x.key === sel) ?? types[0]!;
  const steps = [
    { step: "Yêu cầu", who: t.requester, what: "tạo ticket / RTR", own: false },
    ...t.approvals.map((a, i) => ({ step: `Duyệt ${i + 1}`, who: a.label, what: "phê duyệt trên SDP", own: true })),
    { step: "Cấp phát", who: "IT Helpdesk", what: "bàn giao + thu bằng chứng", own: false },
    { step: "Kiểm soát", who: "FAD", what: "đối soát sổ TSCĐ", own: false },
  ];
  const s = TYPE_STYLE[t.key];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <div role="group" aria-label="Góc nhìn" className="inline-flex gap-1 rounded-md bg-surface-2 p-1">
            {VIEWS.map((x) => (
              <button
                key={x.key}
                type="button"
                aria-pressed={view === x.key}
                onClick={() => setView(x.key)}
                className={cn("h-7 cursor-pointer rounded-sm px-3 text-sm", view === x.key ? "bg-surface font-semibold text-primary shadow-card" : "text-muted hover:text-ink")}
              >
                {x.label}
              </button>
            ))}
          </div>
          <p className="text-sm text-muted">{v.hint}</p>
        </div>
        {can("lifecycle.grant.manage") && (
          <Button onClick={() => setEditing(true)}>
            <Pencil className="size-4" aria-hidden="true" />
            Sửa ma trận
          </Button>
        )}
      </div>

      <div role="group" aria-label="Loại cấp phát" className="grid grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-2">
        {types.map((x) => {
          const st = TYPE_STYLE[x.key];
          return (
            <button
              key={x.key}
              type="button"
              aria-pressed={sel === x.key}
              onClick={() => setSel(x.key)}
              className={cn("flex cursor-pointer flex-col items-start gap-1.5 rounded-md border bg-surface p-3 text-left", sel === x.key ? cn("border-2", st.ring) : "border-line hover:border-line-strong")}
            >
              <span className="flex items-center gap-2">
                <span className={cn("flex size-7 items-center justify-center rounded-sm", st.fg, st.bg)}>
                  <st.icon className="size-4" aria-hidden="true" />
                </span>
                <strong className="font-semibold">{x.name}</strong>
              </span>
              <span className="text-sm text-muted">{x.summary}</span>
            </button>
          );
        })}
      </div>

      <Panel title={t.name} description={t.summary} actions={<TypeBadge t={t} />} bodyClassName="space-y-4">
        <ol aria-label="Luồng duyệt" className="flex flex-wrap items-stretch gap-2">
          {steps.map((f, i) => (
            <li key={i} className="flex min-w-0 items-center gap-2">
              <div className={cn("flex flex-col gap-0.5 rounded-md border px-3 py-2", f.own ? cn(s.bg, "border-transparent") : "border-line bg-surface-2")}>
                <span className="text-xs text-muted">{f.step}</span>
                <span className="font-semibold">{f.who}</span>
                <span className="text-xs text-muted">{f.what}</span>
              </div>
              {i < steps.length - 1 && <ChevronRight className="size-4 shrink-0 text-muted" aria-hidden="true" />}
            </li>
          ))}
        </ol>
        {t.escalation && (
          <p className="flex items-start gap-2 rounded-sm bg-waiting-soft px-2.5 py-2 text-sm text-waiting">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span>
              <strong className="font-semibold">Điều kiện nâng cấp duyệt:</strong> {t.escalation}
            </span>
          </p>
        )}
        <div className="grid grid-cols-[repeat(auto-fit,minmax(240px,1fr))] gap-4 text-base">
          <div>
            <h3 className="mb-1.5 text-sm font-semibold text-muted">Bằng chứng bắt buộc</h3>
            <ul className="space-y-1.5">
              {t.evidence.map((e) => (
                <li key={e.key} className="flex items-start gap-2">
                  <CircleCheck className="mt-0.5 size-4 shrink-0 text-done" aria-hidden="true" />
                  <span>
                    {e.label}
                    {e.auto !== "none" && <span className="ml-1.5 rounded-full bg-done-soft px-1.5 text-xs text-done">Tự động</span>}
                  </span>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="mb-1.5 text-sm font-semibold text-muted">Nguồn thiết bị</h3>
            <p>{t.source}</p>
            <h3 className="mb-1.5 mt-3 text-sm font-semibold text-muted">Sổ TSCĐ (Finance)</h3>
            <p>{t.fa_impact}</p>
          </div>
          <div>
            <h3 className="mb-1.5 text-sm font-semibold text-muted">Căn cứ cấp</h3>
            <p>{t.basis}</p>
            <h3 className="mb-1.5 mt-3 text-sm font-semibold text-muted">Phạm vi</h3>
            <p>{t.scope}</p>
          </div>
        </div>
      </Panel>

      <Panel
        title="Toàn bộ ma trận"
        description="FAD kiểm soát mọi loại: đối soát hằng tháng biên bản bàn giao / thu hồi với sổ TSCĐ"
        bodyClassName="p-0"
      >
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Toàn bộ ma trận">
          <table className="w-full min-w-[900px] border-collapse text-sm">
            <thead>
              <tr className="bg-surface-2 text-left text-muted">
                <th scope="col" className="p-2.5 font-semibold">Loại</th>
                {v.show.who && <th scope="col" className="p-2.5 font-semibold">Người nhận · Người yêu cầu</th>}
                {v.show.basis && <th scope="col" className="p-2.5 font-semibold">Căn cứ cấp</th>}
                {v.show.approve && <th scope="col" className="p-2.5 font-semibold">Phê duyệt</th>}
                {v.show.fa && <th scope="col" className="p-2.5 font-semibold">Nguồn · Sổ TSCĐ</th>}
                <th scope="col" className="p-2.5 font-semibold">Bằng chứng bắt buộc</th>
              </tr>
            </thead>
            <tbody>
              {types.map((x) => (
                <tr key={x.key} className={cn("border-t border-line align-top", x.key === sel && "bg-surface-2")}>
                  <th scope="row" className="p-2.5 text-left font-normal">
                    <TypeBadge t={x} />
                    <span className="mt-1.5 block text-muted">{x.summary}</span>
                  </th>
                  {v.show.who && (
                    <td className="p-2.5">
                      {x.recipients}
                      <span className="mt-1 block text-muted">Yêu cầu: {x.requester}</span>
                    </td>
                  )}
                  {v.show.basis && <td className="p-2.5">{x.basis}</td>}
                  {v.show.approve && (
                    <td className="p-2.5">
                      <ol className="list-decimal pl-4">{x.approvals.map((a) => <li key={a.key}>{a.label}</li>)}</ol>
                      {x.escalation && <span className="mt-1 block text-xs text-waiting">{x.escalation}</span>}
                    </td>
                  )}
                  {v.show.fa && (
                    <td className="p-2.5">
                      {x.source}
                      <span className="mt-1 block text-muted">{x.fa_impact}</span>
                    </td>
                  )}
                  <td className="p-2.5">
                    <ul className="list-disc pl-4">{x.evidence.map((e) => <li key={e.key}>{e.label}</li>)}</ul>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      {editing && <EditDialog types={types} onClose={() => setEditing(false)} />}
    </div>
  );
}

const TEXT_FIELDS: { key: "name" | "summary" | "recipients" | "requester" | "scope" | "basis" | "escalation" | "source" | "fa_impact"; label: string; max: number }[] = [
  { key: "name", label: "Tên loại", max: 60 },
  { key: "summary", label: "Mô tả ngắn", max: 200 },
  { key: "recipients", label: "Người nhận", max: 300 },
  { key: "requester", label: "Người yêu cầu", max: 300 },
  { key: "scope", label: "Phạm vi", max: 500 },
  { key: "basis", label: "Căn cứ cấp", max: 500 },
  { key: "escalation", label: "Điều kiện nâng cấp duyệt", max: 300 },
  { key: "source", label: "Nguồn thiết bị", max: 300 },
  { key: "fa_impact", label: "Sổ TSCĐ", max: 300 },
];

function EditDialog({ types, onClose }: { types: GrantType[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<GrantType[]>(() => structuredClone(types));
  const [sel, setSel] = useState<TypeKey>(types[0]!.key);
  const [submitted, setSubmitted] = useState(false);
  const [err, setErr] = useState("");
  const t = draft.find((x) => x.key === sel)!;
  const patch = (p: Partial<GrantType>) => setDraft((d) => d.map((x) => (x.key === sel ? { ...x, ...p } : x)));

  const save = useMutation({
    mutationFn: (body: { types: GrantType[] }) => api<PolicyOut>(`${API}/policy`, { method: "PUT", json: body }),
    onSuccess: (out) => {
      qc.setQueryData(POLICY_KEY, out);
      toast.success("Đã lưu ma trận loại cấp phát");
      onClose();
    },
    onError: (e) => setErr(errorDetails(e)),
  });

  const submit = () => {
    setSubmitted(true);
    setErr("");
    const bad = draft.some((x) => !x.name.trim() || x.approvals.some((a) => !a.label.trim()) || x.evidence.some((a) => !a.label.trim()));
    if (bad) return;
    // New rows (empty key) get a stable key from their label; existing keys never change.
    const withKeys = <T extends GrantItem>(items: T[]): T[] => {
      const taken = new Set(items.map((i) => i.key).filter(Boolean));
      return items.map((i) => {
        if (i.key) return { ...i, label: i.label.trim() };
        const key = slugKey(i.label, taken);
        taken.add(key);
        return { ...i, key, label: i.label.trim() };
      });
    };
    save.mutate({
      types: draft.map((x) => ({ ...x, name: x.name.trim(), approvals: withKeys(x.approvals), evidence: withKeys(x.evidence) })),
    });
  };

  const setApproval = (i: number, label: string) => patch({ approvals: t.approvals.map((a, j) => (j === i ? { ...a, label } : a)) });
  const setEvidence = (i: number, p: Partial<GrantEvidence>) => patch({ evidence: t.evidence.map((a, j) => (j === i ? { ...a, ...p } : a)) });

  return (
    <Dialog
      open
      onClose={onClose}
      size="lg"
      title="Sửa ma trận loại cấp phát"
      footer={
        <>
          <Button onClick={onClose}>Huỷ</Button>
          <Button variant="primary" loading={save.isPending} onClick={submit}>
            Lưu ma trận
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {err && (
          <p role="alert" className="flex items-start gap-2 rounded-sm border border-failed/30 bg-failed-soft p-2 text-sm">
            <CircleAlert className="mt-0.5 size-4 shrink-0 text-failed" aria-hidden="true" />
            {err}
          </p>
        )}
        <Field label="Loại cần sửa" hint="Bấm Lưu ma trận để lưu tất cả các loại đã sửa.">
          <Select value={sel} onChange={(e) => setSel(e.target.value as TypeKey)}>
            {draft.map((x) => (
              <option key={x.key} value={x.key}>{x.name || x.key}</option>
            ))}
          </Select>
        </Field>
        {TEXT_FIELDS.map((f) => (
          <Field key={f.key} label={f.label} required={f.key === "name"} error="Không được để trống." showError={submitted && f.key === "name" && !t.name.trim()}>
            <Input value={t[f.key]} maxLength={f.max} onChange={(e) => patch({ [f.key]: e.target.value })} />
          </Field>
        ))}

        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">Phê duyệt (theo thứ tự)</legend>
          {t.approvals.map((a, i) => (
            <div key={a.key || `n${i}`} className="flex items-start gap-2">
              <Field label={`Phê duyệt ${i + 1}`} className="flex-1" error="Không được để trống." showError={submitted && !a.label.trim()}>
                <Input value={a.label} maxLength={200} onChange={(e) => setApproval(i, e.target.value)} />
              </Field>
              <Button variant="ghost" size="icon" className="mt-6" aria-label={`Xoá phê duyệt ${i + 1}`} onClick={() => patch({ approvals: t.approvals.filter((_, j) => j !== i) })}>
                <Trash2 className="size-4" aria-hidden="true" />
              </Button>
            </div>
          ))}
          {t.approvals.length < 6 && (
            <Button size="sm" onClick={() => patch({ approvals: [...t.approvals, { key: "", label: "" }] })}>
              <Plus className="size-4" aria-hidden="true" />
              Thêm phê duyệt
            </Button>
          )}
        </fieldset>

        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">Bằng chứng bắt buộc</legend>
          {t.evidence.map((e, i) => (
            <div key={e.key || `n${i}`} className="flex flex-wrap items-start gap-2">
              <Field label={`Bằng chứng ${i + 1}`} className="min-w-48 flex-1" error="Không được để trống." showError={submitted && !e.label.trim()}>
                <Input value={e.label} maxLength={200} onChange={(ev) => setEvidence(i, { label: ev.target.value })} />
              </Field>
              <Field label={`Tự động ${i + 1}`} className="w-52">
                <Select value={e.auto} onChange={(ev) => setEvidence(i, { auto: ev.target.value as EvidenceAuto })}>
                  {(Object.keys(AUTO_LABEL) as EvidenceAuto[]).map((k) => (
                    <option key={k} value={k}>{AUTO_LABEL[k]}</option>
                  ))}
                </Select>
              </Field>
              <Button variant="ghost" size="icon" className="mt-6" aria-label={`Xoá bằng chứng ${i + 1}`} onClick={() => patch({ evidence: t.evidence.filter((_, j) => j !== i) })}>
                <Trash2 className="size-4" aria-hidden="true" />
              </Button>
            </div>
          ))}
          {t.evidence.length < 8 && (
            <Button size="sm" onClick={() => patch({ evidence: [...t.evidence, { key: "", label: "", auto: "none" }] })}>
              <Plus className="size-4" aria-hidden="true" />
              Thêm bằng chứng
            </Button>
          )}
        </fieldset>
      </div>
    </Dialog>
  );
}
