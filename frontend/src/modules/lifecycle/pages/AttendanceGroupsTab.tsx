import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { Download, FileArchive, Mail, PenLine, TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { ApiError, api, errorMessage } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { formatDate, formatDateTime, isoDateVn } from "@/core/lib/format";
import { Button, buttonVariants } from "@/core/ui/button";
import { DataTable } from "@/core/ui/data-table";
import { ConfirmDialog } from "@/core/ui/confirm-dialog";
import { EmptyState, ErrorState, LoadingRows, Panel } from "@/core/ui/feedback";
import { Field, Select } from "@/core/ui/field";
import { HelpTip } from "@/core/ui/help-tip";
import { StatusBadge, type Status } from "@/core/ui/status";

export type DraftStatus = "none" | "draft" | "sending" | "sent" | "failed" | "unknown" | "cancelled" | "error";

export interface AttendanceDraft {
  id: string | null;
  group_id: string;
  group_name: string;
  period: string;
  status: DraftStatus;
  status_detail: string | null;
  employee_count: number;
  missing_count: number;
  warnings: string[];
  // Addresses and subject only for people who may send; the others get the counts (to_count / cc_count).
  to?: string[];
  cc?: string[];
  to_count?: number;
  cc_count?: number;
  subject?: string;
  body: string | null;
  synced_at: string | null;
  created_at: string | null;
  updated_at?: string | null;
  downloaded_at: string | null;
  sent_at: string | null;
  sent_by?: string | null;
  sent_by_name?: string | null;
  filename?: string | null;
  sent_via: "smtp" | "eml" | "manual" | null;
  rejected?: string[];
  has_file: boolean;
}

const BASE = "/api/lifecycle/attendance";
export const draftsKey = (period: string) => ["lifecycle", "attendance", "drafts", period];

const BADGE: Record<DraftStatus, [Status, string]> = {
  none: ["pending", "Chưa soạn"],
  draft: ["waiting", "Nháp"],
  sending: ["in_progress", "Đang gửi"],
  sent: ["done", "Đã gửi"],
  failed: ["failed", "Gửi lỗi"],
  unknown: ["warning", "Không rõ đã gửi chưa"],
  cancelled: ["skipped", "Đã huỷ"],
  error: ["failed", "Lỗi soạn"],
};
const VIA: Record<string, string> = { smtp: "SMTP", eml: "Outlook", manual: "đánh dấu tay" };

export const toCount = (d: AttendanceDraft) => d.to?.length ?? d.to_count ?? 0;

export function DraftStatusBadge({ d }: { d: AttendanceDraft }) {
  const [status, label] = d.status === "sent" && d.rejected?.length ? (["warning", "Đã gửi một phần"] as [Status, string]) : BADGE[d.status];
  const sent = d.status === "sent" ? ` ${formatDate(d.sent_at)}${d.sent_via ? ` (qua ${VIA[d.sent_via] ?? d.sent_via})` : ""}` : "";
  return <StatusBadge status={status} label={label + sent} />;
}

/** Pay period "MM/yyyy" = 26/(MM-1) – 25/MM. Default: the latest period already over (today ≥ 26 → this month). */
export function periodOptions(todayIso: string): { value: string; label: string }[] {
  const [y, m, d] = todayIso.split("-").map(Number) as [number, number, number];
  const out: { value: string; label: string }[] = [];
  for (let i = d >= 26 ? 0 : 1; out.length < 12; i++) {
    const t = new Date(Date.UTC(y, m - 1 - i, 1));
    const mm = String(t.getUTCMonth() + 1).padStart(2, "0");
    const prev = String(((t.getUTCMonth() + 11) % 12) + 1).padStart(2, "0");
    out.push({ value: `${mm}/${t.getUTCFullYear()}`, label: `${mm}/${t.getUTCFullYear()} (26/${prev} – 25/${mm})` });
  }
  return out;
}

export function useDrafts(period: string) {
  return useQuery({
    queryKey: draftsKey(period),
    queryFn: () => api<AttendanceDraft[]>(`${BASE}/drafts?period=${encodeURIComponent(period)}`),
    refetchInterval: (q) => (q.state.data?.some((d) => d.status === "sending") ? 5000 : false),
  });
}

export function lastSync(items: AttendanceDraft[]): string | null {
  return items.reduce<string | null>((a, d) => (d.synced_at && (!a || d.synced_at > a) ? d.synced_at : a), null);
}

const linkBtn = buttonVariants({ size: "sm" });

export function AttendanceGroupsTab() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const options = useMemo(() => periodOptions(isoDateVn()), []);
  const period = options.find((o) => o.value === params.get("period"))?.value ?? options[0]!.value;
  const canSend = can("lifecycle.attendance.send");
  const q = useDrafts(period);
  const items = q.data ?? [];
  const pending = items.some((d) => d.status === "sending");

  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [forceGroup, setForceGroup] = useState<AttendanceDraft | null>(null);
  const mergeDrafts = (r: AttendanceDraft[]) =>
    qc.setQueryData<AttendanceDraft[]>(draftsKey(period), (old) => old?.map((x) => r.find((n) => n.group_id === x.group_id) ?? x));
  const composeOne = (group_id: string, force = false) =>
    api<AttendanceDraft[]>(`${BASE}/drafts/compose`, { method: "POST", json: { period, group_ids: [group_id], ...(force ? { force: true } : {}) } });

  const compose = useMutation({
    mutationFn: ({ group, force }: { group: AttendanceDraft; force?: boolean }) => composeOne(group.group_id, force),
    onSuccess: (r) => { mergeDrafts(r); setForceGroup(null); toast.success("Đã soạn nháp."); },
    onError: (e, { group, force }) => {
      // The .eml was already downloaded for Outlook: ask before replacing it.
      if (!force && e instanceof ApiError && e.code === "draft_downloaded") setForceGroup(group);
      else { setForceGroup(null); toast.error(errorMessage(e)); }
    },
  });

  // One request per group (each stays well under the proxy timeout); a failed group does not stop the rest.
  const composeAll = async () => {
    const todo = items.filter((d) => ["none", "draft", "failed", "error"].includes(d.status));
    let ok = 0;
    let kept = 0;
    const failed: string[] = [];
    for (const [i, g] of todo.entries()) {
      setProgress({ done: i, total: todo.length });
      try {
        mergeDrafts(await composeOne(g.group_id));
        ok++;
      } catch (e) {
        if (e instanceof ApiError && e.code === "no_member_snapshot") {
          toast.error(errorMessage(e));
          setProgress(null);
          void qc.invalidateQueries({ queryKey: draftsKey(period) });
          return;
        }
        if (e instanceof ApiError && e.code === "draft_downloaded") kept++;
        else failed.push(g.group_name);
      }
    }
    setProgress(null);
    void qc.invalidateQueries({ queryKey: draftsKey(period) });
    const notes = [kept ? `${kept} nhóm đã tải .eml được giữ nguyên (dùng “Soạn lại” từng nhóm nếu cần)` : "", failed.length ? `lỗi: ${failed.join(", ")}` : ""].filter(Boolean);
    if (notes.length) toast.warning(`Đã soạn ${ok}/${todo.length} nhóm; ${notes.join("; ")}.`);
    else toast.success(`Đã soạn ${ok} bản nháp email.`);
  };
  const busy = progress !== null || compose.isPending;

  const columns = useMemo<ColumnDef<AttendanceDraft, unknown>[]>(
    () => [
      { accessorKey: "group_name", header: "Nhóm", cell: (c) => <span className="block min-w-40 max-w-64 font-medium text-pretty break-words">{c.row.original.group_name}</span> },
      { accessorKey: "employee_count", header: "Nhân sự", cell: (c) => <span className="tabular">{c.row.original.employee_count}</span> },
      { accessorKey: "missing_count", header: "Thiếu dữ liệu", cell: (c) => <span className="tabular">{c.row.original.missing_count}</span> },
      {
        id: "to",
        header: "Người nhận",
        accessorFn: (d) => toCount(d),
        cell: (c) => {
          const d = c.row.original;
          if (toCount(d)) return <span className="tabular">{toCount(d)}</span>;
          return (
            <span className="block">
              <StatusBadge status="warning" label="Chưa có người nhận" />
              {can("lifecycle.settings.manage") && (
                <Link to="/lifecycle/settings?tab=biostar" className="mt-1 block text-sm text-primary underline">Cấu hình</Link>
              )}
            </span>
          );
        },
      },
      {
        id: "status",
        header: "Tình trạng",
        accessorFn: (d) => d.status,
        cell: (c) => (
          <span className="block">
            <DraftStatusBadge d={c.row.original} />
            {c.row.original.status_detail && <span className="mt-1 block max-w-64 text-xs text-muted text-pretty">{c.row.original.status_detail}</span>}
          </span>
        ),
      },
      {
        id: "warnings",
        header: "Cảnh báo",
        enableSorting: false,
        cell: (c) => {
          const w = c.row.original.warnings;
          if (!w.length) return <span className="text-muted">—</span>;
          return (
            <details className="text-sm">
              <summary className="inline-flex cursor-pointer items-center gap-1 text-waiting">
                <TriangleAlert className="size-4" aria-hidden="true" />
                <span className="tabular">{w.length}</span>
                <span className="sr-only">cảnh báo</span>
              </summary>
              <ul className="mt-1 max-w-72 list-disc pl-4 text-pretty">{w.map((x) => <li key={x}>{x}</li>)}</ul>
            </details>
          );
        },
      },
      {
        id: "actions",
        header: () => <span className="sr-only">Thao tác</span>,
        enableSorting: false,
        cell: (c) => {
          const d = c.row.original;
          const locked = d.status === "sent" || d.status === "sending";
          return (
            <span className="flex min-w-44 flex-wrap items-center justify-end gap-2">
              {d.id && d.has_file && (
                <a className={linkBtn} href={`${BASE}/drafts/${d.id}/file`} download aria-label={`Tải Excel nhóm ${d.group_name}`}>
                  <Download className="size-4" aria-hidden="true" />Tải Excel
                </a>
              )}
              {canSend && !locked && (
                <Button size="sm" onClick={() => compose.mutate({ group: d })} disabled={busy || pending} aria-label={`${d.status === "none" ? "Soạn" : "Soạn lại"} nhóm ${d.group_name}`}>
                  <PenLine className="size-4" aria-hidden="true" />{d.status === "none" ? "Soạn" : "Soạn lại"}
                </Button>
              )}
              {canSend && d.id && (
                <Link className={linkBtn} to={`/lifecycle/attendance/mail?period=${encodeURIComponent(period)}&group=${d.group_id}`} aria-label={`Mở email nhóm ${d.group_name}`}>
                  <Mail className="size-4" aria-hidden="true" />Email
                </Link>
              )}
            </span>
          );
        },
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [can, canSend, busy, pending, period],
  );

  const synced = lastSync(items);
  return (
    <Panel
      title="Báo cáo theo nhóm"
      actions={
        <>
          <HelpTip title="Cách dùng">
            <span className="block">Mỗi nhóm chấm công một file Excel và một email nháp cho kỳ đã chọn (26 tháng trước – 25 tháng này). Thành viên lấy theo nhóm BioStar tại lúc soạn.</span>
            <span className="block">Người nhận đặt ở Cấu hình module › BioStar › Nhóm chấm công. App chỉ soạn nháp; người phụ trách xem rồi gửi.</span>
          </HelpTip>
          {items.some((d) => d.has_file) && (
            <a className={linkBtn} href={`${BASE}/drafts/files.zip?period=${encodeURIComponent(period)}`} download>
              <FileArchive className="size-4" aria-hidden="true" />Tải tất cả (.zip)
            </a>
          )}
          {canSend && (
            <Button size="sm" variant="primary" onClick={() => void composeAll()} loading={progress !== null} disabled={busy || pending || items.length === 0}>
              {progress === null && <PenLine className="size-4" aria-hidden="true" />}Soạn tất cả
            </Button>
          )}
        </>
      }
    >
      <div className="grid gap-3">
        <Field label="Kỳ báo cáo" className="w-full max-w-sm">
          <Select value={period} onChange={(e) => setParams((p) => { const n = new URLSearchParams(p); n.set("period", e.target.value); return n; }, { replace: true })}>
            {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </Select>
        </Field>
        <p role="status" aria-live="polite" className={progress ? "text-sm" : "sr-only"}>
          {progress ? `Đang soạn ${Math.min(progress.done + 1, progress.total)}/${progress.total}…` : ""}
        </p>
        {synced && <p className="text-sm text-muted">Dữ liệu BioStar đồng bộ thành công lần cuối {formatDateTime(synced)}.</p>}
        {q.isLoading ? (
          <LoadingRows rows={4} />
        ) : q.isError ? (
          <ErrorState error={q.error} onRetry={() => void q.refetch()} />
        ) : (
          <DataTable
            data={items}
            columns={columns}
            caption="Nhóm chấm công của kỳ"
            getRowId={(d) => d.group_id}
            empty={<EmptyState icon={Mail} title="Chưa có nhóm chấm công">Tạo nhóm ở Cấu hình module › BioStar › Nhóm chấm công.</EmptyState>}
          />
        )}
      </div>
      <ConfirmDialog
        open={!!forceGroup}
        onClose={() => setForceGroup(null)}
        onConfirm={() => forceGroup && compose.mutate({ group: forceGroup, force: true })}
        title="Soạn lại bản nháp đã tải về?"
        confirmLabel="Soạn lại"
        confirmVariant="primary"
      >
        Bản nháp của nhóm {forceGroup?.group_name} đã được tải về để gửi bằng Outlook. Soạn lại sẽ thay file và nội dung bản nháp; file .eml đã tải trước đó sẽ không còn khớp.
      </ConfirmDialog>
    </Panel>
  );
}
