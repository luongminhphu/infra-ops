import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CircleCheck, Copy, Download, FileSpreadsheet, Mail, PenLine, Save, Send, TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { ApiError, api, downloadFile, errorMessage } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { formatDateTime, isoDateVn } from "@/core/lib/format";
import { Button, buttonVariants } from "@/core/ui/button";
import { ConfirmDialog } from "@/core/ui/confirm-dialog";
import { EmptyState, ErrorState, LoadingRows, PageHeader, Panel } from "@/core/ui/feedback";
import { Field, Input, Textarea } from "@/core/ui/field";
import { HelpTip } from "@/core/ui/help-tip";
import { cn } from "@/core/lib/cn";
import { DraftStatusBadge, draftsKey, lastSync, periodOptions, useDrafts, type AttendanceDraft } from "./AttendanceGroupsTab";

const BASE = "/api/lifecycle/attendance/drafts";
const VIA: Record<string, string> = { smtp: "SMTP", eml: "Outlook", manual: "đánh dấu tay" };
const ACTION_ERRORS: Record<string, string> = {
  no_recipients: "Nhóm này chưa có người nhận nên chưa gửi được. Thêm người nhận ở Cấu hình module › BioStar › Nhóm chấm công.",
  no_smtp_profile: "Chưa cấu hình SMTP dùng chung nên chưa gửi qua SMTP được. Có thể tải bản nháp .eml và gửi bằng Outlook.",
  already_sending: "Email đang được gửi. Chờ vài giây rồi tải lại trang để xem kết quả; đừng bấm gửi lần nữa.",
  draft_not_sendable: "Bản nháp này không còn ở trạng thái gửi được (đã gửi, đã huỷ hoặc đã được soạn lại). Tải lại trang để xem trạng thái mới.",
  group_deleted: "Nhóm chấm công này đã bị xoá nên không gửi được.",
  sender_no_email: "Tài khoản của bạn chưa có địa chỉ email hợp lệ (cần để người nhận trả lời và để bạn nhận bản CC). Dùng “Tải .eml” để gửi bằng Outlook.",
  draft_not_markable: "Bản nháp này không thể đánh dấu đã gửi ở trạng thái hiện tại. Tải lại trang để xem trạng thái mới.",
};

export function AttendanceMailPage() {
  const [params, setParams] = useSearchParams();
  const period = params.get("period") ?? periodOptions(isoDateVn())[0]!.value;
  const q = useDrafts(period);
  const items = q.data ?? [];
  const current = items.find((d) => d.group_id === params.get("group")) ?? items.find((d) => d.id) ?? items[0];
  return (
    <>
      <PageHeader
        title="Email báo cáo chấm công"
        description={`Kỳ ${period}. App chỉ soạn nháp: bạn xem lại rồi tự gửi.`}
        actions={
          <Link className={buttonVariants({})} to={`/lifecycle/attendance?tab=groups&period=${encodeURIComponent(period)}`}>
            <ArrowLeft className="size-4" aria-hidden="true" />Về báo cáo theo nhóm
          </Link>
        }
      />
      {q.isLoading ? (
        <LoadingRows rows={4} />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState icon={Mail} title="Chưa có nhóm chấm công">Tạo nhóm ở Cấu hình module › BioStar › Nhóm chấm công.</EmptyState>
      ) : (
        <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[minmax(0,18rem)_minmax(0,1fr)] [&>*]:min-w-0">
          <nav aria-label="Nhóm của kỳ" className="rounded-md border border-line bg-surface shadow-card">
            <ul className="divide-y divide-line">
              {items.map((d) => (
                <li key={d.group_id}>
                  <button
                    type="button"
                    aria-current={d.group_id === current?.group_id || undefined}
                    onClick={() => setParams((p) => { const n = new URLSearchParams(p); n.set("group", d.group_id); return n; }, { replace: true })}
                    className={cn("flex w-full cursor-pointer flex-col items-start gap-1 px-3 py-2.5 text-left hover:bg-surface-2", d.group_id === current?.group_id && "bg-primary-soft")}
                  >
                    <span className="font-medium">{d.group_name}</span>
                    <DraftStatusBadge d={d} />
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          {current && <DraftForm key={`${current.id ?? current.group_id}-${current.status}-${current.created_at}-${current.updated_at}`} draft={current} period={period} />}
        </div>
      )}
    </>
  );
}

function DraftForm({ draft: d, period }: { draft: AttendanceDraft; period: string }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [actionError, setActionError] = useState<{ code: string; message: string } | null>(null);
  const [subject, setSubject] = useState(d.subject ?? "");
  const [body, setBody] = useState(d.body ?? "");
  const [touched, setTouched] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [confirmMark, setConfirmMark] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const done = (item: AttendanceDraft) => qc.setQueryData<AttendanceDraft[]>(draftsKey(period), (old) => old?.map((x) => (x.group_id === item.group_id ? item : x)));
  const fail = (e: unknown) => toast.error(errorMessage(e));
  const failAction = (e: unknown) => {
    const code = e instanceof ApiError ? e.code : "";
    if (ACTION_ERRORS[code]) setActionError({ code, message: ACTION_ERRORS[code]! });
    else fail(e);
    void qc.invalidateQueries({ queryKey: draftsKey(period) }); // the state may have changed under us
  };

  const readOnly = d.status === "sent" || d.status === "sending" || d.status === "cancelled" || !d.id;
  const dirty = subject !== (d.subject ?? "") || body !== (d.body ?? "");
  const subjectError = subject.trim() ? "" : "Nhập tiêu đề email.";
  const bodyError = body.trim() ? "" : "Nhập nội dung email.";
  const to = d.to ?? [];
  const cc = d.cc ?? [];
  const rejected = d.rejected ?? [];
  const MANUAL = ["draft", "failed", "unknown"];
  const sendable = !!d.id && d.has_file && to.length > 0 && !dirty && MANUAL.includes(d.status);
  const resend = d.status === "unknown";
  const fileName = d.filename ?? "";

  const save = useMutation({
    mutationFn: () => api<AttendanceDraft>(`${BASE}/${d.id}`, { method: "PATCH", json: { subject, body } }),
    onSuccess: (r) => { done(r); toast.success("Đã lưu nháp."); },
    onError: fail,
  });
  const send = useMutation({
    mutationFn: () => api<AttendanceDraft>(`${BASE}/${d.id}/send`, { method: "POST", ...(resend ? { json: { confirm_resend: true } } : {}) }),
    onMutate: () => setActionError(null),
    onSuccess: (r) => {
      done(r);
      if (r.status === "sent" && !r.rejected?.length) toast.success("Đã gửi email.");
      else if (r.status === "failed") toast.error("Gửi không thành công – xem kết quả bên dưới.");
      else toast.warning("Cần kiểm tra kết quả gửi bên dưới.");
    },
    onError: failAction,
    onSettled: () => setConfirm(false),
  });
  // Re-read the draft first: the group's recipients or the draft itself may have changed since the page loaded.
  const askSend = async () => {
    await qc.invalidateQueries({ queryKey: draftsKey(period) });
    setConfirm(true);
  };
  const mark = useMutation({
    mutationFn: () => api<AttendanceDraft>(`${BASE}/${d.id}/mark-sent`, { method: "POST" }),
    onMutate: () => setActionError(null),
    onSuccess: (r) => { done(r); toast.success("Đã đánh dấu đã gửi."); },
    onError: failAction,
    onSettled: () => setConfirmMark(false),
  });
  const cancel = useMutation({
    mutationFn: () => api<unknown>(`${BASE}/${d.id}/cancel`, { method: "POST" }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: draftsKey(period) }); toast.success("Đã huỷ bản nháp."); },
    onError: fail,
    onSettled: () => setConfirmCancel(false),
  });
  const eml = useMutation({
    mutationFn: () => downloadFile(`${BASE}/${d.id}/eml`, {}, "cham-cong.eml"),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: draftsKey(period) }); toast.success("Đã tải bản nháp .eml – mở bằng Outlook trên Windows."); },
    onError: fail,
  });
  const compose = useMutation({
    mutationFn: () => api<AttendanceDraft[]>(`${BASE}/compose`, { method: "POST", json: { period, group_ids: [d.group_id] } }),
    onSuccess: (r) => { qc.setQueryData(draftsKey(period), r); toast.success("Đã soạn nháp."); },
    onError: fail,
  });
  const copy = () =>
    navigator.clipboard.writeText(body).then(() => toast.success("Đã sao chép nội dung."), () => toast.error("Không sao chép được – hãy chọn và sao chép thủ công."));

  if (!d.id)
    return (
      <Panel title={d.group_name}>
        <div className="grid justify-items-start gap-3 text-sm">
          <p>Nhóm này chưa có bản nháp cho kỳ {period}.</p>
          <Button variant="primary" onClick={() => compose.mutate()} loading={compose.isPending}>
            {!compose.isPending && <PenLine className="size-4" aria-hidden="true" />}Soạn email
          </Button>
        </div>
      </Panel>
    );

  const sentAt = d.sent_at ? formatDateTime(d.sent_at) : "";
  const synced = lastSync([d]);
  return (
    <Panel
      title={<span className="flex flex-wrap items-center gap-2">{d.group_name} <DraftStatusBadge d={d} /></span>}
      actions={
        <HelpTip title="Gửi email thế nào">
          <span className="block">“Gửi qua SMTP” gửi ngay từ máy chủ, kèm file Excel. Nếu muốn gửi bằng Outlook, tải bản nháp .eml (mở bằng Outlook trên Windows) hoặc dùng “Sao chép nội dung” rồi đính kèm file Excel tải về.</span>
          <span className="block">Người nhận chỉ đặt ở Cấu hình module, không sửa ở đây.</span>
        </HelpTip>
      }
    >
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          setTouched(true);
          if (!readOnly && dirty && !subjectError && !bodyError) save.mutate();
        }}
      >
        {d.status === "sent" && (
          <p role="status" className="flex items-center gap-2 rounded-md border border-line bg-done-soft px-3 py-2 text-sm">
            <CircleCheck className="size-4 shrink-0 text-done" aria-hidden="true" />
            Đã gửi {sentAt}{d.sent_by_name ?? d.sent_by ? ` bởi ${d.sent_by_name ?? d.sent_by}` : ""}{d.sent_via ? ` qua ${VIA[d.sent_via] ?? d.sent_via}` : ""}.
          </p>
        )}
        {d.status === "unknown" && (
          <div role="alert" className="rounded-md border border-waiting bg-waiting-soft px-3 py-2 text-sm">
            <p className="font-medium">Không rõ email đã gửi chưa.</p>
            <p className="text-pretty">{d.status_detail || "Kiểm bản CC trong Hộp thư đến của bạn (hoặc hỏi người nhận) rồi bấm “Đánh dấu đã gửi”; chỉ gửi lại khi chắc chắn chưa nhận."}</p>
          </div>
        )}
        {(d.status === "failed" || d.status === "error") && (
          <p role="alert" className="rounded-md border border-failed bg-failed-soft px-3 py-2 text-sm text-pretty">
            {d.status === "error" ? "Soạn bản nháp bị lỗi" : "Gửi không thành công"}{d.status_detail ? `: ${d.status_detail}` : "."}
          </p>
        )}
        {rejected.length > 0 && (
          <div role="alert" className="rounded-md border border-waiting bg-waiting-soft px-3 py-2 text-sm">
            <p className="font-medium">{d.status === "sent" && d.status_detail ? `${d.status_detail} ` : ""}Máy chủ từ chối:</p>
            <ul className="list-disc pl-5">{rejected.map((r) => <li key={r}>{r}</li>)}</ul>
          </div>
        )}
        {actionError && (
          <div role="alert" className="flex items-start gap-2 rounded-md border border-failed bg-failed-soft px-3 py-2 text-sm">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <p className="text-pretty">
              {actionError.message}
              {actionError.code === "no_recipients" && can("lifecycle.settings.manage") && (
                <> <Link to="/lifecycle/settings?tab=biostar" className="font-medium text-primary underline">Cấu hình</Link></>
              )}
              {actionError.code === "no_smtp_profile" && can("core.connections.manage") && (
                <> <Link to="/settings/smtp" className="font-medium text-primary underline">Mở Cấu hình SMTP</Link></>
              )}
            </p>
          </div>
        )}
        {d.warnings.length > 0 && (
          <div className="rounded-md border border-waiting bg-waiting-soft px-3 py-2 text-sm">
            <p className="flex items-center gap-1 font-medium"><TriangleAlert className="size-4" aria-hidden="true" />Cảnh báo của bản nháp</p>
            <ul className="list-disc pl-5">{d.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
          </div>
        )}

        <Field label="Gửi tới" hint="Người nhận đặt ở Cấu hình module › BioStar › Nhóm chấm công.">
          <Input readOnly value={to.join(", ")} placeholder="Chưa có người nhận" />
        </Field>
        <Field label="CC">
          <Input readOnly value={cc.join(", ")} placeholder="Không có" />
        </Field>
        <Field label="Tiêu đề" required error={subjectError} showError={touched}>
          <Input value={subject} readOnly={readOnly} onChange={(e) => setSubject(e.target.value)} onBlur={() => setTouched(true)} />
        </Field>
        <Field label="Nội dung" error={bodyError} showError={touched} hint={dirty ? "Có thay đổi chưa lưu – lưu nháp trước khi gửi." : undefined}>
          <Textarea rows={10} value={body} readOnly={readOnly} onChange={(e) => setBody(e.target.value)} onBlur={() => setTouched(true)} />
        </Field>

        <section className="grid gap-1 rounded-md border border-line bg-surface-2 px-3 py-2 text-sm" aria-label="Đính kèm">
          <b className="font-semibold">Đính kèm</b>
          {d.has_file ? (
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <FileSpreadsheet className="size-4 text-muted" aria-hidden="true" />
              <span>{fileName}</span>
              <span className="text-muted">Dữ liệu lúc {formatDateTime(synced ?? d.created_at)}</span>
              <a className={buttonVariants({ size: "sm" })} href={`${BASE}/${d.id}/file`} download>
                <Download className="size-4" aria-hidden="true" />Tải về
              </a>
            </span>
          ) : (
            <span className="text-muted">Chưa có file đính kèm.</span>
          )}
        </section>

        <div className="flex flex-wrap items-center gap-2">
          {!readOnly && (
            <Button type="submit" variant="primary" loading={save.isPending} disabled={!dirty}>
              {!save.isPending && <Save className="size-4" aria-hidden="true" />}Lưu nháp{dirty && " •"}
            </Button>
          )}
          <Button onClick={() => void copy()}><Copy className="size-4" aria-hidden="true" />Sao chép nội dung</Button>
          {d.status !== "sent" && d.status !== "cancelled" && (
            <Button onClick={() => eml.mutate()} loading={eml.isPending} disabled={d.status === "sending" || dirty}>
              {!eml.isPending && <Download className="size-4" aria-hidden="true" />}Tải bản nháp .eml
            </Button>
          )}
          {d.status !== "sent" && d.status !== "cancelled" && (
            <Button onClick={() => void askSend()} disabled={!sendable || send.isPending} loading={send.isPending}>
              {!send.isPending && <Send className="size-4" aria-hidden="true" />}{resend ? "Gửi lại qua SMTP" : "Gửi qua SMTP"}
            </Button>
          )}
          {(d.downloaded_at || d.status === "unknown") && MANUAL.includes(d.status) && (
            <Button onClick={() => setConfirmMark(true)} loading={mark.isPending}>Đánh dấu đã gửi</Button>
          )}
          {(d.status === "draft" || d.status === "failed") && (
            <Button variant="ghost" onClick={() => setConfirmCancel(true)}>Huỷ bản nháp</Button>
          )}
        </div>
        {d.status !== "sent" && d.status !== "cancelled" && (
          <p className="text-xs text-muted">File .eml mở dạng bản nháp trong Outlook trên Windows; bạn bấm Gửi trong Outlook.</p>
        )}
        {d.downloaded_at && d.status !== "sent" && <p className="text-sm text-muted">Đã tải .eml lúc {formatDateTime(d.downloaded_at)}. Sau khi gửi bằng Outlook, bấm “Đánh dấu đã gửi”.</p>}
      </form>
      <ConfirmDialog open={confirm} onClose={() => setConfirm(false)} onConfirm={() => send.mutate()} title={resend ? "Gửi lại email qua SMTP?" : "Gửi email qua SMTP?"} confirmLabel={resend ? "Gửi lại" : "Gửi"} confirmVariant="primary">
        {resend && <span className="block font-medium">Chỉ gửi lại khi chắc chắn chưa ai nhận – nếu không người nhận sẽ nhận hai email.</span>}
        Gửi tới {to.length} người nhận{cc.length ? ` (CC ${cc.length})` : ""}{fileName ? `, kèm file ${fileName}` : ""}. Bạn cũng được CC một bản. Email đã gửi không thu hồi được.
      </ConfirmDialog>
      <ConfirmDialog open={confirmMark} onClose={() => setConfirmMark(false)} onConfirm={() => mark.mutate()} title="Đánh dấu đã gửi?" confirmLabel="Đánh dấu đã gửi" confirmVariant="primary">
        Chỉ đánh dấu khi bạn chắc chắn email đã được gửi (ví dụ bằng Outlook). Nhóm này sẽ chuyển sang “Đã gửi” và không gửi lại được từ app.
      </ConfirmDialog>
      <ConfirmDialog open={confirmCancel} onClose={() => setConfirmCancel(false)} onConfirm={() => cancel.mutate()} title="Huỷ bản nháp?" confirmLabel="Huỷ bản nháp">
        Bản nháp của nhóm {d.group_name} sẽ bị huỷ; bạn có thể soạn lại sau.
      </ConfirmDialog>
    </Panel>
  );
}
