import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, CircleAlert, Plus, Trash2, TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { api, errorDetails } from "@/core/api/client";
import { cn } from "@/core/lib/cn";
import { Button } from "@/core/ui/button";
import { ConfirmDialog } from "@/core/ui/confirm-dialog";
import { Dialog } from "@/core/ui/dialog";
import { Field, Input, Select, Textarea } from "@/core/ui/field";
import { Tabs } from "@/core/ui/tabs";
import {
  API,
  KEY_MAX,
  ONBOARD_STOCK_KEY,
  POLICY_KEY,
  isValuable,
  shadowedBy,
  slugKey,
  type EvidenceAuto,
  type GrantItem,
  type GrantPolicy,
  type GrantType,
  type PolicyOut,
} from "./grantsShared";

const AUTO_LABEL: Record<EvidenceAuto, string> = { none: "Không (IT tick)", request: "Job từ request", handover_signed: "Biên bản bàn giao đã ký" };
const SECTIONS = [
  { key: "types", label: "Tình huống" },
  { key: "base", label: "Câu hỏi, ngữ cảnh & nhóm thiết bị" },
] as const;

function move<T>(arr: T[], i: number, j: number): T[] {
  if (j < 0 || j >= arr.length) return arr;
  const n = [...arr];
  [n[i], n[j]] = [n[j]!, n[i]!];
  return n;
}
function Order({ what, i, n, onMove }: { what: string; i: number; n: number; onMove: (j: number) => void }) {
  return (
    <>
      <Button variant="ghost" size="icon" aria-label={`Lên: ${what}`} disabled={i === 0} onClick={() => onMove(i - 1)}>
        <ArrowUp className="size-4" aria-hidden="true" />
      </Button>
      <Button variant="ghost" size="icon" aria-label={`Xuống: ${what}`} disabled={i === n - 1} onClick={() => onMove(i + 1)}>
        <ArrowDown className="size-4" aria-hidden="true" />
      </Button>
    </>
  );
}
const Remove = ({ what, onClick, disabled, title }: { what: string; onClick: () => void; disabled?: boolean; title?: string }) => (
  <Button variant="ghost" size="icon" aria-label={`Xoá ${what}`} title={title} disabled={disabled} onClick={onClick}>
    <Trash2 className="size-4" aria-hidden="true" />
  </Button>
);

export function UnknownValueWarning({ labels }: { labels: string[] }) {
  return (
    <p role="status" className="mt-3 flex items-start gap-2 rounded-sm bg-waiting-soft px-2.5 py-2 text-sm text-waiting">
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      Nhãn giá trị lớn không còn khớp cột nào của Ma trận cấp phát thiết bị: {labels.join(", ")}. Mở Sửa ma trận để bỏ chọn hoặc sửa lại.
    </p>
  );
}

const blankType = (context: string): GrantType => ({
  key: "", code: "", context, name: "", summary: "", when: [], approvals: [], self_approval: "", steps: [], evidence: [],
  requester: "", basis: "", source: "", fa_impact: "", note: "",
});

export function GrantsEditor({ data, onClose }: { data: PolicyOut; onClose: () => void }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<GrantPolicy>(() => structuredClone(data.policy));
  const [section, setSection] = useState<string>("types");
  const [sel, setSel] = useState(0);
  const [del, setDel] = useState(false);
  const [confirmSave, setConfirmSave] = useState<GrantPolicy | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const [err, setErr] = useState("");
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);
  const t = draft.types[sel];
  const patch = (p: Partial<GrantPolicy>) => setDraft((d) => ({ ...d, ...p }));
  const patchType = (p: Partial<GrantType>) => patch({ types: draft.types.map((x, i) => (i === sel ? { ...x, ...p } : x)) });
  const usedQuestions = new Set(draft.types.flatMap((x) => x.when.map((w) => w.question)));
  const shadow = shadowedBy(draft.types);
  const codeTaken = (i: number) => {
    const c = draft.types[i]!.code.trim().toLowerCase();
    return c !== "" && draft.types.some((x, j) => j !== i && x.code.trim().toLowerCase() === c);
  };
  const usedContexts = new Set(draft.types.map((x) => x.context));

  // Unsaved changes = contexts / questions / situations that differ from the saved policy (new rows have no key yet), plus the value-device list.
  const diff = <T extends { key: string }>(a: T[], b: T[]) => {
    const id = (x: T, i: number) => x.key || `new${i}`;
    const old = new Map(a.map((x, i) => [id(x, i), JSON.stringify(x)]));
    const cur = new Map(b.map((x, i) => [id(x, i), JSON.stringify(x)]));
    return [...cur].filter(([k, v]) => old.get(k) !== v).length + [...old.keys()].filter((k) => !cur.has(k)).length;
  };
  const sameDevices = JSON.stringify(draft.value_devices) === JSON.stringify(data.policy.value_devices);
  // Order matters (first match wins) and is invisible to the per-key diff, so any difference counts as at least one change.
  const dirty = JSON.stringify(draft) !== JSON.stringify(data.policy);
  const changes = Math.max(diff(data.policy.contexts, draft.contexts) + diff(data.policy.questions, draft.questions) + diff(data.policy.types, draft.types) + (sameDevices ? 0 : 1), dirty ? 1 : 0);
  const requestClose = () => {
    if (changes === 0) return onClose();
    // A native close (3rd Esc in Chrome's close watcher, ...) has already shut the <dialog>: reopen it so we never end closed-but-editing.
    const dlg = bodyRef.current?.closest("dialog");
    if (dlg && !dlg.open) dlg.showModal();
    setConfirmDiscard(true);
  };
  const guard = useRef(requestClose);
  guard.current = requestClose;
  // Esc fires a native "cancel" on the <dialog>: stop it and ask first when there is something to lose.
  useEffect(() => {
    const dlg = bodyRef.current?.closest("dialog");
    if (!dlg) return;
    const onCancel = (e: Event) => {
      if (changes > 0) { e.preventDefault(); guard.current(); }
    };
    dlg.addEventListener("cancel", onCancel);
    return () => dlg.removeEventListener("cancel", onCancel);
  }, [changes]);

  const save = useMutation({
    mutationFn: (body: GrantPolicy) => api<PolicyOut>(`${API}/policy`, { method: "PUT", json: body }),
    onSuccess: (out) => {
      qc.setQueryData(POLICY_KEY, out);
      toast.success("Đã lưu ma trận cấp phát");
      const orphaned = Object.values(out.orphaned ?? {}).reduce((a, b) => a + b, 0);
      if (orphaned > 0) toast.warning(`${orphaned} dòng chưa đối soát đang dùng tình huống vừa xoá – các dòng này chuyển về chưa phân loại.`);
      onClose();
    },
    onError: (e) => setErr(errorDetails(e)),
  });

  const submit = () => {
    setSubmitted(true);
    setErr("");
    const blank = (s: string) => !s.trim();
    const bad =
      draft.contexts.some((c) => blank(c.name)) ||
      draft.questions.some((q) => blank(q.text)) ||
      draft.types.some(
        (x) =>
          blank(x.code) || blank(x.name) || codeTaken(draft.types.indexOf(x)) || x.steps.some(blank) || x.approvals.some((a) => blank(a.label)) || x.evidence.some((a) => blank(a.label)) ||
          new Set(x.when.map((w) => w.question)).size !== x.when.length,
      );
    if (bad) {
      setErr("Còn mục chưa hợp lệ: kiểm tra các ô báo lỗi ở cả hai tab.");
      return;
    }
    // New rows (empty key) get a stable key from their label; existing keys never change.
    const withKeys = <T extends { key: string }>(items: T[], label: (i: T) => string, max?: number): T[] => {
      const taken = new Set(items.map((i) => i.key).filter(Boolean));
      return items.map((i) => {
        if (i.key) return i;
        const key = slugKey(label(i), taken, max);
        taken.add(key);
        return { ...i, key };
      });
    };
    const clean = (a: GrantItem) => ({ ...a, label: a.label.trim() });
    const body: GrantPolicy = {
      value_devices: draft.value_devices,
      contexts: draft.contexts.map((c) => ({ ...c, name: c.name.trim(), summary: c.summary.trim() })),
      questions: draft.questions.map((q) => ({ ...q, text: q.text.trim() })),
      types: withKeys(draft.types, (x) => x.name, KEY_MAX).map((x) => ({
        ...x,
        code: x.code.trim(),
        name: x.name.trim(),
        summary: x.summary.trim(),
        steps: x.steps.map((s) => s.trim()),
        approvals: withKeys(x.approvals, (a) => a.label).map(clean),
        evidence: withKeys(x.evidence, (a) => a.label).map((e) => ({ ...clean(e), auto: e.auto })),
      })),
    };
    // Removing a saved situation turns the unreconciled rows that use it into "unclassified": ask first.
    if (removedTypes(body).length > 0) setConfirmSave(body);
    else save.mutate(body);
  };
  const removedTypes = (p: GrantPolicy) => data.policy.types.filter((o) => !p.types.some((x) => x.key === o.key));

  // Reordering is within a context: swap with the neighbouring situation of the same context.
  const moveType = (i: number, dir: -1 | 1) => {
    let j = i + dir;
    while (j >= 0 && j < draft.types.length && draft.types[j]!.context !== draft.types[i]!.context) j += dir;
    if (j < 0 || j >= draft.types.length) return;
    patch({ types: move(draft.types, i, j) });
    if (sel === i) setSel(j);
    else if (sel === j) setSel(i);
  };
  const canMove = (i: number, dir: -1 | 1) => draft.types.some((x, j) => (dir < 0 ? j < i : j > i) && x.context === draft.types[i]!.context);

  const addType = () => {
    patch({ types: [...draft.types, blankType(draft.contexts[0]!.key)] });
    setSel(draft.types.length);
  };
  const removeType = () => {
    patch({ types: draft.types.filter((_, i) => i !== sel) });
    setSel(Math.max(0, sel - 1));
    setDel(false);
  };

  const nameErr = (v: string) => submitted && !v.trim();
  const REQ = "Không được để trống.";

  const typesSection = (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-[17rem_minmax(0,1fr)]">
      <div className="space-y-3">
        {draft.contexts.map((c) => (
          <div key={c.key}>
            <h3 className="mb-1 text-sm font-semibold text-muted">{c.name || c.key}</h3>
            <ul className="space-y-1">
              {draft.types.map((x, i) =>
                x.context !== c.key ? null : (
                  <li key={x.key || `n${i}`} className="flex items-center gap-0.5">
                    <button
                      type="button"
                      aria-pressed={sel === i}
                      onClick={() => setSel(i)}
                      className={cn("flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 rounded-sm border px-2 py-1.5 text-left", sel === i ? "border-2 border-primary" : "border-line hover:border-line-strong")}
                    >
                      <strong className="font-semibold">{x.code || "?"}</strong>
                      <span className="truncate">{x.name || "Tình huống mới"}</span>
                      {shadow.has(x.key || `#${i}`) && <TriangleAlert className="size-4 shrink-0 text-waiting" aria-label={`Bị ${shadow.get(x.key || `#${i}`)} che`} role="img" />}
                    </button>
                    <Button variant="ghost" size="icon" aria-label={`Lên: ${x.code || x.name || "tình huống"}`} disabled={!canMove(i, -1)} onClick={() => moveType(i, -1)}>
                      <ArrowUp className="size-4" aria-hidden="true" />
                    </Button>
                    <Button variant="ghost" size="icon" aria-label={`Xuống: ${x.code || x.name || "tình huống"}`} disabled={!canMove(i, 1)} onClick={() => moveType(i, 1)}>
                      <ArrowDown className="size-4" aria-hidden="true" />
                    </Button>
                  </li>
                ),
              )}
            </ul>
          </div>
        ))}
        <Button size="sm" onClick={addType}>
          <Plus className="size-4" aria-hidden="true" />
          Thêm tình huống
        </Button>
      </div>

      {t ? (
        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-start gap-3">
            <Field label="Mã hiển thị" required className="w-28" error={t.code.trim() ? "Mã đã dùng ở tình huống khác" : REQ} showError={nameErr(t.code) || (submitted && codeTaken(sel))}>
              <Input value={t.code} maxLength={8} onChange={(e) => patchType({ code: e.target.value })} />
            </Field>
            <Field label="Tên tình huống" required className="min-w-48 flex-1" error={REQ} showError={nameErr(t.name)}>
              <Input value={t.name} maxLength={80} onChange={(e) => patchType({ name: e.target.value })} />
            </Field>
            <Field label="Ngữ cảnh" className="w-48">
              <Select value={t.context} onChange={(e) => patchType({ context: e.target.value })}>
                {draft.contexts.map((c) => <option key={c.key} value={c.key}>{c.name || c.key}</option>)}
              </Select>
            </Field>
          </div>
          <Field label="Áp dụng khi (mô tả ngắn)">
            <Input value={t.summary} maxLength={200} onChange={(e) => patchType({ summary: e.target.value })} />
          </Field>

          {t.key === ONBOARD_STOCK_KEY && (
            <p className="flex items-start gap-2 rounded-sm bg-surface-2 p-2 text-sm">
              <CircleAlert className="mt-0.5 size-4 shrink-0 text-progress" aria-hidden="true" />
              Job onboard tự gán tình huống này.
            </p>
          )}
          {shadow.has(t.key || `#${sel}`) && (
            <p role="status" className="flex items-start gap-2 rounded-sm bg-waiting-soft p-2 text-sm text-waiting">
              <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              Bị {shadow.get(t.key || `#${sel}`)} che: tình huống đứng trước có điều kiện nằm trọn trong điều kiện này nên phân loại tự động không bao giờ chọn nó. Đổi thứ tự hoặc thêm điều kiện cho tình huống kia.
            </p>
          )}
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">Điều kiện (khớp tất cả thì chọn tình huống này)</legend>
            {t.when.length === 0 && <p className="text-sm text-muted">Không có điều kiện: chỉ gán tay, phân loại nhanh không bao giờ chọn.</p>}
            {t.when.map((w, i) => (
              <div key={i} className="flex flex-wrap items-start gap-2">
                <Field label={`Câu hỏi điều kiện ${i + 1}`} className="min-w-48 flex-1" error="Mỗi câu hỏi chỉ một điều kiện." showError={t.when.filter((x) => x.question === w.question).length > 1}>
                  <Select value={w.question} onChange={(e) => patchType({ when: t.when.map((x, j) => (j === i ? { ...x, question: e.target.value } : x)) })}>
                    {draft.questions.map((q) => <option key={q.key} value={q.key}>{q.text || q.key}</option>)}
                  </Select>
                </Field>
                <div role="group" aria-label={`Đáp án điều kiện ${i + 1}`} className="mt-6 inline-flex gap-1 rounded-md bg-surface-2 p-1">
                  {([true, false] as const).map((a) => (
                    <button
                      key={String(a)}
                      type="button"
                      aria-pressed={w.answer === a}
                      onClick={() => patchType({ when: t.when.map((x, j) => (j === i ? { ...x, answer: a } : x)) })}
                      className={cn("h-6 cursor-pointer rounded-sm px-3 text-sm", w.answer === a ? "bg-surface font-semibold text-primary shadow-card" : "text-muted hover:text-ink")}
                    >
                      {a ? "Có" : "Không"}
                    </button>
                  ))}
                </div>
                <span className="mt-0.5"><Remove what={`điều kiện ${i + 1}`} onClick={() => patchType({ when: t.when.filter((_, j) => j !== i) })} /></span>
              </div>
            ))}
            {t.when.length < 6 && (
              <Button
                size="sm"
                disabled={draft.questions.every((q) => t.when.some((w) => w.question === q.key))}
                onClick={() => patchType({ when: [...t.when, { question: draft.questions.find((q) => !t.when.some((w) => w.question === q.key))!.key, answer: true }] })}
              >
                <Plus className="size-4" aria-hidden="true" />
                Thêm điều kiện
              </Button>
            )}
          </fieldset>

          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">Phê duyệt (tối đa 2 cấp, theo thứ tự; để trống = không cần phê duyệt mua sắm). FAD rà soát ngân sách / xác nhận thanh toán là một bước quy trình, không phải cấp duyệt.</legend>
            {t.approvals.map((a, i) => (
              <div key={a.key || `n${i}`} className="flex items-start gap-1">
                <Field label={`Phê duyệt ${i + 1}`} className="flex-1" error={REQ} showError={nameErr(a.label)}>
                  <Input value={a.label} maxLength={200} onChange={(e) => patchType({ approvals: t.approvals.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} />
                </Field>
                <span className="mt-6 flex">
                  <Order what={`phê duyệt ${i + 1}`} i={i} n={t.approvals.length} onMove={(j) => patchType({ approvals: move(t.approvals, i, j) })} />
                  <Remove what={`phê duyệt ${i + 1}`} onClick={() => patchType({ approvals: t.approvals.filter((_, j) => j !== i) })} />
                </span>
              </div>
            ))}
            {t.approvals.length < 2 && (
              <Button size="sm" onClick={() => patchType({ approvals: [...t.approvals, { key: "", label: "" }] })}>
                <Plus className="size-4" aria-hidden="true" />
                Thêm phê duyệt
              </Button>
            )}
          </fieldset>
          <Field label="Ghi chú tự phê duyệt" hint="Hiện thành khung nhắc khi người yêu cầu cũng là người duyệt.">
            <Textarea value={t.self_approval} maxLength={300} onChange={(e) => patchType({ self_approval: e.target.value })} />
          </Field>

          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">Quy trình</legend>
            {t.steps.map((s, i) => (
              <div key={i} className="flex items-start gap-1">
                <Field label={`Bước ${i + 1}`} className="flex-1" error={REQ} showError={nameErr(s)}>
                  <Input value={s} maxLength={120} onChange={(e) => patchType({ steps: t.steps.map((x, j) => (j === i ? e.target.value : x)) })} />
                </Field>
                <span className="mt-6 flex">
                  <Order what={`bước ${i + 1}`} i={i} n={t.steps.length} onMove={(j) => patchType({ steps: move(t.steps, i, j) })} />
                  <Remove what={`bước ${i + 1}`} onClick={() => patchType({ steps: t.steps.filter((_, j) => j !== i) })} />
                </span>
              </div>
            ))}
            {t.steps.length < 15 && (
              <Button size="sm" onClick={() => patchType({ steps: [...t.steps, ""] })}>
                <Plus className="size-4" aria-hidden="true" />
                Thêm bước
              </Button>
            )}
          </fieldset>

          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">Bằng chứng bắt buộc</legend>
            {t.evidence.map((e, i) => (
              <div key={e.key || `n${i}`} className="flex flex-wrap items-start gap-2">
                <Field label={`Bằng chứng ${i + 1}`} className="min-w-48 flex-1" error={REQ} showError={nameErr(e.label)}>
                  <Input value={e.label} maxLength={200} onChange={(ev) => patchType({ evidence: t.evidence.map((x, j) => (j === i ? { ...x, label: ev.target.value } : x)) })} />
                </Field>
                <Field label={`Tự động ${i + 1}`} className="w-52">
                  <Select value={e.auto} onChange={(ev) => patchType({ evidence: t.evidence.map((x, j) => (j === i ? { ...x, auto: ev.target.value as EvidenceAuto } : x)) })}>
                    {(Object.keys(AUTO_LABEL) as EvidenceAuto[]).map((k) => <option key={k} value={k}>{AUTO_LABEL[k]}</option>)}
                  </Select>
                </Field>
                <span className="mt-6"><Remove what={`bằng chứng ${i + 1}`} onClick={() => patchType({ evidence: t.evidence.filter((_, j) => j !== i) })} /></span>
              </div>
            ))}
            {t.evidence.length < 8 && (
              <Button size="sm" onClick={() => patchType({ evidence: [...t.evidence, { key: "", label: "", auto: "none" }] })}>
                <Plus className="size-4" aria-hidden="true" />
                Thêm bằng chứng
              </Button>
            )}
          </fieldset>

          {(
            [
              ["requester", "Người yêu cầu", 300],
              ["basis", "Căn cứ cấp", 500],
              ["source", "Nguồn thiết bị", 300],
              ["fa_impact", "Sổ TSCĐ", 300],
              ["note", "Ghi chú vận hành", 500],
            ] as const
          ).map(([k, label, max]) => (
            <Field key={k} label={label}>
              <Input value={t[k]} maxLength={max} onChange={(e) => patchType({ [k]: e.target.value })} />
            </Field>
          ))}
          <Button variant="danger" size="sm" onClick={() => setDel(true)}>
            <Trash2 className="size-4" aria-hidden="true" />
            Xoá tình huống
          </Button>
        </div>
      ) : (
        <p className="text-muted">Chưa có tình huống nào. Bấm Thêm tình huống.</p>
      )}
    </div>
  );

  const baseSection = (
    <div className="space-y-6">
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">Ngữ cảnh (làn của sơ đồ)</legend>
        {draft.contexts.map((c, i) => (
          <div key={c.key} className="flex flex-wrap items-start gap-2">
            <Field label={`Tên ngữ cảnh ${i + 1}`} className="w-48" error={REQ} showError={nameErr(c.name)}>
              <Input value={c.name} maxLength={60} onChange={(e) => patch({ contexts: draft.contexts.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)) })} />
            </Field>
            <Field label={`Tóm tắt ngữ cảnh ${i + 1}`} className="min-w-48 flex-1">
              <Input value={c.summary} maxLength={200} onChange={(e) => patch({ contexts: draft.contexts.map((x, j) => (j === i ? { ...x, summary: e.target.value } : x)) })} />
            </Field>
            <span className="mt-6 flex">
              <Order what={`ngữ cảnh ${i + 1}`} i={i} n={draft.contexts.length} onMove={(j) => patch({ contexts: move(draft.contexts, i, j) })} />
              <Remove
                what={`ngữ cảnh ${i + 1}`}
                disabled={usedContexts.has(c.key) || draft.contexts.length === 1}
                title={usedContexts.has(c.key) ? "Còn tình huống thuộc ngữ cảnh này" : undefined}
                onClick={() => patch({ contexts: draft.contexts.filter((_, j) => j !== i) })}
              />
            </span>
          </div>
        ))}
        {draft.contexts.length < 6 && (
          <Button size="sm" onClick={() => patch({ contexts: [...draft.contexts, { key: slugKey("Ngữ cảnh mới", new Set(draft.contexts.map((c) => c.key))), name: "", summary: "" }] })}>
            <Plus className="size-4" aria-hidden="true" />
            Thêm ngữ cảnh
          </Button>
        )}
      </fieldset>

      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">Câu hỏi phân loại</legend>
        {draft.questions.map((q, i) => {
          const used = usedQuestions.has(q.key);
          return (
            <div key={q.key} className="flex flex-wrap items-start gap-2">
              <Field label={`Câu hỏi ${i + 1}`} className="min-w-56 flex-1" error={REQ} showError={nameErr(q.text)}>
                <Input value={q.text} maxLength={200} onChange={(e) => patch({ questions: draft.questions.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)) })} />
              </Field>
              <Field label={`Cách trả lời ${i + 1}`} className="w-56">
                <Select value={q.auto} onChange={(e) => patch({ questions: draft.questions.map((x, j) => (j === i ? { ...x, auto: e.target.value as typeof q.auto } : x)) })}>
                  <option value="none">Trả lời tay</option>
                  <option value="valuable_device">Phân loại thiết bị</option>
                </Select>
              </Field>
              <span className="mt-6">
                <Remove what={`câu hỏi ${i + 1}`} disabled={used} title={used ? "Câu hỏi đang được tình huống dùng làm điều kiện" : undefined} onClick={() => patch({ questions: draft.questions.filter((_, j) => j !== i) })} />
              </span>
            </div>
          );
        })}
        {draft.questions.length < 20 && (
          <Button size="sm" onClick={() => patch({ questions: [...draft.questions, { key: slugKey("Câu hỏi mới", new Set(draft.questions.map((q) => q.key))), text: "", auto: "none" }] })}>
            <Plus className="size-4" aria-hidden="true" />
            Thêm câu hỏi
          </Button>
        )}
      </fieldset>

      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">Nhóm thiết bị giá trị lớn</legend>
        {data.devices.length === 0 && <p className="text-sm text-muted">Chưa có cột thiết bị trong Ma trận cấp phát thiết bị.</p>}
        {(data.unknown_value_devices?.length ?? 0) > 0 && <UnknownValueWarning labels={data.unknown_value_devices!} />}
        <div className="flex flex-wrap gap-3">
          {data.devices.map((d) => (
            <label key={d.label} className="inline-flex cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                aria-label={`Giá trị lớn: ${d.label}`}
                checked={isValuable(draft, d.label)}
                onChange={(e) =>
                  patch({
                    value_devices: e.target.checked
                      ? [...draft.value_devices, d.label]
                      : draft.value_devices.filter((v) => !isValuable({ ...draft, value_devices: [v] }, d.label)),
                  })
                }
              />
              {d.label}
            </label>
          ))}
        </div>
      </fieldset>
    </div>
  );

  return (
    <>
      <Dialog
        open
        onClose={requestClose}
        size="xl"
        title="Sửa ma trận cấp phát tài sản"
        footer={
          <>
            {changes > 0 && <span className="mr-auto self-center text-sm text-muted">{changes} thay đổi chưa lưu</span>}
            <Button onClick={requestClose}>Huỷ</Button>
            <Button variant="primary" loading={save.isPending} onClick={submit}>
              Lưu ma trận
            </Button>
          </>
        }
      >
        <div ref={bodyRef} className="space-y-4">
          {err && (
            <p role="alert" className="flex items-start gap-2 rounded-sm border border-failed/30 bg-failed-soft p-2 text-sm">
              <CircleAlert className="mt-0.5 size-4 shrink-0 text-failed" aria-hidden="true" />
              {err}
            </p>
          )}
          <Tabs label="Phần cần sửa" value={section} tabs={[...SECTIONS]} onChange={setSection}>
            <div className="pt-4">{section === "types" ? typesSection : baseSection}</div>
          </Tabs>
        </div>
      </Dialog>
      {del && t && (
        <ConfirmDialog open onClose={() => setDel(false)} onConfirm={removeType} title="Xoá tình huống" confirmLabel="Xoá tình huống">
          Xoá tình huống {t.code} {t.name}? Các dòng đối soát đang dùng tình huống này (chưa đối soát) sẽ thành chưa phân loại sau khi lưu.
          {t.key === ONBOARD_STOCK_KEY && " Đây là tình huống Job onboard tự gán: sau khi xoá, các dòng do Job ghi sẽ là chưa phân loại."}
        </ConfirmDialog>
      )}
      {confirmDiscard && (
        <ConfirmDialog open onClose={() => setConfirmDiscard(false)} onConfirm={onClose} title="Bỏ các thay đổi chưa lưu?" confirmLabel="Bỏ thay đổi">
          Có {changes} thay đổi chưa lưu trong ma trận. Nếu đóng bây giờ, các thay đổi này sẽ mất.
        </ConfirmDialog>
      )}
      {confirmSave && (
        <ConfirmDialog open onClose={() => setConfirmSave(null)} onConfirm={() => { save.mutate(confirmSave); setConfirmSave(null); }} title="Lưu và xoá tình huống" confirmLabel="Lưu ma trận">
          Các tình huống sẽ bị xoá: {removedTypes(confirmSave).map((x) => x.code || x.name).join(", ")}. Các dòng chưa đối soát đang dùng chúng sẽ chuyển về chưa phân loại.
        </ConfirmDialog>
      )}
    </>
  );
}
