import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Pencil, RotateCcw, TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { Button } from "@/core/ui/button";
import { ConfirmDialog } from "@/core/ui/confirm-dialog";
import { Select } from "@/core/ui/field";
import { Panel } from "@/core/ui/feedback";
import { cn } from "@/core/lib/cn";
import { API, isValuable, nextStep, type PolicyOut } from "./grantsShared";
import type { Ledger, Movement } from "./GrantsReconcile";

export function GrantsClassify({ data }: { data: PolicyOut }) {
  const { policy, devices } = data;
  const { can } = useAuth();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const movementId = /^\d+$/.test(params.get("movement") ?? "") ? Number(params.get("movement")) : null;
  const MOVEMENTS = ["lifecycle", "grants", "movements"];
  // The row is read from the ledger list the Đối soát tab already loaded; unknown when the list was never opened.
  const rowOf = (): Movement | undefined => qc.getQueriesData<Ledger>({ queryKey: MOVEMENTS }).flatMap(([, d]) => d?.items ?? []).find((r) => r.id === movementId);
  const [confirm, setConfirm] = useState<{ row: Movement; key: string } | null>(null);
  const assign = useMutation({
    mutationFn: (type_key: string) => api(`${API}/movements/${movementId}/type`, { method: "PUT", json: { type_key } }),
    onSuccess: (_out, type_key) => {
      const row = rowOf();
      const code = policy.types.find((t) => t.key === type_key)?.code ?? type_key;
      toast.success(`Đã gán ${code} cho ${row ? `${row.asset.name ?? row.asset.tag ?? row.asset.id}${row.person_name ? ` – ${row.person_name}` : ""}` : `dòng #${movementId}`}`);
      void qc.invalidateQueries({ queryKey: MOVEMENTS });
      // Show the result where the row is, and drop ?movement so the button cannot be pressed twice.
      setParams({ tab: "reconcile" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const [answers, setAnswers] = useState<Record<string, boolean>>({});
  const [order, setOrder] = useState<string[]>([]);
  const step = nextStep(policy.types, answers);
  const result = step.type;
  const text = new Map(policy.questions.map((q) => [q.key, q]));
  const list = useRef<HTMLOListElement>(null);
  const [refocus, setRefocus] = useState(0);
  useEffect(() => {
    if (refocus > 0) list.current?.querySelector<HTMLElement>("li[aria-current] button")?.focus();
  }, [refocus]);
  // Retyping drops manual ticks, and a different type is a decision: ask like the Đối soát retype dialog does.
  const tryAssign = (key: string) => {
    const row = rowOf();
    if (row && (row.status.items.some((i) => i.via === "manual") || (row.type_key && row.type_key !== key))) setConfirm({ row, key });
    else assign.mutate(key);
  };
  const answer = (key: string, v: boolean) => {
    setAnswers((a) => ({ ...a, [key]: v }));
    setOrder((o) => [...o, key]);
  };

  // Re-answer: drop this answer and every later one, since later questions depend on it.
  const reopen = (i: number) => {
    const drop = new Set(order.slice(i));
    setAnswers((a) => Object.fromEntries(Object.entries(a).filter(([k]) => !drop.has(k))));
    setOrder((o) => o.slice(0, i));
    setRefocus((n) => n + 1);
  };

  const copy = async () => {
    if (!result) return;
    const out = [
      `Tình huống: ${result.code} · ${result.name}`,
      "Phê duyệt:",
      ...(result.approvals.length ? result.approvals.map((a, i) => `${i + 1}. ${a.label}`) : ["Không cần phê duyệt mua sắm"]),
      ...(result.self_approval ? [result.self_approval] : []),
      "Quy trình:",
      ...result.steps.map((s, i) => `${i + 1}. ${s}`),
      "Thu trước khi bàn giao:",
      ...result.evidence.map((e) => `- ${e.label}`),
    ].join("\n");
    try {
      await navigator.clipboard.writeText(out);
      toast.success("Đã sao chép checklist");
    } catch {
      toast.error("Không sao chép được. Hãy chọn và sao chép thủ công.");
    }
  };

  const rows = [...order, ...(step.question ? [step.question] : [])];
  return (
    <div className="space-y-4">
      <Panel
        title="Câu hỏi"
        description="Chỉ hỏi những câu còn ảnh hưởng đến kết quả; tình huống đầu tiên khớp mọi điều kiện là kết quả."
        actions={
          <Button size="sm" onClick={() => { setAnswers({}); setOrder([]); }}>
            <RotateCcw className="size-4" aria-hidden="true" />
            Làm lại
          </Button>
        }
      >
        <ol ref={list} className="space-y-2">
          {rows.map((k, i) => {
            const q = text.get(k);
            const active = k === step.question;
            const label = q?.text ?? k;
            return (
              <li key={k} aria-current={active ? "step" : undefined} className={cn("flex flex-wrap items-center gap-3 rounded-md border px-3 py-2", active ? "border-primary" : "border-line")}>
                <span className={cn("flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold", active ? "bg-primary text-on-primary" : "bg-surface-2")}>{i + 1}</span>
                <span className="min-w-0 flex-1">{label}</span>
                {active ? (
                  <span className="flex flex-wrap items-center gap-2">
                    {q?.auto === "valuable_device" && (
                      <Select
                        aria-label={`Thiết bị: ${label}`}
                        className="w-44"
                        value=""
                        onChange={(e) => e.target.value && answer(k, isValuable(policy, e.target.value))}
                      >
                        <option value="">Chọn thiết bị…</option>
                        {devices.map((d) => <option key={d.label} value={d.label}>{d.label}</option>)}
                      </Select>
                    )}
                    <Button size="sm" variant="primary" aria-label={`Có: ${label}`} onClick={() => answer(k, true)}>Có</Button>
                    <Button size="sm" aria-label={`Không: ${label}`} onClick={() => answer(k, false)}>Không</Button>
                  </span>
                ) : (
                  <span className="flex items-center gap-2">
                    <span className="font-medium">{answers[k] ? "Có" : "Không"}</span>
                    <Button size="sm" variant="ghost" onClick={() => reopen(i)}>
                      <Pencil className="size-4" aria-hidden="true" />
                      Sửa <span className="sr-only">{`câu trả lời: ${label}`}</span>
                    </Button>
                  </span>
                )}
              </li>
            );
          })}
        </ol>
      </Panel>

      {step.type === null && step.question === null && (
        <p role="status" className="flex items-start gap-2 rounded-md border border-waiting bg-waiting-soft p-3 text-sm text-waiting">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          Không có tình huống nào khớp các câu trả lời. Bấm Làm lại, hoặc nhờ Manager thêm tình huống trong Sửa ma trận.
        </p>
      )}

      {result && (
        <div role="status">
          <Panel
            title={`Kết quả: ${result.code} · ${result.name}`}
            bodyClassName="space-y-4"
          >
            <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,15rem),1fr))] gap-4">
              <div className="space-y-1.5">
                <h3 className="text-sm font-semibold text-muted">Phê duyệt</h3>
                {result.approvals.length === 0 ? (
                  <p>Không cần phê duyệt mua sắm</p>
                ) : (
                  <ol className="list-decimal pl-5">{result.approvals.map((a) => <li key={a.key}>{a.label}</li>)}</ol>
                )}
                {result.self_approval && <p className="rounded-sm bg-waiting-soft px-2.5 py-2 text-sm text-waiting">{result.self_approval}</p>}
              </div>
              <div>
                <h3 className="mb-1.5 text-sm font-semibold text-muted">Quy trình</h3>
                <ol className="list-decimal pl-5">{result.steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
              </div>
              <div>
                <h3 className="mb-1.5 text-sm font-semibold text-muted">Thu trước khi bàn giao</h3>
                <ul className="list-disc pl-5">
                  {result.evidence.map((e) => (
                    <li key={e.key}>
                      {e.label}
                      {e.auto !== "none" && <span className="ml-1.5 rounded-full bg-done-soft px-1.5 text-xs text-done">Tự động</span>}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {movementId !== null && can("lifecycle.grant.classify") && (
                <Button variant="primary" disabled={assign.isPending} onClick={() => tryAssign(result.key)}>
                  <Check className="size-4" aria-hidden="true" />
                  Gán {result.code} cho dòng này
                </Button>
              )}
              <Button onClick={copy}>
                <Copy className="size-4" aria-hidden="true" />
                Sao chép checklist
              </Button>
            </div>
          </Panel>
        </div>
      )}
      {confirm && (
        <ConfirmDialog
          open
          onClose={() => setConfirm(null)}
          onConfirm={() => {
            assign.mutate(confirm.key);
            setConfirm(null);
          }}
          title="Đổi loại cấp phát"
          confirmLabel="Đổi loại"
        >
          {confirm.row.type_name && confirm.row.type_key !== confirm.key && <span className="block">Dòng này đang thuộc loại {confirm.row.type_code} · {confirm.row.type_name}.</span>}
          {confirm.row.status.items.some((i) => i.via === "manual") && `Đổi loại sẽ xoá ${confirm.row.status.items.filter((i) => i.via === "manual").length} mục đã xác nhận.`}
        </ConfirmDialog>
      )}
    </div>
  );
}
