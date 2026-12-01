import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/core/api/client";
import { formatDateTime } from "@/core/lib/format";
import { Button } from "@/core/ui/button";
import { ErrorState, LoadingRows, PageHeader, Panel } from "@/core/ui/feedback";
import { Field, Input, Select } from "@/core/ui/field";
import { HelpTip } from "@/core/ui/help-tip";
import { StatusIcon, type Status } from "@/core/ui/status";

type Security = "none" | "starttls" | "ssl";

interface Smtp {
  configured: boolean;
  version: number | null;
  profile_id: string | null;
  profile_name: string | null;
  enabled: boolean;
  environment: string;
  host: string;
  port: number;
  security: Security;
  verify_tls: boolean;
  username: string;
  has_password: boolean;
  from_address: string;
  from_name: string;
  updated_at: string | null;
  other_profiles: string[];
  credentials_cleared?: boolean;
}

interface Step { key: string; label: string; status: "ok" | "warn" | "fail" | "skip"; detail: string; hint: string }
interface CheckResult { ok: boolean; steps: Step[]; elapsed_ms: number }

const KEY = ["core", "mail", "smtp"] as const;
const URL = "/api/core/mail/smtp";
const STEP: Record<Step["status"], Status> = { ok: "done", warn: "warning", fail: "failed", skip: "skipped" };
const STEP_LABEL: Record<Step["status"], string> = { ok: "Đạt", warn: "Cảnh báo", fail: "Lỗi", skip: "Bỏ qua" };
const EMAIL = /^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$/;

function Notice({ children }: { children: React.ReactNode }) {
  return (
    <p role="status" className="flex items-start gap-2 rounded-sm border border-line-strong bg-surface-2 px-3 py-2 text-sm">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-failed" aria-hidden="true" />
      <span>{children}</span>
    </p>
  );
}

/** Hệ thống › Cấu hình SMTP: the one shared mail server used by the "Việc tiếp theo" digest and attendance e-mail. */
export function SmtpPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: KEY, queryFn: () => api<Smtp>(URL) });
  const [f, setF] = useState<Smtp | null>(null);
  const [password, setPassword] = useState("");
  const [clearPassword, setClearPassword] = useState(false);
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const [submitted, setSubmitted] = useState(false);
  const [cleared, setCleared] = useState(false);
  const [result, setResult] = useState<CheckResult | null>(null);
  const [to, setTo] = useState("");
  useEffect(() => {
    if (q.data) {
      setF(q.data);
      setPassword("");
      setClearPassword(false);
    }
  }, [q.data]);

  const body = f && {
    version: f.version,
    host: f.host.trim(),
    port: f.port,
    security: f.security,
    verify_tls: f.security === "none" ? true : f.verify_tls,
    username: f.username.trim(),
    password,
    clear_password: clearPassword,
    from_address: f.from_address.trim(),
    from_name: f.from_name.trim(),
  };
  const save = useMutation({
    mutationFn: () => api<Smtp>(URL, { method: "PUT", json: body }),
    onSuccess: async (d) => {
      toast.success("Đã lưu cấu hình SMTP.");
      setCleared(Boolean(d.credentials_cleared));
      await qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const check = useMutation({
    mutationFn: () => api<CheckResult>(`${URL}/check`, { method: "POST", json: body }),
    onSuccess: setResult,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const test = useMutation({
    mutationFn: () => api<{ ok: boolean }>(`${URL}/test`, { method: "POST", json: { to: to.trim() } }),
    onSuccess: () => toast.success("Đã gửi thư thử."),
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isLoading) return <LoadingRows rows={4} />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!f) return null;
  const set = (patch: Partial<Smtp>) => setF({ ...f, ...patch });
  const touch = (k: string) => setTouched((t) => ({ ...t, [k]: true }));
  const show = (k: string) => submitted || touched[k] === true;
  const errors = {
    host: /^[A-Za-z0-9.-]{1,253}$/.test(f.host.trim()) ? "" : "Nhập tên máy chủ hợp lệ, ví dụ smtp.congty.local.",
    port: Number.isInteger(f.port) && f.port >= 1 && f.port <= 65535 ? "" : "Cổng từ 1 đến 65535.",
    from_address: EMAIL.test(f.from_address.trim()) ? "" : "Nhập địa chỉ e-mail hợp lệ.",
  };
  const invalid = Object.values(errors).some(Boolean);
  const run = (m: { mutate: () => void }) => {
    setSubmitted(true);
    if (!invalid) m.mutate();
  };
  const conn = f.profile_id ? `/settings/connections/${f.profile_id}` : null;
  const toOk = EMAIL.test(to.trim());

  return (
    <>
      <PageHeader title="Cấu hình SMTP" description="Máy chủ gửi thư dùng chung cho cả hệ thống." />
      <div className="grid max-w-2xl gap-4">
        {cleared && <Notice>Đã xoá mật khẩu đã lưu vì máy chủ hoặc tài khoản thay đổi – nhập lại mật khẩu.</Notice>}
        {f.profile_id && !f.enabled && (
          <Notice>Kết nối SMTP đang tắt ở <Link to={conn!} className="font-medium text-primary underline">Kết nối hệ thống</Link> nên chưa gửi được thư.</Notice>
        )}
        {f.profile_id && f.environment !== "prod" && (
          <Notice>Kết nối SMTP không thuộc môi trường prod ({f.environment}) nên không được dùng để gửi thư. <Link to={conn!} className="font-medium text-primary underline">Mở kết nối</Link></Notice>
        )}
        {f.other_profiles.length > 0 && <Notice>Các kết nối SMTP khác không được dùng: {f.other_profiles.join(", ")}.</Notice>}
        <Panel
          title={
            <span className="inline-flex items-center gap-1.5">
              Cấu hình SMTP
              <HelpTip title="SMTP dùng chung">
                <span className="block">Dùng chung cho thư tóm tắt “Việc tiếp theo” và email báo cáo chấm công. Không còn chọn kết nối SMTP ở từng nơi.</span>
                <span className="block">Mật khẩu được mã hoá và không bao giờ hiển thị lại.</span>
              </HelpTip>
            </span>
          }
          description={f.updated_at ? `Cập nhật lần cuối ${formatDateTime(f.updated_at)}` : "Chưa cấu hình."}
        >
          <form
            className="grid gap-4"
            noValidate
            onSubmit={(e) => {
              e.preventDefault();
              run(save);
            }}
          >
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_8rem]">
              <Field label="Máy chủ SMTP" required error={errors.host} showError={show("host")}>
                <Input value={f.host} onChange={(e) => set({ host: e.target.value })} onBlur={() => touch("host")} placeholder="smtp.congty.local" autoComplete="off" />
              </Field>
              <Field label="Cổng" required error={errors.port} showError={show("port")}>
                <Input type="number" min={1} max={65535} value={f.port} onChange={(e) => set({ port: Number(e.target.value) })} onBlur={() => touch("port")} />
              </Field>
            </div>
            <Field label="Bảo mật kết nối">
              <Select value={f.security} onChange={(e) => set({ security: e.target.value as Security })}>
                <option value="starttls">STARTTLS (thường cổng 587)</option>
                <option value="ssl">SSL/TLS (thường cổng 465)</option>
                <option value="none">Không mã hoá</option>
              </Select>
            </Field>
            {f.security !== "none" && (
              <div className="flex items-center gap-1">
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" className="size-4 accent-primary" checked={f.verify_tls} onChange={(e) => set({ verify_tls: e.target.checked })} />
                  Kiểm tra chứng chỉ TLS
                </label>
                <HelpTip title="Chứng chỉ TLS">
                  <span className="block">Chỉ tắt với chứng chỉ tự ký nội bộ. Tắt thì không phát hiện được máy chủ giả mạo; mật khẩu đã lưu sẽ bị xoá.</span>
                </HelpTip>
              </div>
            )}
            <Field label="Tài khoản" hint="Để trống nếu relay không cần đăng nhập">
              <Input value={f.username} onChange={(e) => set({ username: e.target.value })} autoComplete="off" />
            </Field>
            <Field label="Mật khẩu" hint="Mật khẩu được mã hoá và không bao giờ hiển thị lại.">
              <Input
                type="password"
                autoComplete="new-password"
                value={password}
                disabled={clearPassword}
                placeholder={f.has_password ? "•••••• đã lưu — bỏ trống để giữ" : ""}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
            {f.has_password && (
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-primary"
                  checked={clearPassword}
                  onChange={(e) => {
                    setClearPassword(e.target.checked);
                    if (e.target.checked) setPassword("");
                  }}
                />
                Xoá mật khẩu đã lưu
              </label>
            )}
            <Field label="Địa chỉ gửi (From)" required error={errors.from_address} showError={show("from_address")}>
              <Input type="email" value={f.from_address} onChange={(e) => set({ from_address: e.target.value })} onBlur={() => touch("from_address")} placeholder="infra-ops@congty.local" />
            </Field>
            <Field label="Tên người gửi">
              <Input value={f.from_name} maxLength={120} onChange={(e) => set({ from_name: e.target.value })} placeholder="Infra Ops" />
            </Field>
            <div className="flex flex-wrap gap-2">
              <Button type="submit" variant="primary" loading={save.isPending}>Lưu SMTP</Button>
              <Button loading={check.isPending} onClick={() => run(check)}>Kiểm tra kết nối</Button>
            </div>
          </form>
          <div aria-live="polite" className="mt-4">
            {result && (
              <div className="space-y-3 border-t border-line pt-3" role="status">
                <p className="text-sm font-medium">
                  {result.ok ? "Kết nối thành công" : "Kiểm tra thất bại"}
                  <span className="font-normal text-muted"> · {result.elapsed_ms} ms</span>
                </p>
                <ol className="space-y-2">
                  {result.steps.map((s, i) => (
                    <li key={`${s.key}-${i}`} className="flex gap-2.5">
                      <StatusIcon status={STEP[s.status] ?? "pending"} label={STEP_LABEL[s.status]} />
                      <div className="min-w-0 flex-1">
                        <p className="font-medium">{s.label}</p>
                        {s.detail && <p className="text-sm break-words text-muted">{s.detail}</p>}
                        {s.hint && <p className="mt-1 rounded-xs bg-surface-2 px-2 py-1 text-sm"><span className="font-medium">Cách khắc phục: </span>{s.hint}</p>}
                      </div>
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </div>
        </Panel>
        <Panel title="Gửi thư thử tới">
          <form
            className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end"
            onSubmit={(e) => {
              e.preventDefault();
              if (f.configured && toOk) test.mutate();
            }}
          >
            <Field label="Địa chỉ nhận" hint="Gửi bằng cấu hình đã lưu, không phải giá trị đang nhập. Lưu trước rồi mới gửi thử.">
              <Input type="email" value={to} onChange={(e) => setTo(e.target.value)} placeholder="ten@congty.local" />
            </Field>
            <Button type="submit" loading={test.isPending} disabled={!f.configured || !toOk}>Gửi thử</Button>
          </form>
          {!f.configured && <p className="mt-2 text-sm text-muted">Lưu cấu hình SMTP trước khi gửi thư thử.</p>}
        </Panel>
      </div>
    </>
  );
}
