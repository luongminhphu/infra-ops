import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { FlaskConical } from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { Button } from "@/core/ui/button";
import { DataTable } from "@/core/ui/data-table";
import { Dialog } from "@/core/ui/dialog";
import { EmptyState, ErrorState, LoadingRows, Mono, PageHeader } from "@/core/ui/feedback";
import { Field, Select, Textarea } from "@/core/ui/field";
import { HelpTip } from "@/core/ui/help-tip";
import { StatusBadge } from "@/core/ui/status";
import { JOB_STATUS, type JobStatus } from "../jobs";

interface DryRunRow {
  id: string;
  workflow_key: string;
  workflow_title: string;
  subject_label: string;
  external_ref: string | null;
  status: JobStatus;
  created_by: string;
  created_at: string;
  closed_at: string | null;
  effects: number;
  warnings: number;
}

const LIMIT = 50;
const isOpen = (r: DryRunRow) => !["completed", "cancelled"].includes(r.status);

export function DryRunsPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [status, setStatus] = useState("open");
  const [target, setTarget] = useState<DryRunRow | null>(null);
  const [reason, setReason] = useState("");
  const list = useQuery({
    queryKey: ["dry-runs", status],
    queryFn: () => api<DryRunRow[]>(`/api/core/dry-runs?${new URLSearchParams({ status, limit: String(LIMIT) })}`),
  });
  const cancel = useMutation({
    mutationFn: (r: DryRunRow) => api(`/api/core/jobs/${r.id}/cancel`, { method: "POST", json: { reason } }),
    onSuccess: () => { toast.success("Đã huỷ lần chạy thử."); setTarget(null); qc.invalidateQueries({ queryKey: ["dry-runs"] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const canCancel = can("lifecycle.job.execute");

  const columns = useMemo<ColumnDef<DryRunRow, unknown>[]>(() => [
    { accessorKey: "created_at", header: "Thời gian tạo", cell: (c) => <span className="tabular whitespace-nowrap">{c.row.original.created_at}</span> },
    { accessorKey: "workflow_title", header: "Quy trình" },
    {
      accessorKey: "subject_label",
      header: "Nhân viên",
      cell: (c) => (
        <button type="button" onClick={() => navigate(`/lifecycle/dry-runs/${c.row.original.id}`)} className="cursor-pointer text-left font-medium whitespace-nowrap hover:text-primary hover:underline">
          {c.row.original.subject_label}
        </button>
      ),
    },
    { accessorKey: "external_ref", header: "Request", cell: (c) => <Mono>#{c.row.original.external_ref ?? "—"}</Mono> },
    { accessorKey: "created_by", header: "Người chạy" },
    { accessorKey: "status", header: "Trạng thái", cell: (c) => <StatusBadge status={JOB_STATUS[c.row.original.status].status} label={JOB_STATUS[c.row.original.status].label} /> },
    { accessorKey: "effects", header: "Thay đổi", cell: (c) => <span className="tabular">{c.row.original.effects}</span> },
    {
      accessorKey: "warnings",
      header: "Cảnh báo",
      cell: (c) => (c.row.original.warnings ? <StatusBadge status="warning" label={`${c.row.original.warnings} cảnh báo`} /> : <span className="text-muted">0</span>),
    },
    ...(canCancel
      ? [{
          id: "actions",
          header: "Thao tác",
          enableSorting: false,
          cell: (c) => isOpen(c.row.original) ? (
            <Button size="sm" variant="danger" onClick={(e) => { e.stopPropagation(); setReason(""); setTarget(c.row.original); }}>Huỷ</Button>
          ) : null,
        } as ColumnDef<DryRunRow, unknown>]
      : []),
  ], [navigate, canCancel]);

  return (
    <>
      <PageHeader
        title="Các lần chạy thử"
        description={
          <>
            Các lần chạy thử Job (mặc định chỉ lần đang mở; chọn “Tất cả” để xem cả đã xong hoặc huỷ).
            <HelpTip title="Chạy thử là gì?">
              <span className="block">Chạy thử đọc dữ liệu thật nhưng không ghi gì ra hệ thống thật; các thao tác ghi được ghi lại thành báo cáo “sẽ làm gì”.</span>
              <span className="block">Trước khi hạ phiên bản: tắt Cho phép chạy thử, rồi huỷ mọi lần còn mở ở đây.</span>
              <span className="block">Lần chạy thử bỏ dở quá 14 ngày tự huỷ; lần đã kết thúc quá 30 ngày bị xoá cùng báo cáo.</span>
            </HelpTip>
          </>
        }
      />
      <div className="mb-3 max-w-xs">
        <Field label="Trạng thái">
          <Select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="open">Đang mở</option>
            <option value="">Tất cả</option>
            {(Object.keys(JOB_STATUS) as JobStatus[]).map((s) => <option key={s} value={s}>{JOB_STATUS[s].label}</option>)}
          </Select>
        </Field>
      </div>
      {list.isError ? (
        <ErrorState error={list.error} onRetry={() => list.refetch()} />
      ) : list.isLoading ? (
        <div className="rounded-md border border-line bg-surface"><LoadingRows rows={6} /></div>
      ) : (
        <>
        <DataTable
          data={list.data ?? []}
          columns={columns}
          caption="Các lần chạy thử"
          getRowId={(r) => r.id}
          onRowClick={(r) => navigate(`/lifecycle/dry-runs/${r.id}`)}
          empty={<EmptyState icon={FlaskConical} title="Chưa có lần chạy thử nào">Mở một request RTR và bấm “Chạy thử” để mô phỏng Job mà không ghi ra hệ thống thật.</EmptyState>}
        />
        {(list.data?.length ?? 0) >= LIMIT && (
          <p className="mt-2 text-sm text-muted">Hiển thị {LIMIT} lần gần nhất – lọc trạng thái để xem thêm.</p>
        )}
        </>
      )}
      <Dialog
        open={!!target}
        onClose={() => setTarget(null)}
        title="Huỷ lần chạy thử?"
        size="sm"
        footer={
          <>
            <Button onClick={() => setTarget(null)}>Giữ nguyên</Button>
            <Button variant="danger" disabled={reason.trim().length < 3} loading={cancel.isPending} onClick={() => target && cancel.mutate(target)}>Huỷ lần chạy thử</Button>
          </>
        }
      >
        <p className="mb-3 text-sm">Các bước chưa chạy sẽ không chạy nữa. Lần chạy thử không ghi gì ra hệ thống thật nên không có gì cần khôi phục.</p>
        <Field label="Lý do" required hint="Ghi vào nhật ký Job và Nhật ký kiểm tra.">
          <Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
        </Field>
      </Dialog>
    </>
  );
}
