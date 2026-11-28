import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { CircleCheck, FileDown, Info, TriangleAlert, Pencil, Lightbulb, type LucideIcon } from "lucide-react";
import { api } from "@/core/api/client";
import { buttonVariants } from "@/core/ui/button";
import { ErrorState, LoadingRows, PageHeader, Panel } from "@/core/ui/feedback";
import { StatusBadge } from "@/core/ui/status";
import { formatDateTime } from "@/core/lib/format";
import { cn } from "@/core/lib/cn";
import { STEP_STATUS, type Job, type StepStatus } from "../jobs";
import { DryRunBanner } from "./DryRunBanner";

type Kind = "write" | "assumption" | "warning";
interface Effect { seq: number; step_key: string; step_title: string; op: string; target: string; payload: unknown; kind: Kind; note: string; created_at: string }
interface Report {
  job: Job;
  steps: { key: string; title: string; status: StepStatus; message: string; started_at: string | null; finished_at: string | null }[];
  systems: { system: string; label: string; effects: Effect[] }[];
  notes: string[];
}

const KIND: Record<Kind, { label: string; icon: LucideIcon; cls: string }> = {
  write: { label: "Ghi", icon: Pencil, cls: "text-progress" },
  assumption: { label: "Giả định", icon: Lightbulb, cls: "text-waiting" },
  warning: { label: "Cảnh báo", icon: TriangleAlert, cls: "text-failed" },
};

export function DryRunReportPage() {
  const { id = "" } = useParams();
  const q = useQuery({ queryKey: ["dry-run-report", id], queryFn: () => api<Report>(`/api/core/jobs/${id}/dry-run-report`) });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isLoading || !q.data) return <div className="rounded-md border border-line bg-surface"><LoadingRows rows={6} /></div>;
  const { job, steps, systems, notes } = q.data;
  return (
    <>
      <DryRunBanner job={job} />
      <PageHeader
        title={`Báo cáo chạy thử – ${job.workflow_title} – ${job.subject_label}`}
        actions={
          <>
            <Link to={`/lifecycle/jobs/${job.id}`} className={buttonVariants({ variant: "secondary", size: "sm" })}>Mở Job</Link>
            <a href={`/api/core/jobs/${job.id}/dry-run-report.xlsx`} download className={buttonVariants({ variant: "primary", size: "sm" })}>
              <FileDown className="size-4" aria-hidden="true" />Xuất Excel
            </a>
          </>
        }
      />
      <div role="note" className="mb-4 rounded-md border border-line bg-surface-2 p-3 text-sm">
        <p className="mb-1 flex items-center gap-2 font-medium"><Info className="size-4 shrink-0" aria-hidden="true" />Đọc báo cáo này thế nào</p>
        <ul className="list-disc space-y-1 pl-6">{notes.map((n) => <li key={n}>{n}</li>)}</ul>
      </div>
      <Panel title="Các bước">
        <ol className="space-y-2">
          {steps.map((s) => {
            const st = STEP_STATUS[s.status];
            return (
              <li key={s.key} className="flex flex-wrap items-start justify-between gap-2 text-sm">
                <span className="min-w-0">
                  <span className="flex flex-wrap items-center gap-2 font-medium">{s.title}<StatusBadge status={st.status} label={st.label} /></span>
                  {s.message && <span className="block text-muted">{s.message}</span>}
                </span>
                <span className="tabular text-muted">{s.finished_at ? formatDateTime(s.finished_at) : s.started_at ? formatDateTime(s.started_at) : ""}</span>
              </li>
            );
          })}
        </ol>
      </Panel>
      {systems.filter((s) => s.effects.length).map((sys) => (
        <Panel key={sys.system} title={sys.label} className="mt-4">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Thao tác dự kiến trên {sys.label}</caption>
              <thead><tr className="text-muted"><th scope="col" className="py-1 pr-3">Bước</th><th scope="col" className="py-1 pr-3">Loại</th><th scope="col" className="py-1 pr-3">Thao tác</th><th scope="col" className="py-1 pr-3">Đối tượng</th><th scope="col" className="py-1">Ghi chú</th></tr></thead>
              <tbody>
                {sys.effects.map((e) => {
                  const k = KIND[e.kind];
                  return (
                    <tr key={e.seq} className="border-t border-line align-top">
                      <td className="py-1.5 pr-3">{e.step_title}</td>
                      <td className="py-1.5 pr-3"><span className={cn("inline-flex items-center gap-1 font-medium whitespace-nowrap", k.cls)}><k.icon className="size-4" aria-hidden="true" />{k.label}</span></td>
                      <td className="py-1.5 pr-3">{e.op}</td>
                      <td className="py-1.5 pr-3 break-all">{e.target}</td>
                      <td className="py-1.5">
                        {e.note}
                        <details className="mt-1">
                          <summary className="cursor-pointer text-primary">Xem payload</summary>
                          <pre className="mt-1 max-w-xl overflow-x-auto rounded-md bg-surface-2 p-2 text-xs whitespace-pre-wrap break-all">{JSON.stringify(e.payload, null, 2)}</pre>
                        </details>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Panel>
      ))}
      {!systems.some((s) => s.effects.length) && (
        <p className="mt-4 flex items-center gap-2 text-sm text-muted"><CircleCheck className="size-4" aria-hidden="true" />Chưa có thao tác nào được ghi nhận.</p>
      )}
    </>
  );
}
