import { Link } from "react-router-dom";
import { FlaskConical } from "lucide-react";
import type { Job } from "../jobs";

/** Shown on every view of a dry-run Job so nobody mistakes it for the real thing. */
export function DryRunBanner({ job }: { job: Job }) {
  if (!job.dry_run) return null;
  return (
    <div role="note" className="mx-auto mb-3 flex max-w-5xl flex-wrap items-center justify-between gap-2 rounded-md border border-waiting bg-waiting-soft px-3 py-2 text-sm">
      <p className="flex items-center gap-2 font-medium text-waiting">
        <FlaskConical className="size-4 shrink-0" aria-hidden="true" />
        <span>CHẠY THỬ – không ghi gì ra hệ thống thật. Các dòng “Giả định” là mô phỏng.</span>
      </p>
      <Link to={`/lifecycle/dry-runs/${job.id}`} className="font-medium text-primary hover:underline">Xem báo cáo chạy thử</Link>
    </div>
  );
}
