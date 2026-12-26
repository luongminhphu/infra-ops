import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ListChecks, TriangleAlert } from "lucide-react";
import { api } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { formatDate } from "@/core/lib/format";
import { PRESETS, presetRange, todayVn, type PresetKey } from "@/core/lib/periods";
import { Button } from "@/core/ui/button";
import { DateInput } from "@/core/ui/date-input";
import { EmptyState, ErrorState, LoadingRows, Mono, PageHeader, Panel } from "@/core/ui/feedback";
import { Field } from "@/core/ui/field";
import { HelpTip } from "@/core/ui/help-tip";
import { StatusBadge, type Status } from "@/core/ui/status";
import { WORKFLOW_LABEL } from "../jobs";

type MetricKey = "lock" | "onboard" | "assets";

interface Metric {
  key: MetricKey;
  target: number;
  limit: number | null;
  on_time: number;
  missed: number;
  pending: number;
  late_request: number;
  unknown: number;
  rate: number | null;
}

interface Case {
  metric: MetricKey;
  state: "missed" | "late_request" | "unknown";
  employee_id: string;
  full_name: string;
  effective_date: string;
  request: string;
  job_id: string | null;
  reason: string;
}

interface Metrics {
  from: string;
  to: string;
  alerts: { enabled: boolean; smtp: boolean; recipients: number };
  accounts_measured: boolean;
  metrics: Metric[];
  cases: Case[];
  cases_total: number;
  backlog: { name: string | null; open: number; late: number; failed: number }[];
  waiting_steps: { workflow_key: string; step: string; count: number; failed: number }[];
}

const SHORT: Record<MetricKey, string> = { lock: "Khoá tài khoản", onboard: "Onboard", assets: "Trả tài sản" };
const STATE: Record<Case["state"], { status: Status; label: string }> = {
  missed: { status: "failed", label: "Chưa đạt" },
  late_request: { status: "warning", label: "Request đến muộn" },
  unknown: { status: "pending", label: "Chưa đo được" },
};

const CARD: Record<MetricKey, { title: (limit: number | null) => string; help: string }> = {
  lock: {
    title: (n) => `Offboard khoá đúng giờ (trong ${n} giờ)`,
    help: "Tính lúc app khoá xong AD và BioStar; khoá thủ công tính theo lúc bấm xác nhận.",
  },
  onboard: {
    title: (n) => (n ? `Onboard sẵn sàng trước ngày vào ${n} ngày` : "Onboard sẵn sàng trước ngày vào"),
    help: "Tài khoản và thiết bị xong trước 00:00 ngày vào, hoặc sớm hơn theo số ngày đã cấu hình. Khi tích hợp Microsoft tắt, chỉ xét thiết bị.",
  },
  assets: {
    title: (n) => `Trả đủ tài sản trong ${n} ngày`,
    help: "Ngày lịch, kể từ ngày làm cuối. Nợ đã được duyệt vẫn tính là chưa trả đủ.",
  },
};

function MetricCard({ m, note }: { m: Metric; note?: string }) {
  const card = CARD[m.key];
  const title = card.title(m.limit);
  const due = m.on_time + m.missed;
  const extra = [
    [m.pending, "chưa tới hạn"],
    [m.late_request, "request đến muộn"],
    [m.unknown, "chưa đo được"],
  ].filter(([n]) => n);
  return (
    <section aria-label={title} className="rounded-md border border-line bg-surface px-4 py-3">
      <h2 className="flex items-center gap-1 text-sm font-medium text-muted">
        {title}
        <HelpTip title={title}>
          <span className="block">{card.help}</span>
          <span className="block">Thời hạn và mục tiêu sửa được ở Cấu hình module.</span>
        </HelpTip>
      </h2>
      <p className="mt-0.5 flex flex-wrap items-center gap-2">
        {/* Floor, computed from the counts: a single miss must never read as 100%. */}
        <span className="text-2xl font-semibold tabular">{due ? `${Math.floor((m.on_time * 100) / due)}%` : "—"}</span>
        {due > 0 && (m.on_time * 100 >= m.target * due ? <StatusBadge status="done" label="Đạt" /> : <StatusBadge status="failed" label="Chưa đạt" />)}
      </p>
      <p className="text-sm">{due ? `${m.on_time}/${due} đúng hạn` : "Chưa có dữ liệu"} · mục tiêu {m.target}%</p>
      {note && <p className="text-xs text-muted">{note}</p>}
      {extra.length > 0 && <p className="text-xs text-muted">{extra.map(([n, label]) => `${n} ${label}`).join(" · ")}</p>}
    </section>
  );
}

/** Why the instant e-mail is not going out, with a link only for those who can fix it. */
function AlertBanner({ alerts }: { alerts: Metrics["alerts"] }) {
  const { can } = useAuth();
  const problems: { text: string; to?: string; link?: string }[] = [];
  if (!alerts.enabled)
    problems.push({ text: "công tắc gửi thông báo đang tắt.", to: can("core.notifications.manage") ? "/me/notifications" : undefined, link: "Mở Thông báo" });
  if (!alerts.smtp) problems.push({ text: "chưa cấu hình SMTP.", to: can("core.connections.manage") ? "/settings/smtp" : undefined, link: "Mở Cấu hình SMTP" });
  if (!alerts.recipients) problems.push({ text: "chưa có người nhận nào có e-mail và quyền nhận cảnh báo." });
  if (!problems.length) return null;
  return (
    <div role="status" className="mb-4 flex gap-2 rounded-md border border-waiting bg-waiting-soft px-3 py-2 text-sm">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-waiting" aria-hidden="true" />
      <div>
        {problems.map((p) => (
          <p key={p.text}>
            Email báo ngay khi Offboard quá giờ khoá đang không gửi được: {p.text}
            {p.to && <> <Link to={p.to} className="font-medium text-primary underline">{p.link}</Link></>}
          </p>
        ))}
      </div>
    </div>
  );
}

function Table({ label, head, children }: { label: string; head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto" tabIndex={0} aria-label={`${label} (cuộn ngang)`}>
      <table className="w-full text-left text-sm">
        <caption className="sr-only">{label}</caption>
        <thead className="bg-surface-2 text-muted">
          <tr>
            {head.map((h) => <th key={h} scope="col" className="px-3 py-2 font-semibold whitespace-nowrap">{h}</th>)}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

function Cases({ cases, total }: { cases: Case[]; total: number }) {
  const [filter, setFilter] = useState<MetricKey | "">("");
  const rows = filter ? cases.filter((c) => c.metric === filter) : cases;
  return (
    <Panel title="Trường hợp cần xem" className="mb-4" bodyClassName="p-0">
      <div role="group" aria-label="Lọc theo chỉ số" className="flex flex-wrap gap-1.5 px-4 py-2.5">
        {(["", "lock", "onboard", "assets"] as const).map((k) => (
          <Button key={k} size="sm" variant={filter === k ? "primary" : "secondary"} aria-pressed={filter === k} onClick={() => setFilter(k)}>
            {k ? SHORT[k] : "Tất cả"}
          </Button>
        ))}
      </div>
      {total > cases.length && (
        <p className="px-4 pb-2 text-sm text-waiting">
          Chỉ hiện {cases.length} trong {total} trường hợp mới nhất. Chọn kỳ ngắn hơn để xem đủ.
        </p>
      )}
      {rows.length === 0 ? (
        <EmptyState icon={ListChecks} title="Không có trường hợp nào">Không có việc trễ, request đến muộn hoặc việc chưa đo được trong phần đang xem.</EmptyState>
      ) : (
        <Table label="Trường hợp cần xem" head={["Chỉ số", "Nhân viên", "Ngày hiệu lực", "Request", "Trạng thái", "Lý do", "Job"]}>
          {rows.map((c) => (
            <tr key={`${c.metric}-${c.request}-${c.employee_id}`} className="border-t border-line align-top">
              <td className="px-3 py-2 whitespace-nowrap">{SHORT[c.metric]}</td>
              <th scope="row" className="px-3 py-2 font-medium">
                {c.full_name}
                <span className="block font-normal text-muted"><Mono>{c.employee_id}</Mono></span>
              </th>
              <td className="px-3 py-2 tabular whitespace-nowrap">{formatDate(c.effective_date)}</td>
              <td className="px-3 py-2 whitespace-nowrap"><Mono>{c.request}</Mono></td>
              <td className="px-3 py-2"><StatusBadge {...STATE[c.state]} /></td>
              <td className="min-w-48 px-3 py-2">{c.reason}</td>
              <td className="px-3 py-2 whitespace-nowrap">
                {c.job_id ? <Link to={`/lifecycle/jobs/${c.job_id}`} className="font-medium text-primary underline">Mở Job</Link> : <span className="text-muted">—</span>}
              </td>
            </tr>
          ))}
        </Table>
      )}
    </Panel>
  );
}

export function MetricsPage() {
  const { can } = useAuth();
  const today = todayVn();
  const [preset, setPreset] = useState<PresetKey>("quarter");
  const [range, setRange] = useState(presetRange("quarter", today));
  const [custom, setCustom] = useState(range);
  const customValid = Boolean(custom.from && custom.to && custom.from <= custom.to);
  const q = useQuery({
    queryKey: ["lifecycle", "metrics", range.from, range.to],
    queryFn: () => api<Metrics>(`/api/lifecycle/metrics?${new URLSearchParams(range)}`),
  });
  const d = q.data;
  const choose = (k: PresetKey) => {
    setPreset(k);
    if (k !== "custom") setRange(presetRange(k, today));
  };
  return (
    <>
      <PageHeader title="Chỉ số Job" description="Onboard, Offboard và thu hồi tài sản có đúng hạn không, việc đang tồn ở đâu. Kỳ tính theo ngày hiệu lực của request." />
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <div role="group" aria-label="Kỳ thống kê" className="flex flex-wrap gap-1.5">
          {PRESETS.map((p) => (
            <Button key={p.key} size="sm" variant={preset === p.key ? "primary" : "secondary"} aria-pressed={preset === p.key} onClick={() => choose(p.key)}>
              {p.label}
            </Button>
          ))}
        </div>
        {preset === "custom" && (
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (customValid) setRange(custom);
            }}
          >
            <Field label="Từ ngày"><DateInput value={custom.from} onChange={(v) => setCustom((c) => ({ ...c, from: v }))} /></Field>
            <Field label="Đến ngày" error="Ngày kết thúc phải sau ngày bắt đầu." showError={Boolean(custom.from && custom.to) && !customValid}>
              <DateInput value={custom.to} onChange={(v) => setCustom((c) => ({ ...c, to: v }))} />
            </Field>
            <Button type="submit" size="sm" variant="primary" disabled={!customValid} className="mb-1">Xem</Button>
          </form>
        )}
      </div>
      <p className="mb-3 text-sm text-muted">Kỳ (theo ngày hiệu lực): {formatDate(range.from)} – {formatDate(range.to)}</p>

      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.isLoading && <LoadingRows rows={6} />}
      {d && (
        <>
          <AlertBanner alerts={d.alerts} />
          {can("lifecycle.settings.manage") && (
            <p className="mb-2 text-sm">
              <Link to="/lifecycle/settings#metric-targets" className="font-medium text-primary underline">Sửa thời hạn và mục tiêu</Link>
            </p>
          )}
          <div className="mb-4 grid gap-3 md:grid-cols-3">
            {d.metrics.map((m) => <MetricCard key={m.key} m={m} note={m.key === "onboard" && !d.accounts_measured ? "Chỉ xét thiết bị: tích hợp Microsoft đang tắt nên chưa đo được tài khoản." : undefined} />)}
          </div>
          <Cases cases={d.cases} total={d.cases_total} />
          <div className="grid items-start gap-4 lg:grid-cols-2">
            <Panel title="Tồn đọng theo người" description="Tại thời điểm hiện tại" bodyClassName="p-0">
              {d.backlog.length === 0 ? (
                <p className="p-4 text-sm text-muted">Không có Job đang mở.</p>
              ) : (
                <Table label="Tồn đọng theo người" head={["Người phụ trách", "Đang mở", "Quá hạn", "Lỗi"]}>
                  {d.backlog.map((r) => (
                    <tr key={r.name ?? ""} className="border-t border-line">
                      <th scope="row" className="px-3 py-2 font-medium">{r.name ?? <span className="text-muted">Chưa ai nhận</span>}</th>
                      <td className="px-3 py-2 tabular">{r.open}</td>
                      <td className={`px-3 py-2 tabular ${r.late ? "font-semibold text-failed" : ""}`}>{r.late}</td>
                      <td className="px-3 py-2 tabular">{r.failed}</td>
                    </tr>
                  ))}
                </Table>
              )}
            </Panel>
            <Panel title="Đang chờ người ở bước" description="Tại thời điểm hiện tại" bodyClassName="p-0">
              {d.waiting_steps.length === 0 ? (
                <p className="p-4 text-sm text-muted">Không có Job đang chờ người.</p>
              ) : (
                <Table label="Đang chờ người ở bước" head={["Quy trình", "Bước", "Số Job", "Lỗi"]}>
                  {d.waiting_steps.map((r) => (
                    <tr key={`${r.workflow_key}-${r.step}`} className="border-t border-line">
                      <td className="px-3 py-2 whitespace-nowrap">{WORKFLOW_LABEL[r.workflow_key] ?? r.workflow_key}</td>
                      <th scope="row" className="px-3 py-2 font-medium">{r.step}</th>
                      <td className="px-3 py-2 tabular">{r.count}</td>
                      <td className="px-3 py-2 tabular">{r.failed}</td>
                    </tr>
                  ))}
                </Table>
              )}
            </Panel>
          </div>
        </>
      )}
    </>
  );
}
