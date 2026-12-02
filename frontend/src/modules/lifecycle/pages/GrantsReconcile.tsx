import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownToLine, ArrowUpFromLine, ClipboardList, Download, History, ListChecks, TriangleAlert } from "lucide-react";
import { formatInTimeZone } from "date-fns-tz";
import { toast } from "sonner";
import { api, errorMessage } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { cn } from "@/core/lib/cn";
import { formatDate, TIME_ZONE } from "@/core/lib/format";
import { Button } from "@/core/ui/button";
import { ConfirmDialog } from "@/core/ui/confirm-dialog";
import { Dialog } from "@/core/ui/dialog";
import { EmptyState, ErrorState, LoadingRows, Mono, Panel } from "@/core/ui/feedback";
import { Field, Input, Select, Textarea } from "@/core/ui/field";
import { StatusBadge } from "@/core/ui/status";
import { API, GONE_LABEL, NEUTRAL_TONE, toneOf, type GrantPolicy } from "./grantsShared";
import { DeviceTag, TypeBadge } from "./GrantsMatrix";

interface Item {
  key: string;
  label: string;
  auto: string | null;
  done: boolean;
  via: "auto" | "manual" | "none";
  by: string | null;
  note: string;
}
interface Movement {
  id: number;
  at: string;
  direction: "handover" | "return";
  asset: { id: string; name: string | null; tag: string | null; fa_code: string | null };
  employee_id: string | null;
  person_name: string | null;
  source: "job" | "sync";
  request_ref: string | null;
  type_key: string | null;
  type_name: string | null;
  type_code: string | null;
  device: { key: string; name: string; valuable: boolean } | null;
  type_auto: boolean;
  status: { items: Item[]; complete: boolean; missing: number; frozen: boolean; device_mismatch?: boolean };
  reconciled_by: string | null;
  reconciled_at: string | null;
  reconcile_note: string | null;
  job_id?: string | null;
}
interface Ledger {
  items: Movement[];
  summary: { total: number; complete: number; missing: number; unclassified: number; unreconciled: number; new_after_reconcile: number };
  truncated: boolean;
  ledger_warning: string | null;
}

const FILTERS = [
  { key: "all", label: "Tất cả" },
  { key: "unclassified", label: "Chưa phân loại" },
  { key: "missing", label: "Thiếu bằng chứng" },
  { key: "unreconciled", label: "Chưa đối soát" },
] as const;

function months(): string[] {
  const [y, m] = formatInTimeZone(new Date(), TIME_ZONE, "yyyy-MM").split("-").map(Number) as [number, number];
  return Array.from({ length: 12 }, (_, i) => {
    const d = new Date(Date.UTC(y, m - 1 - i, 1));
    return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
  });
}
const monthLabel = (m: string) => `${m.slice(5)}/${m.slice(0, 4)}`;

export function GrantsReconcile({ policy }: { policy: GrantPolicy }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const thisMonth = formatInTimeZone(new Date(), TIME_ZONE, "yyyy-MM");
  const month = params.get("month") ?? thisMonth;
  const status = FILTERS.find((f) => f.key === params.get("status"))?.key ?? "all";
  const direction = params.get("direction") === "handover" || params.get("direction") === "return" ? params.get("direction")! : "";
  const setParam = (k: string, v: string, def: string) =>
    setParams((p) => {
      const n = new URLSearchParams(p);
      if (v === def) n.delete(k);
      else n.set(k, v);
      return n;
    }, { replace: true });
  const canClassify = can("lifecycle.grant.classify");
  const canReconcile = can("lifecycle.grant.reconcile");
  const typeByKey = new Map(policy.types.map((t) => [t.key, t]));

  const qs = `month=${month}&status=${status}${direction ? `&direction=${direction}` : ""}`;
  const key = ["lifecycle", "grants", "movements", qs];
  const q = useQuery({ queryKey: key, queryFn: () => api<Ledger>(`${API}/movements?${qs}`) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["lifecycle", "grants", "movements"] });

  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [detailId, setDetailId] = useState<number | null>(null);
  const [reconcileOpen, setReconcileOpen] = useState(false);
  const [undo, setUndo] = useState<Movement | null>(null);
  const [busy, setBusy] = useState(false);
  const [retype, setRetype] = useState<{ row: Movement; type_key: string | null } | null>(null);

  const setType = useMutation({
    mutationFn: (v: { id: number; type_key: string | null }) =>
      api(`${API}/movements/${v.id}/type`, { method: "PUT", json: { type_key: v.type_key } }),
    onSuccess: () => {
      toast.success("Đã lưu loại cấp phát");
      void refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const download = async () => {
    setBusy(true);
    try {
      const res = await fetch(`${API}/movements/export?month=${month}`, { credentials: "same-origin" });
      if (!res.ok) {
        const err = ((await res.json().catch(() => undefined)) as { error?: { message?: string } } | undefined)?.error;
        throw new Error(err?.message ?? "Không xuất được file. Thử lại sau.");
      }
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await res.blob());
      a.download = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? `cap-phat-${month.replace("-", "")}.xlsx`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const d = q.data;
  const rows = d?.items ?? [];
  const detail = rows.find((r) => r.id === detailId) ?? null;
  const selectable = rows.filter((r) => !r.reconciled_at);
  const pickedRows = rows.filter((r) => picked.has(r.id) && !r.reconciled_at);
  const toggle = (id: number) =>
    setPicked((s) => {
      const n = new Set(s);
      if (!n.delete(id)) n.add(id);
      return n;
    });

  const changeType = (row: Movement, type_key: string | null) => {
    if (row.status.items.some((i) => i.via === "manual")) setRetype({ row, type_key });
    else setType.mutate({ id: row.id, type_key });
  };

  const cards = d
    ? [
        ["Lần cấp / thu hồi trong kỳ", d.summary.total],
        ["Đủ duyệt + bằng chứng", d.summary.complete],
        ["Thiếu bằng chứng", d.summary.missing],
        ["Chưa phân loại", d.summary.unclassified],
        ["Chưa đối soát", d.summary.unreconciled],
      ]
    : [];

  return (
    <div className="space-y-4">
      <div className="flex min-w-0 flex-wrap items-end justify-between gap-3">
        <Field label="Kỳ" className="w-40">
          <Select value={month} onChange={(e) => { setParam("month", e.target.value, thisMonth); setPicked(new Set()); }}>
            {(months().includes(month) ? months() : [month, ...months()]).map((m) => (
              <option key={m} value={m}>{monthLabel(m)}</option>
            ))}
          </Select>
        </Field>
        <Button onClick={download} loading={busy}>
          <Download className="size-4" aria-hidden="true" />
          Tải Excel
        </Button>
      </div>

      {q.isLoading && <LoadingRows />}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {d && (
        <>
          <dl className="grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-3">
            {cards.map(([label, n]) => (
              <div key={label} className="rounded-md border border-line bg-surface p-3">
                <dt className="text-sm text-muted">{label}</dt>
                <dd className="tabular text-2xl font-semibold">{n}</dd>
              </div>
            ))}
          </dl>
          {d.ledger_warning && (
            <p role="status" className="flex items-start gap-2 rounded-md border border-waiting bg-waiting-soft p-3 text-sm text-waiting">
              <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span className="min-w-0">Lần đồng bộ gần nhất chưa ghi được sổ bàn giao: {d.ledger_warning}</span>
            </p>
          )}
          {d.summary.new_after_reconcile > 0 && (
            <p role="status" className="flex items-start gap-2 rounded-md border border-waiting bg-waiting-soft p-3 text-sm text-waiting">
              <History className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span className="min-w-0">Có {d.summary.new_after_reconcile} dòng mới sau lần đối soát gần nhất của kỳ này.</span>
            </p>
          )}
          {d.truncated && <p className="text-sm text-waiting">Kỳ này có quá nhiều dòng, chỉ hiển thị 2000 dòng đầu. Dùng Tải Excel để lấy đủ.</p>}

          <Panel
            title="Danh sách đối soát"
            bodyClassName="space-y-3 p-0"
            actions={
              canReconcile && (
                <Button variant="primary" disabled={pickedRows.length === 0} onClick={() => setReconcileOpen(true)}>
                  <ListChecks className="size-4" aria-hidden="true" />
                  Đánh dấu đã đối soát{pickedRows.length > 0 && ` (${pickedRows.length})`}
                </Button>
              )
            }
          >
            <div className="flex flex-wrap items-center gap-3 px-4 pt-3">
              <div role="group" aria-label="Lọc" className="inline-flex flex-wrap gap-1 rounded-md bg-surface-2 p-1">
                {FILTERS.map((f) => (
                  <button
                    key={f.key}
                    type="button"
                    aria-pressed={status === f.key}
                    onClick={() => setParam("status", f.key, "all")}
                    className={cn("h-7 cursor-pointer rounded-sm px-3 text-sm", status === f.key ? "bg-surface font-semibold text-primary shadow-card" : "text-muted hover:text-ink")}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
              <Select aria-label="Hướng" className="w-36" value={direction} onChange={(e) => setParam("direction", e.target.value, "")}>
                <option value="">Mọi hướng</option>
                <option value="handover">Bàn giao</option>
                <option value="return">Thu hồi</option>
              </Select>
            </div>

            {rows.length === 0 ? (
              <EmptyState icon={ClipboardList} title="Chưa có lần bàn giao / thu hồi nào trong kỳ">
                Sổ chỉ ghi từ khi cập nhật Phase 85; các lần bàn giao / thu hồi trước đó không có trong sổ.
              </EmptyState>
            ) : (
              <div className="relative overflow-x-auto" tabIndex={0} role="region" aria-label="Danh sách đối soát">
                <table className="w-full min-w-[1100px] border-collapse text-sm">
                  <thead>
                    <tr className="bg-surface-2 text-left text-muted">
                      {canReconcile && (
                        <th scope="col" className="w-9 p-2.5">
                          <input
                            type="checkbox"
                            aria-label="Chọn tất cả dòng chưa đối soát"
                            checked={selectable.length > 0 && pickedRows.length === selectable.length}
                            onChange={(e) => setPicked(e.target.checked ? new Set(selectable.map((r) => r.id)) : new Set())}
                          />
                        </th>
                      )}
                      {["Ngày", "Hướng", "Người", "Tài sản", "Nguồn", "Loại", "Phê duyệt & bằng chứng", "Đối soát"].map((h) => (
                        <th key={h} scope="col" className="p-2.5 font-semibold">{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => {
                      const t = r.type_key ? typeByKey.get(r.type_key) : undefined;
                      const total = r.status.items.length;
                      const ok = r.status.items.filter((i) => i.done).length;
                      const label = r.asset.name ?? r.asset.tag ?? r.asset.id;
                      return (
                        <tr key={r.id} className="border-t border-line align-top">
                          {canReconcile && (
                            <td className="p-2.5">
                              {!r.reconciled_at && (
                                <input type="checkbox" aria-label={`Chọn dòng ${label}`} checked={picked.has(r.id)} onChange={() => toggle(r.id)} />
                              )}
                            </td>
                          )}
                          <td className="tabular p-2.5 whitespace-nowrap">{formatDate(r.at)}</td>
                          <td className="p-2.5">
                            <span className="inline-flex items-center gap-1 whitespace-nowrap">
                              {r.direction === "handover" ? <ArrowDownToLine className="size-4 text-done" aria-hidden="true" /> : <ArrowUpFromLine className="size-4 text-waiting" aria-hidden="true" />}
                              {r.direction === "handover" ? "Bàn giao" : "Thu hồi"}
                            </span>
                          </td>
                          <td className="p-2.5">
                            {r.person_name ?? "—"}
                            {r.employee_id && <> · <Mono>{r.employee_id}</Mono></>}
                          </td>
                          <td className="p-2.5">
                            {r.asset.name ?? "—"}
                            <span className="block text-muted">
                              {r.asset.tag && <Mono>{r.asset.tag}</Mono>}
                              {r.asset.fa_code && <> · <Mono>{r.asset.fa_code}</Mono></>}
                            </span>
                            {r.direction === "handover" && (
                              <span className="mt-0.5 block">
                                <DeviceTag valuable={r.device ? r.device.valuable : null} />
                                {r.device && <span className="ml-1 text-xs text-muted">{r.device.name}</span>}
                              </span>
                            )}
                          </td>
                          <td className="p-2.5">
                            {r.source === "job" ? (
                              r.job_id ? <Link className="text-primary underline-offset-2 hover:underline" to={`/lifecycle/jobs/${r.job_id}`}>Job</Link> : "Job"
                            ) : (
                              "Đồng bộ SDP"
                            )}
                            {r.request_ref && <span className="block text-muted"><Mono>{r.request_ref}</Mono></span>}
                          </td>
                          <td className="p-2.5">
                            {r.direction === "return" ? (
                              <span className="text-muted">—</span>
                            ) : canClassify && !r.reconciled_at ? (
                              <Select
                                aria-label={`Loại cấp phát: ${label}`}
                                className="w-52"
                                value={t ? r.type_key! : ""}
                                onChange={(e) => changeType(r, e.target.value || null)}
                              >
                                <option value="">{r.type_key && !t ? GONE_LABEL : "Chưa phân loại"}</option>
                                {policy.contexts.map((c) => (
                                  <optgroup key={c.key} label={c.name}>
                                    {policy.types.filter((x) => x.context === c.key).map((x) => <option key={x.key} value={x.key}>{x.code} · {x.name}</option>)}
                                  </optgroup>
                                ))}
                              </Select>
                            ) : (
                              <>
                                {r.status.frozen ? (
                                  r.type_name ? (
                                    <TypeBadge code={r.type_code} name={r.type_name} tone={toneOf(policy.contexts, t?.context)} />
                                  ) : (
                                    <StatusBadge status="warning" label="Chưa phân loại" />
                                  )
                                ) : t ? (
                                  <TypeBadge code={t.code} name={t.name} tone={toneOf(policy.contexts, t.context)} />
                                ) : r.type_key ? (
                                  <TypeBadge name={GONE_LABEL} tone={NEUTRAL_TONE} />
                                ) : (
                                  <StatusBadge status="warning" label="Chưa phân loại" />
                                )}
                              </>
                            )}
                            {r.status.device_mismatch && (
                              <span className="mt-1 block">
                                <StatusBadge status="mismatch" label="Lệch nhóm thiết bị" />
                              </span>
                            )}
                          </td>
                          <td className="p-2.5">
                            <Button variant="link" onClick={() => setDetailId(r.id)}>
                              <span className="tabular">{ok}/{total}</span>
                              {r.direction === "handover" && !r.type_key ? " · chưa phân loại" : " · chi tiết"}
                              <span className="sr-only">{` – ${label}`}</span>
                            </Button>
                          </td>
                          <td className="p-2.5">
                            {r.reconciled_at ? (
                              <span className="block">
                                <StatusBadge status="done" label="Đã đối soát" />
                                <span className="mt-0.5 block text-muted">{r.reconciled_by} · {formatDate(r.reconciled_at)}</span>
                                {canReconcile && (
                                  <Button variant="link" aria-label={`Bỏ đối soát ${label}`} onClick={() => setUndo(r)}>Bỏ đối soát</Button>
                                )}
                              </span>
                            ) : (
                              <StatusBadge status="pending" label="Chưa đối soát" />
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </>
      )}

      {retype && (
        <ConfirmDialog
          open
          onClose={() => setRetype(null)}
          onConfirm={() => {
            setType.mutate({ id: retype.row.id, type_key: retype.type_key });
            setRetype(null);
          }}
          title="Đổi loại cấp phát"
          confirmLabel="Đổi loại"
        >
          Đổi loại sẽ xoá {retype.row.status.items.filter((i) => i.via === "manual").length} mục đã xác nhận.
        </ConfirmDialog>
      )}
      {detail && <DetailDialog row={detail} canEdit={canClassify && !detail.reconciled_at} onChanged={refresh} onClose={() => setDetailId(null)} />}
      {reconcileOpen && (
        <ReconcileDialog
          rows={pickedRows}
          onClose={() => setReconcileOpen(false)}
          onDone={() => {
            setReconcileOpen(false);
            setPicked(new Set());
            void refresh();
          }}
        />
      )}
      {undo && (
        <UndoDialog
          row={undo}
          onClose={() => setUndo(null)}
          onDone={() => {
            setUndo(null);
            void refresh();
          }}
        />
      )}
    </div>
  );
}

function ItemRow({ row, item, canEdit, onChanged }: { row: Movement; item: Item; canEdit: boolean; onChanged: () => void }) {
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const needNote = item.auto !== null && item.via === "none";
  const mut = useMutation({
    mutationFn: (done: boolean) =>
      api(`${API}/movements/${row.id}/checks/${encodeURIComponent(item.key)}`, { method: "PUT", json: { done, note: done ? note.trim() : "" } }),
    onSuccess: () => {
      setNote("");
      setTried(false);
      onChanged();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const tick = () => {
    setTried(true);
    if (needNote && !note.trim()) return;
    mut.mutate(true);
  };
  return (
    <li className="space-y-2 border-b border-line py-2.5 last:border-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>{item.label}</span>
        {item.via === "auto" && <StatusBadge status="match" label="Tự động" />}
        {item.via === "manual" && <StatusBadge status="done" label="Đã tick" />}
        {item.via === "none" && <StatusBadge status="failed" label="Thiếu" />}
      </div>
      {item.via === "manual" && (
        <p className="text-sm text-muted">
          {item.by}{item.note && <> · {item.note}</>}
        </p>
      )}
      {canEdit && item.via === "none" && (
        <div className="flex flex-wrap items-start gap-2">
          <Field label={`Ghi chú: ${item.label}`} hint={needNote ? "Bắt buộc, ví dụ số ticket." : undefined} error="Cần ghi chú khi xác nhận tay mục tự động." showError={tried && needNote && !note.trim()} className="min-w-52 flex-1">
            <Input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button className="mt-6" loading={mut.isPending} onClick={tick}>Đã có<span className="sr-only">{`: ${item.label}`}</span></Button>
        </div>
      )}
      {canEdit && item.via === "manual" && (
        <Button size="sm" loading={mut.isPending} onClick={() => mut.mutate(false)}>Bỏ tick<span className="sr-only">{`: ${item.label}`}</span></Button>
      )}
    </li>
  );
}

function DetailDialog({ row, canEdit, onChanged, onClose }: { row: Movement; canEdit: boolean; onChanged: () => void; onClose: () => void }) {
  return (
    <Dialog open onClose={onClose} size="lg" title="Phê duyệt & bằng chứng" description={`${row.asset.name ?? row.asset.tag ?? ""} · ${formatDate(row.at)}`}>
      {row.status.frozen && (
        <p className="mb-2 flex items-center gap-1.5 text-sm text-muted">
          <History className="size-4 shrink-0" aria-hidden="true" />
          Trạng thái tại thời điểm đối soát
        </p>
      )}
      {row.direction === "handover" && !row.type_key ? (
        <p className="text-sm text-muted">Chưa phân loại: hãy chọn loại cấp phát ở danh sách để biết cần những mục nào.</p>
      ) : (
        <ul>
          {row.status.items.map((i) => (
            <ItemRow key={i.key} row={row} item={i} canEdit={canEdit} onChanged={onChanged} />
          ))}
        </ul>
      )}
      {row.reconcile_note && <p className="mt-3 text-sm text-muted">Ghi chú đối soát: {row.reconcile_note}</p>}
    </Dialog>
  );
}

function ReconcileDialog({ rows, onClose, onDone }: { rows: Movement[]; onClose: () => void; onDone: () => void }) {
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const gaps = rows.filter((r) => !r.status.complete).length;
  const mut = useMutation({
    mutationFn: () => api(`${API}/reconcile`, { method: "POST", json: { ids: rows.map((r) => r.id), note: note.trim() } }),
    onSuccess: () => {
      toast.success("Đã đánh dấu đối soát");
      onDone();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = () => {
    setTried(true);
    if (gaps > 0 && !note.trim()) return;
    mut.mutate();
  };
  return (
    <Dialog
      open
      onClose={onClose}
      title="Đánh dấu đã đối soát"
      footer={
        <>
          <Button onClick={onClose}>Huỷ</Button>
          <Button variant="primary" loading={mut.isPending} onClick={submit}>Đánh dấu đã đối soát</Button>
        </>
      }
    >
      <p className="mb-3 text-base">Đối soát {rows.length} dòng.</p>
      {gaps > 0 && <p className="mb-3 text-sm text-waiting">{gaps} dòng chưa đủ phê duyệt / bằng chứng: cần ghi chú lý do vẫn đối soát.</p>}
      <Field label="Ghi chú" required={gaps > 0} error="Cần ghi chú khi có dòng chưa đủ." showError={tried && gaps > 0 && !note.trim()}>
        <Textarea value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
      </Field>
    </Dialog>
  );
}

function UndoDialog({ row, onClose, onDone }: { row: Movement; onClose: () => void; onDone: () => void }) {
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const mut = useMutation({
    mutationFn: () => api(`${API}/movements/${row.id}/unreconcile`, { method: "POST", json: { note: note.trim() } }),
    onSuccess: () => {
      toast.success("Đã bỏ đối soát");
      onDone();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title="Bỏ đối soát"
      description={row.asset.name ?? row.asset.tag ?? undefined}
      footer={
        <>
          <Button onClick={onClose}>Huỷ</Button>
          <Button
            variant="primary"
            loading={mut.isPending}
            onClick={() => {
              setTried(true);
              if (note.trim()) mut.mutate();
            }}
          >
            Bỏ đối soát
          </Button>
        </>
      }
    >
      <Field label="Lý do" required error="Cần ghi lý do bỏ đối soát." showError={tried && !note.trim()}>
        <Textarea value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
      </Field>
    </Dialog>
  );
}
