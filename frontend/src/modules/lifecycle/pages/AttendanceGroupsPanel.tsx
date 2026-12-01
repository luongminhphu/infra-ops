import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CircleAlert, Pencil, Plus, Trash2, X } from "lucide-react";
import { ApiError, api, errorMessage } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { formatDateTime } from "@/core/lib/format";
import { Button } from "@/core/ui/button";
import { ConfirmDialog } from "@/core/ui/confirm-dialog";
import { Dialog } from "@/core/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "@/core/ui/field";
import { Panel } from "@/core/ui/feedback";
import { HelpTip } from "@/core/ui/help-tip";
import { BioStarGroupTree, resolveSelector, type TreeNode } from "./BioStarGroupTree";

interface Group { id?: string; name: string; biostar_groups: string[]; to: string[]; cc: string[] }
interface BioGroups { items: { name: string; users: number | null }[]; errors: string[]; tree?: TreeNode[]; tree_missing?: boolean }
interface AttendanceSettings { groups: Group[]; smtp_profile_id: string | null; mail_subject: string; mail_body: string; auto_draft: boolean }
interface GroupInfo { id: string; name: string; too_large: boolean; members: unknown[]; collisions: unknown[]; missing?: string[] }
interface Overlap { kind: string; node_path: string; group: string; other_group: string }
interface GroupsResponse {
  synced_at: string | null; error: string | null; groups: GroupInfo[]; tree_missing?: boolean; tree_error?: string | null; unmatched_users?: number; overlaps?: Overlap[];
  unassigned: { count: number; groups: Record<string, number>; excluded?: number };
}

const SETTINGS = ["lifecycle", "attendance-settings"];
// Same rule as the backend (attendance_groups.EMAIL): no whitespace, comma, semicolon.
const EMAIL = /^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$/;
const VARIABLES = ["nhom", "ky", "tu_ngay", "den_ngay", "so_nguoi", "nhom_biostar", "thieu_du_lieu"];
const lines = (text: string) => text.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
const emailError = (text: string) => {
  const bad = lines(text).filter((x) => !EMAIL.test(x) || x.length > 254);
  return bad.length ? `Địa chỉ email không hợp lệ: ${bad.slice(0, 3).join(", ")}` : "";
};

const mailOf = (s: AttendanceSettings) => ({ smtp_profile_id: s.smtp_profile_id, mail_subject: s.mail_subject, mail_body: s.mail_body, auto_draft: s.auto_draft });

/** Server validation details as { field: message } for a group; the rest goes to `general`. */
function serverFields(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError)) return { general: errorMessage(error) };
  const out: Record<string, string> = {};
  const details = Array.isArray(error.details) ? (error.details as { loc: (string | number)[]; msg: string }[]) : [];
  for (const d of details) {
    const key = ["name", "to", "cc", "biostar_groups"].find((k) => d.loc.includes(k)) ?? "general";
    out[key] = out[key] ? `${out[key]}; ${d.msg}` : d.msg;
  }
  if (!details.length) out.general = error.message;
  return out;
}

export function AttendanceGroupsPanel({ smtpProfiles }: { smtpProfiles: { id: string; name: string }[] }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const allowed = can("lifecycle.settings.manage");
  const settings = useQuery({ queryKey: SETTINGS, queryFn: () => api<AttendanceSettings>("/api/lifecycle/attendance/settings"), enabled: allowed });
  const info = useQuery({ queryKey: ["lifecycle", "attendance-groups"], queryFn: () => api<GroupsResponse>("/api/lifecycle/attendance/groups"), enabled: allowed, retry: false });
  const bio = useQuery({
    queryKey: ["lifecycle", "biostar-user-groups"],
    queryFn: () => api<BioGroups>("/api/lifecycle/biostar/user-groups"),
    staleTime: 60_000,
    enabled: allowed,
  });
  const [editing, setEditing] = useState<Group | "new" | null>(null);
  const [deleting, setDeleting] = useState<Group | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [mail, setMail] = useState<Pick<AttendanceSettings, "smtp_profile_id" | "mail_subject" | "mail_body" | "auto_draft"> | null>(null);
  const saved = settings.data;
  // The e-mail fields being edited survive a group save / delete: only an untouched form follows the server.
  const baseline = useRef<string | null>(null);
  useEffect(() => {
    if (!saved) return;
    const fresh = mailOf(saved);
    setMail((m) => (m === null || JSON.stringify(m) === baseline.current ? fresh : m));
    baseline.current = JSON.stringify(fresh);
  }, [saved]);
  const mailDirty = !!mail && !!saved && JSON.stringify(mail) !== JSON.stringify(mailOf(saved));

  // Build the payload from the settings as they are on the server right now (not the cached copy), changing only
  // what this panel edits; `known_group_ids` lets the server refuse if a group appeared in between (409).
  const put = useMutation({
    mutationFn: async (change: (fresh: AttendanceSettings) => AttendanceSettings) => {
      const fresh = await api<AttendanceSettings>("/api/lifecycle/attendance/settings");
      return api<AttendanceSettings>("/api/lifecycle/attendance/settings", {
        method: "PUT",
        json: { ...change(fresh), known_group_ids: fresh.groups.map((g) => g.id) },
      });
    },
    onSuccess: async () => {
      toast.success("Đã lưu cấu hình nhóm chấm công.");
      setEditing(null);
      setDeleting(null);
      setFieldErrors({});
      await qc.invalidateQueries({ queryKey: SETTINGS });
      await qc.invalidateQueries({ queryKey: ["lifecycle", "attendance-groups"] });
    },
    onError: (e) => {
      const f = serverFields(e);
      setFieldErrors(f);
      if (!editing) toast.error(f.general ?? Object.values(f).join("; "));
    },
  });

  if (!allowed) return null;
  const counts = new Map((info.data?.groups ?? []).map((g) => [g.id, g]));
  const userCount = new Map((bio.data?.items ?? []).map((g) => [g.name, g.users]));
  const groups = saved?.groups ?? [];
  const saveGroups = (change: (fresh: Group[]) => Group[]) => put.mutate((f) => ({ ...f, groups: change(f.groups) }));
  const unassigned = info.data?.unassigned;
  const tree = bio.data?.tree ?? [];
  const treeOk = tree.length > 0 && !bio.data?.tree_missing;
  const overlaps = info.data?.overlaps ?? [];
  const chipLabel = (s: string) => (treeOk ? resolveSelector(tree, s).map((n) => n.path_label).join(", ") : "") || s.replace(/^\/ /, "");

  return (
    <Panel
      className="h-full"
      title={
        <span className="inline-flex items-center gap-1.5">
          Nhóm chấm công
          <HelpTip title="Nhóm chấm công">
            <span className="block">Gom các nhóm BioStar thành nhóm báo cáo. Mỗi kỳ 26 → 25, mỗi nhóm xuất một file Excel và soạn một email. Một nhóm BioStar chỉ thuộc một nhóm chấm công.</span>
            <span className="block">Phần này lưu riêng bằng nút “Lưu nhóm chấm công” / “Lưu email báo cáo”, không đi theo nút “Lưu cấu hình” của trang và không tính vào dấu “có thay đổi chưa lưu”.</span>
          </HelpTip>
        </span>
      }
      actions={<Button size="sm" onClick={() => { setFieldErrors({}); setEditing("new"); }} disabled={!saved}><Plus className="size-4" aria-hidden="true" />Tạo nhóm</Button>}
    >
      {settings.isError && <p role="alert" className="text-sm text-failed">{errorMessage(settings.error)}</p>}
      {saved && groups.length === 0 && <p className="text-sm text-muted">Chưa có nhóm chấm công nào. Bấm “Tạo nhóm” để gom các nhóm BioStar thành nhóm báo cáo.</p>}
      <ul className="space-y-2" aria-label="Nhóm chấm công">
        {groups.map((g) => {
          const c = g.id ? counts.get(g.id) : undefined;
          return (
            <li key={g.id} className="rounded-sm border border-line bg-surface p-3">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="font-medium">{g.name}</p>
                  <p className="text-sm text-muted">{g.biostar_groups.length} nhóm BioStar{c ? ` · ${c.members.length} người` : ""}</p>
                </div>
                <div className="flex shrink-0 gap-1">
                  <Button size="sm" onClick={() => { setFieldErrors({}); setEditing(g); }}><Pencil className="size-4" aria-hidden="true" />Sửa<span className="sr-only"> {g.name}</span></Button>
                  <Button size="sm" variant="ghost" onClick={() => setDeleting(g)}><Trash2 className="size-4" aria-hidden="true" />Xoá<span className="sr-only"> {g.name}</span></Button>
                </div>
              </div>
              <ul className="mt-1.5 flex flex-wrap gap-1.5" aria-label={`Nhóm BioStar của ${g.name}`}>
                {g.biostar_groups.map((b) => c?.missing?.includes(b)
                  ? <li key={b} className="inline-flex h-6 items-center gap-1 rounded-full border border-waiting bg-surface-2 px-2 text-xs text-waiting"><CircleAlert className="size-3.5" aria-hidden="true" />{b.replace(/^\/ /, "")} – không còn trên BioStar</li>
                  : <li key={b} className="inline-flex h-6 items-center rounded-full border border-line-strong bg-surface-2 px-2 text-xs">{chipLabel(b)}</li>)}
              </ul>
              <p className="mt-1.5 text-sm">Gửi tới: {g.to.join(", ") || "chưa có"}{g.cc.length > 0 && <>, CC: {g.cc.join(", ")}</>}</p>
            </li>
          );
        })}
      </ul>
      {overlaps.length > 0 && (
        <div role="status" className="mt-3 text-sm text-waiting">
          <p className="flex items-center gap-1.5"><CircleAlert className="size-4 shrink-0" aria-hidden="true" />Có nhóm BioStar nằm trong nhiều nhóm chấm công</p>
          <ul className="mt-1 list-inside list-disc text-ink">
            {overlaps.map((o, i) => <li key={i}>“{o.node_path.split(" / ").pop()}” ({o.node_path}) thuộc cả “{o.group}” và “{o.other_group}” – tính cho “{o.group}”</li>)}
          </ul>
        </div>
      )}
      {info.data?.tree_missing && <p role="status" className="mt-3 flex items-center gap-1.5 text-sm text-waiting"><CircleAlert className="size-4 shrink-0" aria-hidden="true" />{info.data.tree_error ? `Không đọc được cây nhóm BioStar (${info.data.tree_error}) – nhóm cha chỉ gồm người nằm trực tiếp trong nhóm` : "Cần đồng bộ lại BioStar để có cây nhóm (nhóm cha sẽ gồm cả nhóm con)"}</p>}
      {!!info.data?.unmatched_users && <p role="status" className="mt-3 flex items-center gap-1.5 text-sm text-waiting"><CircleAlert className="size-4 shrink-0" aria-hidden="true" />{info.data.unmatched_users} người không xác định được nhóm (thiếu mã nhóm hoặc tên nhóm trùng)</p>}
      {unassigned && unassigned.count > 0 && (
        <div role="status" className="mt-3 text-sm text-waiting">
          <p className="flex items-center gap-1.5"><CircleAlert className="size-4 shrink-0" aria-hidden="true" />{unassigned.count} người thuộc nhóm BioStar chưa nằm trong nhóm chấm công nào</p>
          <details className="mt-1 text-ink">
            <summary className="cursor-pointer">Xem nhóm BioStar chưa phân nhóm</summary>
            <ul className="mt-1 list-inside list-disc">{Object.entries(unassigned.groups).map(([n, k]) => <li key={n}>{n}: {k}</li>)}</ul>
            {!!unassigned.excluded && <p className="mt-1">trong đó {unassigned.excluded} thuộc nhóm loại trừ khỏi đối soát</p>}
          </details>
        </div>
      )}
      <p className="mt-3 text-xs text-muted">
        {info.data?.synced_at && !info.data.error ? `Thành viên theo đồng bộ BioStar lúc ${formatDateTime(info.data.synced_at)}` : "Thành viên: chưa có dữ liệu đồng bộ BioStar"}
      </p>

      {mail && (
        <details className="mt-4 border-t border-line pt-3">
          <summary className="cursor-pointer text-sm font-medium">Email báo cáo</summary>
          <div className="mt-3 grid gap-3">
            <Field label="Kết nối gửi thư (SMTP)">
              <Select value={mail.smtp_profile_id ?? ""} onChange={(e) => setMail({ ...mail, smtp_profile_id: e.target.value || null })}>
                <option value="">— Chưa chọn —</option>
                {smtpProfiles.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                {mail.smtp_profile_id && !smtpProfiles.some((p) => p.id === mail.smtp_profile_id) && <option value={mail.smtp_profile_id}>(kết nối đã chọn, không có trong danh sách)</option>}
              </Select>
            </Field>
            <Field label="Tiêu đề mẫu"><Input value={mail.mail_subject} onChange={(e) => setMail({ ...mail, mail_subject: e.target.value })} /></Field>
            <Field
              label="Nội dung mẫu"
              hint={<>Biến dùng được: {VARIABLES.map((x) => <code key={x} className="mr-1">{`{{ ${x} }}`}</code>)}</>}
            >
              <Textarea rows={6} value={mail.mail_body} onChange={(e) => setMail({ ...mail, mail_body: e.target.value })} />
            </Field>
            <div className="flex items-start gap-1">
              <Switch label="Tự soạn bản nháp sau 08:00 ngày 26 hằng tháng" checked={mail.auto_draft} onChange={(x) => setMail({ ...mail, auto_draft: x })} />
              <HelpTip title="Tự soạn bản nháp">
                <span className="block">Chỉ soạn bản nháp, không tự gửi. Kỳ báo cáo: 26 tháng trước → 25 tháng này.</span>
                <span className="block">Nếu worker đang tắt vào giờ đó, hệ thống soạn bù khi chạy lại.</span>
              </HelpTip>
            </div>
            {fieldErrors.general && !editing && <p role="alert" className="text-sm text-failed">{fieldErrors.general}</p>}
            <div><Button variant="primary" loading={put.isPending} onClick={() => put.mutate((f) => ({ ...f, ...mail }))}>Lưu email báo cáo{mailDirty && <><span aria-hidden="true"> •</span><span className="sr-only"> (có thay đổi chưa lưu)</span></>}</Button></div>
          </div>
        </details>
      )}

      {editing && saved && (
        <GroupDialog
          key={editing === "new" ? "new" : editing.id}
          group={editing === "new" ? { name: "", biostar_groups: [], to: [], cc: [] } : editing}
          others={groups.filter((g) => g.id !== (editing === "new" ? undefined : editing.id))}
          bioGroups={bio.data?.items ?? []}
          bioLoading={bio.isLoading}
          tree={treeOk ? tree : null}
          userCount={userCount}
          serverErrors={fieldErrors}
          saving={put.isPending}
          onClose={() => setEditing(null)}
          onSave={(g) => saveGroups((all) => (editing === "new" ? [...all, g] : all.map((x) => (x.id === g.id ? g : x))))}
        />
      )}
      <ConfirmDialog open={!!deleting} onClose={() => setDeleting(null)} onConfirm={() => saveGroups((all) => all.filter((g) => g.id !== deleting?.id))} title="Xoá nhóm chấm công" confirmLabel="Xoá nhóm">
        Xoá nhóm “{deleting?.name}”? Bản nháp email chưa gửi của nhóm này sẽ bị huỷ. Các nhóm BioStar trong nhóm sẽ trở thành chưa phân nhóm.
      </ConfirmDialog>
    </Panel>
  );
}

function GroupDialog({ group, others, bioGroups, bioLoading, tree, userCount, serverErrors, saving, onClose, onSave }: {
  group: Group;
  others: Group[];
  bioGroups: { name: string; users: number | null }[];
  bioLoading?: boolean;
  tree: TreeNode[] | null;
  userCount: Map<string, number | null>;
  serverErrors: Record<string, string>;
  saving: boolean;
  onClose: () => void;
  onSave: (g: Group) => void;
}) {
  const [name, setName] = useState(group.name);
  const [chosen, setChosen] = useState(group.biostar_groups);
  const [to, setTo] = useState(group.to.join("\n"));
  const [cc, setCc] = useState(group.cc.join("\n"));
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const touch = (k: string) => setTouched((t) => ({ ...t, [k]: true }));
  const owner = new Map(others.flatMap((g) => g.biostar_groups.map((b) => [b, g.name] as const)));
  const errors = {
    name: name.trim() ? "" : "Nhập tên nhóm.",
    biostar_groups: chosen.length ? "" : "Chọn ít nhất một nhóm BioStar.",
    to: emailError(to),
    cc: emailError(cc),
  };
  const valid = !Object.values(errors).some(Boolean);
  const submit = () => {
    setTouched({ name: true, biostar_groups: true, to: true, cc: true });
    if (valid) onSave({ ...group, name: name.trim(), biostar_groups: chosen, to: lines(to), cc: lines(cc) });
  };
  const err = (k: "name" | "biostar_groups" | "to" | "cc") => errors[k] || serverErrors[k] || "";
  return (
    <Dialog
      open
      onClose={onClose}
      size="lg"
      title={group.id ? `Sửa nhóm “${group.name}”` : "Tạo nhóm chấm công"}
      footer={<><Button onClick={onClose}>Huỷ</Button><Button variant="primary" loading={saving} onClick={submit}>Lưu nhóm chấm công</Button></>}
    >
      <div className="grid gap-4">
        <Field label="Tên nhóm" error={err("name")} showError={!!touched.name || !!serverErrors.name} required>
          <Input value={name} onChange={(e) => setName(e.target.value)} onBlur={() => touch("name")} onKeyDown={(e) => e.key === "Enter" && e.preventDefault()} data-autofocus />
        </Field>
        <fieldset>
          <legend className="mb-1.5 text-sm font-medium">Nhóm BioStar</legend>
          {chosen.length > 0 ? (
            <ul className="mb-2 flex flex-wrap gap-1.5" aria-label="Nhóm BioStar đã chọn">
              {chosen.map((g) => (
                <li key={g} className="inline-flex h-7 items-center gap-1 rounded-full border border-primary bg-primary-soft pl-2.5 pr-1 text-sm text-primary">
                  {(tree ? resolveSelector(tree, g).map((n) => n.path_label).join(", ") : "") || g.replace(/^\/ /, "")}
                  <button type="button" className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full hover:bg-surface" aria-label={`Bỏ nhóm ${g}`} onClick={() => setChosen(chosen.filter((x) => x !== g))}>
                    <X className="size-3.5" aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          ) : <p className="mb-2 text-sm text-muted">Chưa chọn nhóm nào.</p>}
          {tree ? <BioStarGroupTree tree={tree} chosen={chosen} owner={owner} onChange={(c) => { setChosen(c); touch("biostar_groups"); }} /> : <>
          {bioLoading ? <p className="mb-2 text-sm text-muted">Đang tải nhóm BioStar…</p> : <p className="mb-2 flex items-center gap-1 text-sm text-waiting"><CircleAlert className="size-4 shrink-0" aria-hidden="true" />Cần đồng bộ lại BioStar để có cây nhóm (nhóm cha sẽ gồm cả nhóm con)</p>}
          <ul className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto" aria-label="Nhóm BioStar có thể thêm">
            {bioGroups.filter((g) => !chosen.includes(g.name)).map((g) => {
              const taken = owner.get(g.name);
              return (
                <li key={g.name}>
                  <button type="button" disabled={!!taken} onClick={() => { setChosen([...chosen, g.name]); touch("biostar_groups"); }}
                    className="inline-flex min-h-7 cursor-pointer items-center gap-1 rounded-2xl py-0.5 text-left border border-line-strong bg-surface px-2.5 text-sm hover:bg-surface-2 disabled:cursor-not-allowed disabled:bg-surface-2 disabled:text-muted">
                    <Plus className="size-3.5" aria-hidden="true" />
                    <span>
                      {g.name}
                      {g.users != null && <span className="tabular text-muted"> ({userCount.get(g.name)})</span>}
                      {taken && <span> – đã thuộc {taken}</span>}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul></>}
          {(touched.biostar_groups || serverErrors.biostar_groups) && err("biostar_groups") && (
            <p role="alert" className="mt-1 flex items-center gap-1 text-sm text-failed"><CircleAlert className="size-4" aria-hidden="true" />{err("biostar_groups")}</p>
          )}
        </fieldset>
        <Field label="Gửi tới (To)" hint="Mỗi dòng một địa chỉ email." error={err("to")} showError={!!touched.to || !!serverErrors.to}>
          <Textarea rows={3} value={to} onChange={(e) => setTo(e.target.value)} onBlur={() => touch("to")} />
        </Field>
        <Field label="CC" hint="Mỗi dòng một địa chỉ email." error={err("cc")} showError={!!touched.cc || !!serverErrors.cc}>
          <Textarea rows={3} value={cc} onChange={(e) => setCc(e.target.value)} onBlur={() => touch("cc")} />
        </Field>
        {serverErrors.general && <p role="alert" className="rounded-sm bg-failed-soft px-3 py-2 text-sm text-failed">{serverErrors.general}</p>}
      </div>
    </Dialog>
  );
}
