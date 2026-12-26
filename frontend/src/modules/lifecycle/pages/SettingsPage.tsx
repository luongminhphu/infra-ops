import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, errorDetails } from "@/core/api/client";
import { Button } from "@/core/ui/button";
import { ErrorState, LoadingRows, PageHeader, Panel } from "@/core/ui/feedback";
import { Field, Input, Select, Switch, Textarea } from "@/core/ui/field";
import { HelpTip } from "@/core/ui/help-tip";
import { ArrowDown, ArrowUp, CircleAlert, Plus, PowerOff, Trash2, X } from "lucide-react";
import { Tabs } from "@/core/ui/tabs";
import { DateInput } from "@/core/ui/date-input";
import { announce } from "@/core/ui/live-region";
import type { Kind } from "../api";
import { KIND_LABEL } from "../labels";
import { AttendanceGroupsPanel } from "./AttendanceGroupsPanel";
import { AllocationMatrixEditor, TiersEditor, type DeviceTier, type Matrix } from "./AllocationMatrix";

interface Values {
  sdp_profile_id: string | null;
  biostar_profile_id: string | null;
  biostar_sources: BioStarSource[];
  biostar_excluded_groups: string[];
  rtr_requester_name: string;
  rtr_lookback_days: number;
  field_labels: Record<string, string>;
  change_type_map: Record<string, Kind>;
  sdp_user_employee_id_field: string;
  match_assets_by_name: boolean;
  asset_product_types: string[];
  asset_state_in_use: string;
  asset_state_in_store: string;
  asset_state_pending_disposal: string;
  asset_state_disposed: string;
  asset_state_inventory: string;
  asset_state_in_repair: string;
  asset_state_to_be_returned: string;
  asset_fa_code_field: string;
  stock_sites: string[];
  onboard_grace_days: number;
  offboard_grace_days: number;
  snapshot_retention_days: number;
  escalate_unclaimed_days: number;
  escalate_lock_hours: number;
  kpi_lock_target: number;
  kpi_onboard_days: number;
  kpi_onboard_target: number;
  kpi_assets_days: number;
  kpi_assets_target: number;
  reviewer_name: string;
  hr_review_to: string[];
  hr_review_cc: string[];
  auto_create_jobs: boolean;
  sdp_close_status: string;
  sdp_closed_statuses: string[];
  sdp_cancelled_statuses: string[];
  sdp_add_note: boolean;
  biostar_user_group_id: string;
  biostar_access_group_ids: string[];
  biostar_expiry_date: string;
  biostar_offboard_action: "disable" | "delete";
  sdp_attach_path: string;
  sdp_attach_field: string;
  allocation_standard: StandardItem[];
  allocation_matrix: Matrix;
  device_tiers: DeviceTier[];
  allocation_past_days: number;
  microsoft_enabled: boolean;
  dry_run_enabled: boolean;
  exchange_profile_id: string | null;
  ad_profile_id: string | null;
  graph_profile_id: string | null;
  upn_domain: string;
  naming_order: string[];
  ad_base_ou: string;
  ad_default_ou: string;
  ad_ou_map: OuRule[];
  ad_group_base: string;
  transfer_new_labels: Record<string, string[]>;
  transfer_old_labels: Record<string, string[]>;
  ad_ban_ou: string;
  ad_retained_ou: string;
  mailbox_retention_days: number;
  usage_location: string;
  remote_routing_domain: string;
  entra_wait_hours: number;
  mailbox_wait_hours: number;
}

interface OuRule {
  division: string;
  department: string;
  unit: string;
  ou: string;
  groups: string[];
  biostar_access_group_ids: string[];
}

/** Comma / newline separated list; edits stay local until blur so typing separators is not eaten. */
function ListInput({ value, onCommit, separator, ...rest }: { value: string[]; onCommit: (v: string[]) => void; separator: "," | "\n" } & { id?: string; className?: string; "aria-describedby"?: string; "aria-invalid"?: "true" | "false" }) {
  const joined = value.join(separator === "," ? ", " : "\n");
  const [text, setText] = useState(joined);
  useEffect(() => setText(joined), [joined]);
  const props = { ...rest, value: text, onBlur: () => onCommit(text.split(separator).map((x) => x.trim()).filter(Boolean)) };
  // DNs contain commas, so DN lists are one per line.
  return separator === "\n"
    ? <Textarea {...props} rows={2} onChange={(e) => setText(e.target.value)} />
    : <Input {...props} onChange={(e) => setText(e.target.value)} />;
}

// Example for "Nguyễn Thanh Bình"; the order is the order candidates are tried when a name is taken.
const NAMING_LABEL: Record<string, string> = {
  short: "Tên + viết tắt họ đệm (binh.nt)",
  short2: "Tên + viết tắt, thêm số 2 (binh.nt2)",
  given_family: "Tên + họ (binh.nguyen)",
  given_full: "Tên + họ và đệm (binh.nguyenthanh)",
  short3: "Tên + viết tắt, thêm số 3 (binh.nt3)",
};

interface BioStarSource {
  profile_id: string;
}


interface StandardItem {
  label: string;
  bands: string[];
  product_types: string[];
  product_contains: string;
  quantity: number;
  catalog_name: string;
}

interface SettingsResponse {
  values: Values;
  field_titles: Record<string, string>;
  default_labels: Record<string, string>;
  profiles: { id: string; name: string; system_type: string; environment: string; enabled: boolean }[];
}

/** Pick the SDP sites the stock serves, from the sites seen in the latest asset snapshot (none ticked = filter off). */
export function StockSitesPicker({ value, onChange }: { value: string[]; onChange: (sites: string[]) => void }) {
  const seen = useQuery({
    queryKey: ["lifecycle", "stock-sites"],
    queryFn: () => api<{ as_of: string | null; sites: { name: string; count: number }[]; no_site: number }>("/api/lifecycle/settings/stock-sites"),
  });
  if (seen.isLoading) return <LoadingRows rows={2} />;
  if (seen.error) return <ErrorState error={seen.error} onRetry={() => void seen.refetch()} />;
  const sites = seen.data?.sites ?? [];
  // Same folding as the backend (core.text.fold): no accents, đ -> d, lower case, one space between words.
  const norm = (x: string) => x.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d").replace(/Đ/g, "D").toLowerCase().replace(/\s+/g, " ").trim();
  const on = (name: string) => value.some((x) => norm(x) === norm(name));
  const missing = value.filter((x) => !sites.some((s) => norm(s.name) === norm(x))); // ticked earlier, no stock there now
  const toggle = (name: string, checked: boolean) => onChange(checked ? [...value, name] : value.filter((x) => norm(x) !== norm(name)));
  return (
    <fieldset>
      <legend className="mb-1 text-sm font-medium">Site của kho thiết bị</legend>
      {value.length === 0 ? (
        <p className="mb-2 text-sm text-muted">Đang tắt: kho dùng tài sản của mọi site. Chọn site để chỉ gợi ý và cấp tài sản thuộc site đó.</p>
      ) : (
        <p className="mb-2 text-sm text-muted">Đang bật: chỉ tài sản kho thuộc {value.join(", ")}; tài sản ở site khác hoặc chưa có site không được gợi ý, không chọn được.</p>
      )}
      <div className="grid gap-1 sm:grid-cols-2">
        {sites.map((s) => (
          <label key={s.name} className="flex cursor-pointer items-center gap-2 text-sm">
            <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={on(s.name)} onChange={(e) => toggle(s.name, e.target.checked)} />
            {s.name} <span className="text-muted">({s.count} tài sản kho)</span>
          </label>
        ))}
        {missing.map((x) => (
          <label key={x} className="flex cursor-pointer items-center gap-2 text-sm">
            <input type="checkbox" className="size-4 accent-[var(--primary)]" checked onChange={() => toggle(x, false)} />
            {x} <span className="text-muted">(chưa thấy tài sản kho nào)</span>
          </label>
        ))}
      </div>
      {(seen.data?.no_site ?? 0) > 0 && (
        <p className="mt-2 text-sm text-waiting">{seen.data?.no_site} tài sản kho chưa có site – sẽ không được dùng khi bật lọc cho tới khi sửa site trên SDP.</p>
      )}
      {sites.length === 0 && !seen.data?.no_site && <p className="text-sm text-muted">Chưa có dữ liệu tài sản kho. Chạy đồng bộ rồi quay lại chọn site.</p>}
    </fieldset>
  );
}

/** The Job metrics page links to its targets; the panel exists only after the settings load. */
const showIfLinked = (el: HTMLElement | null) => {
  if (el && window.location.hash === `#${el.id}`) el.scrollIntoView({ block: "center" });
};

const list = (text: string) => text.split(",").map((s) => s.trim()).filter(Boolean);

type TabKey = "general" | "sdp" | "biostar" | "microsoft" | "devices" | "documents";

/** Which settings each tab edits; drives the "unsaved changes" dots. Every key of Values appears exactly once. */
const TAB_KEYS: Record<TabKey, (keyof Values)[]> = {
  general: ["sdp_profile_id", "biostar_profile_id", "onboard_grace_days", "offboard_grace_days", "snapshot_retention_days", "auto_create_jobs", "dry_run_enabled",
    "escalate_unclaimed_days", "escalate_lock_hours", "kpi_lock_target", "kpi_onboard_days", "kpi_onboard_target", "kpi_assets_days", "kpi_assets_target"],
  sdp: [
    "rtr_requester_name", "rtr_lookback_days", "field_labels", "transfer_new_labels", "transfer_old_labels", "change_type_map",
    "sdp_user_employee_id_field", "match_assets_by_name", "asset_product_types", "asset_state_in_use", "asset_state_in_store",
    "asset_state_pending_disposal", "asset_state_disposed", "asset_state_inventory", "asset_state_in_repair", "asset_state_to_be_returned",
    "asset_fa_code_field", "sdp_close_status", "sdp_closed_statuses", "sdp_cancelled_statuses", "sdp_add_note", "sdp_attach_path", "sdp_attach_field",
  ],
  biostar: ["biostar_sources", "biostar_excluded_groups", "biostar_user_group_id", "biostar_access_group_ids", "biostar_expiry_date", "biostar_offboard_action"],
  microsoft: [
    "microsoft_enabled", "exchange_profile_id", "ad_profile_id", "graph_profile_id", "upn_domain", "naming_order", "ad_base_ou", "ad_default_ou",
    "ad_ou_map", "ad_group_base", "ad_ban_ou", "ad_retained_ou", "mailbox_retention_days", "usage_location", "remote_routing_domain",
    "entra_wait_hours", "mailbox_wait_hours",
  ],
  devices: ["stock_sites", "allocation_standard", "allocation_matrix", "device_tiers", "allocation_past_days"],
  documents: ["reviewer_name", "hr_review_to", "hr_review_cc"],
};
const TAB_LABEL: Record<TabKey, string> = {
  general: "Chung",
  sdp: "ServiceDesk Plus",
  biostar: "BioStar",
  microsoft: "Microsoft",
  devices: "Thiết bị",
  documents: "Biên bản & email HR",
};
const TAB_ORDER = Object.keys(TAB_LABEL) as TabKey[];

/** One style for every sub-heading inside a panel (HelpTip optional). */
function Sub({ title, help, helpTitle, className = "", children }: { title: string; help?: ReactNode; helpTitle?: string; className?: string; children: ReactNode }) {
  return (
    <section className={`mt-5 first:mt-0 ${className}`}>
      <h3 className="mb-2 flex items-center gap-1 text-base font-semibold">
        {title}
        {help && <HelpTip title={helpTitle ?? title}>{help}</HelpTip>}
      </h3>
      {children}
    </section>
  );
}

export function SettingsPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const q = useQuery({ queryKey: ["lifecycle", "settings"], queryFn: () => api<SettingsResponse>("/api/lifecycle/settings") });
  const types = useQuery({
    queryKey: ["lifecycle", "change-types"],
    queryFn: () => api<{ raw: string; count: number; kind: Kind | null; explicit: Kind | null }[]>("/api/lifecycle/change-types"),
  });
  const [v, setV] = useState<Values | null>(null);
  const [productTypes, setProductTypes] = useState("");
  const [hrTo, setHrTo] = useState("");
  const [hrCc, setHrCc] = useState("");
  const [serverError, setServerError] = useState("");
  const [closedStatuses, setClosedStatuses] = useState("");
  const [cancelledStatuses, setCancelledStatuses] = useState("");
  const [excludedGroups, setExcludedGroups] = useState("");
  const [loadGroups, setLoadGroups] = useState(false);
  const groups = useQuery({
    queryKey: ["lifecycle", "biostar-groups"],
    queryFn: () => api<{ user_groups: { id: string; name: string }[]; access_groups: { id: string; name: string }[] }>("/api/lifecycle/biostar/groups"),
    enabled: loadGroups,
    retry: false,
  });
  const load = (x: Values) => {
    setV(x);
    setProductTypes(x.asset_product_types.join(", "));
    setClosedStatuses(x.sdp_closed_statuses.join(", "));
    setCancelledStatuses(x.sdp_cancelled_statuses.join(", "));
    setExcludedGroups(x.biostar_excluded_groups.join(", "));
    setHrTo(x.hr_review_to.join(", "));
    setHrCc(x.hr_review_cc.join(", "));
  };
  useEffect(() => {
    if (q.data) load(q.data.values);
  }, [q.data]);

  const save = useMutation({
    mutationFn: (values: Values) => api<{ reparsed: number }>("/api/lifecycle/settings", { method: "PUT", json: values }),
    onSuccess: async (r) => {
      await qc.invalidateQueries({ queryKey: ["lifecycle"] });
      setServerError("");
      toast.success(`Đã lưu cấu hình và đọc lại ${r.reparsed} request. Bấm “Đồng bộ ngay” để cập nhật đối soát.`);
    },
    onError: (e) => {
      const msg = errorDetails(e);
      setServerError(msg);
      announce(msg);
    },
  });

  if (q.isLoading || !v) return <>{q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : <LoadingRows rows={8} />}</>;
  const d = q.data!;
  const tab: TabKey = TAB_ORDER.find((k) => k === params.get("tab")) ?? "general";
  const goTab = (k: string) => {
    const next = new URLSearchParams(params);
    if (k === "general") next.delete("tab");
    else next.set("tab", k);
    setParams(next, { replace: true });
  };
  const set = <K extends keyof Values>(key: K, value: Values[K]) => setV((cur) => (cur ? { ...cur, [key]: value } : cur));
  const num = (key: keyof Values) => (e: React.ChangeEvent<HTMLInputElement>) => set(key, Number(e.target.value) as never);
  const finish = (x: Values): Values => ({ ...x, device_tiers: x.device_tiers.filter((t) => t.name.trim()).map((t) => ({ ...t, name: t.name.trim() })) });
  const payload: Values = {
    ...finish(v),
    asset_product_types: list(productTypes),
    sdp_closed_statuses: list(closedStatuses),
    sdp_cancelled_statuses: list(cancelledStatuses),
    biostar_excluded_groups: list(excludedGroups),
    hr_review_to: list(hrTo),
    hr_review_cc: list(hrCc),
  };
  const saved = finish(d.values);
  const dirtyTabs = TAB_ORDER.filter((k) => TAB_KEYS[k].some((key) => JSON.stringify(payload[key]) !== JSON.stringify(saved[key])));
  const dirty = dirtyTabs.length > 0;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(payload);
  };
  const profileOptions = (type: string) => d.profiles.filter((p) => p.system_type === type);
  const profileSelect = (value: string | null, onChange: (id: string | null) => void, type: string) => (
    <Select value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
      <option value="">Tự động</option>
      {profileOptions(type).map((p) => <option key={p.id} value={p.id}>{p.name}{p.enabled ? "" : " (đang tắt)"}</option>)}
    </Select>
  );
  const msProfile = (label: string, key: "exchange_profile_id" | "ad_profile_id" | "graph_profile_id", type: string) => (
    <Field label={label}>{profileSelect(v[key], (id) => set(key, id), type)}</Field>
  );
  const ouRules = v.ad_ou_map;
  const setRule = (i: number, patch: Partial<OuRule>) => set("ad_ou_map", ouRules.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const moveToken = (i: number, to: number) => {
    const next = [...v.naming_order];
    const [t] = next.splice(i, 1);
    next.splice(to, 0, t!);
    set("naming_order", next);
  };
  const unusedTokens = Object.keys(NAMING_LABEL).filter((t) => !v.naming_order.includes(t));
  const transferDeclared = Object.keys(d.field_titles).filter((k) => (v.transfer_new_labels[k]?.length ?? 0) + (v.transfer_old_labels[k]?.length ?? 0) > 0).length;

  const general = (
    <div className="space-y-4">
      <Panel title="Kết nối sử dụng" description="Để trống để dùng kết nối Production đang bật đầu tiên của từng hệ thống.">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="ServiceDesk Plus">{profileSelect(v.sdp_profile_id, (id) => set("sdp_profile_id", id), "sdp")}</Field>
          <Field
            label="BioStar"
            hint={
              !v.biostar_profile_id && profileOptions("biostar").length > 1
                ? "Có nhiều kết nối BioStar: nên chọn đích danh hệ thống chính (Job onboard/offboard tạo và khoá user ở đây)."
                : "Hệ thống chính: Job onboard/offboard tạo và khoá user ở đây."
            }
          >
            {profileSelect(v.biostar_profile_id, (id) => set("biostar_profile_id", id), "biostar")}
          </Field>
        </div>
      </Panel>
      <Panel title="Ngưỡng đối soát và lưu trữ">
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Onboard: cho phép trễ (ngày)" hint="Sau ngày hiệu lực bao lâu thì báo thiếu BioStar/tài sản.">
            <Input type="number" min={0} max={60} value={v.onboard_grace_days} onChange={num("onboard_grace_days")} className="w-28" />
          </Field>
          <Field label="Offboard: cho phép trễ (ngày)" hint="Sau ngày nghỉ việc bao lâu thì báo còn quyền/tài sản.">
            <Input type="number" min={0} max={60} value={v.offboard_grace_days} onChange={num("offboard_grace_days")} className="w-28" />
          </Field>
          <Field label="Giữ kết quả đối soát (ngày)" hint="Dữ liệu thô của SDP/BioStar chỉ giữ cho vài lần đồng bộ gần nhất.">
            <Input type="number" min={7} max={730} value={v.snapshot_retention_days} onChange={num("snapshot_retention_days")} className="w-28" />
          </Field>
        </div>
      </Panel>
      <div id="metric-targets" ref={showIfLinked}>
      <Panel title="Báo việc trễ và mục tiêu chỉ số" description="Sửa theo quy định và quy trình của công ty. Khi đổi, trang Chỉ số Job tính lại cả các kỳ trước theo số mới.">
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Offboard chưa ai nhận: báo trước (ngày)" hint="Nhắc Supervisor trên hàng đợi Việc tiếp theo.">
            <Input type="number" min={0} max={30} value={v.escalate_unclaimed_days} onChange={num("escalate_unclaimed_days")} className="w-28" />
          </Field>
          <Field label="Quá giờ khoá: gửi email sau (giờ)" hint="Gửi email cho Manager; cũng là hạn tính khoá đúng giờ.">
            <Input type="number" min={1} max={72} value={v.escalate_lock_hours} onChange={num("escalate_lock_hours")} className="w-28" />
          </Field>
          <Field label="Mục tiêu khoá đúng giờ (%)">
            <Input type="number" min={0} max={100} value={v.kpi_lock_target} onChange={num("kpi_lock_target")} className="w-28" />
          </Field>
          <Field label="Onboard: xong trước ngày vào (ngày)" hint="0 là xong trước 00:00 của ngày vào.">
            <Input type="number" min={0} max={30} value={v.kpi_onboard_days} onChange={num("kpi_onboard_days")} className="w-28" />
          </Field>
          <Field label="Mục tiêu Onboard sẵn sàng (%)">
            <Input type="number" min={0} max={100} value={v.kpi_onboard_target} onChange={num("kpi_onboard_target")} className="w-28" />
          </Field>
          <Field label="Hạn trả đủ tài sản (ngày)" hint="Ngày lịch, kể từ ngày làm cuối.">
            <Input type="number" min={0} max={90} value={v.kpi_assets_days} onChange={num("kpi_assets_days")} className="w-28" />
          </Field>
          <Field label="Mục tiêu trả đủ tài sản (%)">
            <Input type="number" min={0} max={100} value={v.kpi_assets_target} onChange={num("kpi_assets_target")} className="w-28" />
          </Field>
        </div>
      </Panel>
      </div>
      <Panel title="Job onboard / offboard" description="Các bước ghi dữ liệu dùng credential Write của từng kết nối.">
        <div className="space-y-4">
          <Switch label="Tự tạo Job nháp sau mỗi lần đồng bộ" description="Mỗi request Nhân viên mới / Nghỉ việc có một Job nháp. Job nháp không thay đổi gì trên SDP hay BioStar." checked={v.auto_create_jobs} onChange={(x) => set("auto_create_jobs", x)} />
          <div className="flex items-center gap-1">
            <Switch label="Cho phép chạy thử" description="Manager / Supervisor chạy thử Job trên dữ liệu thật mà không ghi gì ra hệ thống." checked={v.dry_run_enabled} onChange={(x) => set("dry_run_enabled", x)} />
            <HelpTip title="Chạy thử">
              <span className="block">Chỉ bật sau khi mọi máy chủ (api, worker) đã cập nhật phiên bản có chạy thử. Trước khi hạ phiên bản: tắt, rồi huỷ hết lần chạy thử.</span>
            </HelpTip>
          </div>
        </div>
      </Panel>
    </div>
  );

  const sdp = (
    <div className="space-y-4">
      <Panel title="Request RTR trên ServiceDesk Plus">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Tên người yêu cầu (requester)" hint="Request do hệ thống RTR tạo có requester này.">
            <Input value={v.rtr_requester_name} onChange={(e) => set("rtr_requester_name", e.target.value)} />
          </Field>
          <Field label="Đọc request trong (ngày)" hint="Từ 7 đến 1095 ngày gần nhất.">
            <Input type="number" min={7} max={1095} value={v.rtr_lookback_days} onChange={num("rtr_lookback_days")} className="w-32" />
          </Field>
        </div>
        <Sub title="Nhãn trong nội dung request" className="mt-5">
          <p className="mb-3 text-sm text-muted">Nội dung request có dạng “Nhãn: giá trị”. Đổi nhãn khi mẫu RTR thay đổi, không cần sửa code.</p>
          <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
            {Object.entries(d.field_titles).map(([key, title]) => (
              <Field key={key} label={title}>
                <Input value={v.field_labels[key] ?? d.default_labels[key] ?? ""} onChange={(e) => set("field_labels", { ...v.field_labels, [key]: e.target.value })} />
              </Field>
            ))}
          </div>
        </Sub>
        <Sub
          title="Nhãn riêng cho request Thuyên chuyển"
          helpTitle="Nhãn thuyên chuyển"
          help={<span className="block">Request thuyên chuyển có thể ghi giá trị mới và cũ dưới các nhãn khác nhau (vd. “Phòng ban mới”, “Phòng ban cũ”). Mỗi ô nhận nhiều nhãn, phân cách bằng dấu phẩy; để trống = dùng nhãn thường.</span>}
        >
          <details className="rounded-sm border border-line">
            <summary className="cursor-pointer px-3 py-2 text-sm font-medium">Nhãn riêng cho Thuyên chuyển ({transferDeclared} đã khai)</summary>
            <div className="overflow-x-auto border-t border-line" tabIndex={0} role="region" aria-label="Bảng nhãn thuyên chuyển, cuộn ngang khi hẹp">
              <table className="w-full text-left text-sm">
                <caption className="sr-only">Nhãn riêng cho request Thuyên chuyển</caption>
                <thead className="text-muted">
                  <tr>
                    <th scope="col" className="px-3 py-1.5 font-semibold">Trường</th>
                    <th scope="col" className="px-2 py-1.5 font-semibold">Nhãn giá trị mới</th>
                    <th scope="col" className="px-2 py-1.5 font-semibold">Nhãn giá trị cũ</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(d.field_titles).map(([key, title]) => (
                    <tr key={key} className="border-t border-line align-top">
                      <th scope="row" className="px-3 py-1.5 font-medium">{title}</th>
                      <td className="min-w-48 px-2 py-1.5">
                        <ListInput aria-label={`${title} – nhãn giá trị mới`} value={v.transfer_new_labels[key] ?? []} separator="," onCommit={(x) => set("transfer_new_labels", { ...v.transfer_new_labels, [key]: x })} />
                      </td>
                      <td className="min-w-48 px-2 py-1.5">
                        <ListInput aria-label={`${title} – nhãn giá trị cũ`} value={v.transfer_old_labels[key] ?? []} separator="," onCommit={(x) => set("transfer_old_labels", { ...v.transfer_old_labels, [key]: x })} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </Sub>
      </Panel>

      <Panel title="Loại biến động" description="Gán mỗi giá trị “Loại biến động” xuất hiện trong request với cách infra-ops xử lý.">
        {types.data && types.data.length > 0 ? (
          <table className="w-full text-left">
            <caption className="sr-only">Mapping loại biến động</caption>
            <thead className="text-sm text-muted">
              <tr>
                <th scope="col" className="py-1.5 font-semibold">Giá trị trong request</th>
                <th scope="col" className="py-1.5 text-right font-semibold">Số request</th>
                <th scope="col" className="py-1.5 pl-6 font-semibold">Xử lý là</th>
              </tr>
            </thead>
            <tbody>
              {types.data.map((t) => {
                const current = v.change_type_map[t.raw] ?? "";
                return (
                  <tr key={t.raw} className="border-t border-line">
                    <td className="py-1.5">{t.raw}</td>
                    <td className="py-1.5 text-right tabular">{t.count}</td>
                    <td className="py-1.5 pl-6">
                      <Select
                        aria-label={`Xử lý “${t.raw}” là`}
                        value={current}
                        onChange={(e) => {
                          const map = { ...v.change_type_map };
                          if (e.target.value) map[t.raw] = e.target.value as Kind;
                          else delete map[t.raw];
                          set("change_type_map", map);
                        }}
                        className="max-w-72"
                      >
                        <option value="">{t.kind && !t.explicit ? `Tự nhận diện: ${KIND_LABEL[t.kind]}` : "Chưa gán"}</option>
                        {Object.entries(KIND_LABEL).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
                      </Select>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : (
          <p className="text-sm text-muted">Chưa có giá trị nào. Danh sách xuất hiện sau lần đồng bộ đầu tiên.</p>
        )}
      </Panel>

      <Panel title="User và tài sản trên ServiceDesk Plus">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Trường Mã NV của user SDP" hint="Tên trường trong API, ví dụ employee_id hoặc udf_fields.udf_char1.">
            <Input value={v.sdp_user_employee_id_field} onChange={(e) => set("sdp_user_employee_id_field", e.target.value)} className="font-mono" />
          </Field>
          <Field label="Loại tài sản cần đối soát" hint="Tên product type trên SDP, cách nhau bằng dấu phẩy. Để trống để lấy tất cả.">
            <Input value={productTypes} onChange={(e) => setProductTypes(e.target.value)} />
          </Field>
          <Field label="Trạng thái “đang sử dụng”">
            <Input value={v.asset_state_in_use} onChange={(e) => set("asset_state_in_use", e.target.value)} />
          </Field>
          <Field label="Trạng thái “trong kho”">
            <Input value={v.asset_state_in_store} onChange={(e) => set("asset_state_in_store", e.target.value)} />
          </Field>
          <Field label="Trạng thái “chờ thanh lý”" hint="Tên trạng thái trên SDP cho máy chờ thanh lý, thường là Expired.">
            <Input value={v.asset_state_pending_disposal} onChange={(e) => set("asset_state_pending_disposal", e.target.value)} />
          </Field>
          <Field label="Trạng thái “đã thanh lý”" hint="Thường là Disposed trên SDP.">
            <Input value={v.asset_state_disposed} onChange={(e) => set("asset_state_disposed", e.target.value)} />
          </Field>
          <Field label="Trạng thái “mới nhập – chưa kiểm”" hint="Thường là Inventory. Hiện ở Kho thiết bị nhưng không được gợi ý cấp cho tới khi chuyển về “trong kho”.">
            <Input value={v.asset_state_inventory} onChange={(e) => set("asset_state_inventory", e.target.value)} />
          </Field>
          <Field label="Trạng thái “đang sửa / bảo hành”" hint="Thường là In Repair. Không được gợi ý cấp; đang gán người thì đối soát không báo lệch.">
            <Input value={v.asset_state_in_repair} onChange={(e) => set("asset_state_in_repair", e.target.value)} />
          </Field>
          <Field label="Trạng thái “chờ trả lại”" hint="Thường là To Be Returned – nhân viên còn giữ nhưng phải trả; đối soát không báo lệch.">
            <Input value={v.asset_state_to_be_returned} onChange={(e) => set("asset_state_to_be_returned", e.target.value)} />
          </Field>
          <Field label="Trường SDP chứa Mã TSCĐ" hint="Khoá của trường tuỳ chỉnh trên tài sản SDP (vd. udf_char1) – dùng khi Kiểm kê để khớp với sổ Kế toán. Để trống nếu chưa có.">
            <Input value={v.asset_fa_code_field} onChange={(e) => set("asset_fa_code_field", e.target.value.trim())} className="font-mono" />
          </Field>
        </div>
        <div className="mt-4">
          <Switch
            label="Nối tài sản theo họ tên khi user SDP chưa có Mã NV"
            description="Chỉ dùng khi họ tên khớp duy nhất một user. Kết quả được ghi chú “nối theo họ tên”."
            checked={v.match_assets_by_name}
            onChange={(x) => set("match_assets_by_name", x)}
          />
        </div>
      </Panel>

      <Panel title="Đóng request khi xong Job" description="Trạng thái và ghi chú ghi lại trên request SDP khi Job hoàn tất.">
        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Trạng thái request khi đóng Job" hint="Tên trạng thái trên SDP, ví dụ Resolved hoặc Closed.">
              <Input value={v.sdp_close_status} onChange={(e) => set("sdp_close_status", e.target.value)} />
            </Field>
            <Field label="Trạng thái được coi là đã huỷ" hint="Request ở các trạng thái này không còn quyết định loại onboard/offboard khi đối soát. Bỏ một trạng thái nếu đội IT dùng nó để đóng việc đã xử lý.">
              <Input value={cancelledStatuses} onChange={(e) => setCancelledStatuses(e.target.value)} />
            </Field>
          </div>
          <div>
            <div className="mb-1 flex items-center gap-1 text-sm font-medium">
              <label htmlFor="closed-statuses">Trạng thái được coi là đã đóng</label>
              <HelpTip title="Trạng thái đã đóng">
                <span className="block">Luôn được coi là đã đóng: Closed, Resolved, Completed, Đã đóng, Đã xử lý, Đã xong, Hoàn tất, Đã hoàn tất, Hoàn thành, Đã hoàn thành.</span>
                <span className="block">Thêm tên khác đúng như SDP hiển thị, cách nhau dấu phẩy, không phân biệt hoa thường / dấu.</span>
                <span className="block">Request ở các trạng thái này: không tạo Job nháp, Job nháp có sẵn tự huỷ khi đồng bộ, Job đang chạy dừng ở bước kiểm tra request.</span>
              </HelpTip>
            </div>
            <Input id="closed-statuses" value={closedStatuses} onChange={(e) => setClosedStatuses(e.target.value)} />
          </div>
          <Switch label="Thêm ghi chú tóm tắt vào request khi đóng" checked={v.sdp_add_note} onChange={(x) => set("sdp_add_note", x)} />
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Đường dẫn API đính kèm file" hint="{request_id} được thay bằng ID request. Kiểm tra với bản SDP đang dùng.">
              <Input value={v.sdp_attach_path} onChange={(e) => set("sdp_attach_path", e.target.value)} className="font-mono" />
            </Field>
            <Field label="Tên field file">
              <Input value={v.sdp_attach_field} onChange={(e) => set("sdp_attach_field", e.target.value)} className="font-mono" />
            </Field>
          </div>
        </div>
      </Panel>
    </div>
  );

  const biostar = (
    <div className="space-y-4">
      <Panel title="BioStar đọc thêm (chỉ để đối soát)" description="Mã NV so theo 5 số cuối với SDP (vd. 100008 → 000008); Mã NV và họ tên lấy theo SDP.">
        <div className="mb-3 flex items-center gap-1 text-sm text-muted">
          Cách các hệ thống được gộp
          <HelpTip title="BioStar đọc thêm">
            <span className="block">Hệ thống BioStar khác (vd. máy cũ ở văn phòng) được đọc mỗi lần đồng bộ và gộp với hệ thống chính theo Mã NV. Job không ghi vào các hệ thống này.</span>
            <span className="block">Một người có user ở cả hai hệ thống: user đang hoạt động được ưu tiên để không bỏ sót người đã nghỉ còn quyền ra vào.</span>
          </HelpTip>
        </div>
        <ul className="space-y-3">
          {v.biostar_sources.map((src, k) => {
            const upd = (patch: Partial<BioStarSource>) => set("biostar_sources", v.biostar_sources.map((x, j) => (j === k ? { ...x, ...patch } : x)));
            return (
              <li key={k} className="grid items-end gap-3 rounded-sm border border-line p-3 sm:grid-cols-[1fr_auto]">
                <Field label="Kết nối BioStar">
                  <Select value={src.profile_id} onChange={(e) => upd({ profile_id: e.target.value })}>
                    {profileOptions("biostar").map((p) => <option key={p.id} value={p.id}>{p.name}{p.enabled ? "" : " (đang tắt)"}</option>)}
                  </Select>
                </Field>
                <Button size="icon" variant="ghost" aria-label="Bỏ hệ thống BioStar này" onClick={() => set("biostar_sources", v.biostar_sources.filter((_, j) => j !== k))}>
                  <Trash2 className="size-4" aria-hidden="true" />
                </Button>
              </li>
            );
          })}
        </ul>
        <Button
          className="mt-3"
          disabled={profileOptions("biostar").length === 0 || v.biostar_sources.length >= 5}
          onClick={() => {
            const other = profileOptions("biostar").find((p) => p.id !== v.biostar_profile_id) ?? profileOptions("biostar")[0]!;
            set("biostar_sources", [...v.biostar_sources, { profile_id: other.id }]);
          }}
        >
          <Plus className="size-4" aria-hidden="true" />Thêm hệ thống BioStar
        </Button>
      </Panel>

      <div className="grid items-stretch gap-4 xl:grid-cols-2">
        <Panel title="Nhóm loại trừ khỏi đối soát" className="h-full">
          <GroupPicker
            id="excluded-groups"
            label="Nhóm loại trừ khỏi đối soát"
            hint="Người đã nghỉ việc (chuyển sang nhóm nghỉ việc thay vì xoá), nhà cung cấp, khách, nhà thầu…: không đối soát với SDP, không báo “còn hoạt động” hay “không có trên SDP”. Nếu còn request RTR liên quan, người đó vẫn hiện với trạng thái “Nhóm loại trừ”. Tài khoản BioStar trong các nhóm này cũng không tính vào báo cáo chấm công."
            placeholder="0.NGHIVIEC"
            value={excludedGroups}
            onChange={setExcludedGroups}
          />
        </Panel>
        {/* Saved on its own (separate settings key): Enter in its fields must not submit the page form. */}
        <div className="h-full" onKeyDown={(e) => { if (e.key === "Enter" && e.target instanceof HTMLInputElement) e.preventDefault(); }}>
          <AttendanceGroupsPanel />
        </div>
      </div>

      <Panel title="Mặc định cho Job" description="Dùng cho các bước BioStar của Job onboard / offboard.">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={() => setLoadGroups(true)} loading={groups.isFetching}>Tải danh sách nhóm từ BioStar</Button>
          {groups.isError && <span className="text-sm text-failed">{(groups.error as Error).message}</span>}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Nhóm người dùng cho nhân viên mới">
            {groups.data ? (
              <Select value={v.biostar_user_group_id} onChange={(e) => set("biostar_user_group_id", e.target.value)}>
                {groups.data.user_groups.map((g) => <option key={g.id} value={g.id}>{g.name} (ID {g.id})</option>)}
              </Select>
            ) : (
              <Input value={v.biostar_user_group_id} onChange={(e) => set("biostar_user_group_id", e.target.value)} className="font-mono" />
            )}
          </Field>
          <Field label="Hiệu lực user tới ngày">
            <DateInput value={v.biostar_expiry_date} onChange={(x) => x && set("biostar_expiry_date", x)} />
          </Field>
        </div>
        <fieldset className="mt-4">
          <legend className="mb-1 text-sm font-medium">Nhóm quyền ra vào mặc định</legend>
          {groups.data ? (
            <div className="grid gap-1 sm:grid-cols-2">
              {groups.data.access_groups.map((g) => (
                <label key={g.id} className="flex cursor-pointer items-center gap-2 text-sm">
                  <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={v.biostar_access_group_ids.includes(g.id)}
                    onChange={(e) => set("biostar_access_group_ids", e.target.checked ? [...v.biostar_access_group_ids, g.id] : v.biostar_access_group_ids.filter((x) => x !== g.id))} />
                  {g.name} <span className="text-muted">(ID {g.id})</span>
                </label>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted">Đang chọn ID: {v.biostar_access_group_ids.join(", ") || "chưa có"}. Tải danh sách từ BioStar để chọn.</p>
          )}
        </fieldset>
        <Field label="Khi offboard" className="mt-4 max-w-sm">
          <Select value={v.biostar_offboard_action} onChange={(e) => set("biostar_offboard_action", e.target.value as "disable" | "delete")}>
            <option value="disable">Vô hiệu hoá user và gỡ nhóm quyền (giữ lịch sử)</option>
            <option value="delete">Xoá user khỏi BioStar</option>
          </Select>
        </Field>
      </Panel>
    </div>
  );

  const microsoft = (
    <div className="space-y-4">
      <Panel
        title={
          <span className="inline-flex items-center gap-1">
            Tích hợp Microsoft (AD · Exchange · M365)
            <HelpTip title="Tích hợp Microsoft">
              <span className="block">Tắt: các bước AD/mailbox/license trong Job tự bỏ qua. Job nháp tạo trước khi bật vẫn chạy luồng cũ.</span>
            </HelpTip>
          </span>
        }
        description="Tài khoản AD, mailbox Exchange và license Microsoft 365 cho Job onboard / offboard. License và Office tools sửa theo từng cấp bậc trong ma trận ở tab Thiết bị."
      >
        <Switch label="Bật tích hợp Microsoft" checked={v.microsoft_enabled} onChange={(x) => set("microsoft_enabled", x)} />
        {!v.microsoft_enabled && (
          <p className="mt-3 flex items-center gap-2 text-sm text-muted">
            <PowerOff className="size-4 shrink-0" aria-hidden="true" />
            Đang tắt: các bước AD/mailbox/license tự bỏ qua.
          </p>
        )}
      </Panel>
      {v.microsoft_enabled && (
        <>
          <Panel title="Kết nối và tên miền">
            <div className="grid gap-4 sm:grid-cols-3">
              {msProfile("Kết nối Exchange", "exchange_profile_id", "exchange")}
              {msProfile("Kết nối Active Directory", "ad_profile_id", "active_directory")}
              {msProfile("Kết nối Microsoft Graph", "graph_profile_id", "msgraph")}
            </div>
            <div className="mt-4 grid gap-4 sm:grid-cols-3">
              <Field label="Tên miền UPN" hint="Phần sau @ của email / UPN, vd. congty.com.vn.">
                <Input value={v.upn_domain} onChange={(e) => set("upn_domain", e.target.value.trim())} placeholder="congty.com.vn" />
              </Field>
              <Field label="Tên miền remote routing" hint="Để trống: chính sách Exchange quyết định.">
                <Input value={v.remote_routing_domain} onChange={(e) => set("remote_routing_domain", e.target.value.trim())} placeholder="congty.mail.onmicrosoft.com" />
              </Field>
              <Field label="Usage location" hint="Mã quốc gia 2 chữ cái, vd. VN. Bắt buộc để gán license.">
                <Input value={v.usage_location} maxLength={2} onChange={(e) => set("usage_location", e.target.value.toUpperCase())} className="w-24" />
              </Field>
              <Field label="Chờ đồng bộ Entra (giờ)" hint="Từ 1 đến 72 giờ.">
                <Input type="number" min={1} max={72} value={v.entra_wait_hours} onChange={num("entra_wait_hours")} className="w-28" />
              </Field>
              <Field label="Chờ mailbox (giờ)" hint="Từ 1 đến 72 giờ.">
                <Input type="number" min={1} max={72} value={v.mailbox_wait_hours} onChange={num("mailbox_wait_hours")} className="w-28" />
              </Field>
            </div>
          </Panel>

          <Panel title="Thứ tự đặt tên đăng nhập" description="Thử lần lượt từ trên xuống; tên đã có người dùng thì thử kiểu kế tiếp.">
            <ol className="space-y-1.5" aria-label="Thứ tự đặt tên">
              {v.naming_order.map((t, i) => (
                <li key={t} className="flex items-center gap-2 rounded-sm border border-line px-3 py-1.5 text-sm">
                  <span className="tabular text-muted">{i + 1}.</span>
                  <span className="mr-auto">{NAMING_LABEL[t] ?? t}</span>
                  <Button size="icon" variant="ghost" aria-label={`Đưa “${NAMING_LABEL[t] ?? t}” lên`} disabled={i === 0} onClick={() => moveToken(i, i - 1)}><ArrowUp className="size-4" aria-hidden="true" /></Button>
                  <Button size="icon" variant="ghost" aria-label={`Đưa “${NAMING_LABEL[t] ?? t}” xuống`} disabled={i === v.naming_order.length - 1} onClick={() => moveToken(i, i + 1)}><ArrowDown className="size-4" aria-hidden="true" /></Button>
                  <Button size="icon" variant="ghost" aria-label={`Bỏ “${NAMING_LABEL[t] ?? t}”`} onClick={() => set("naming_order", v.naming_order.filter((x) => x !== t))}><Trash2 className="size-4" aria-hidden="true" /></Button>
                </li>
              ))}
            </ol>
            {unusedTokens.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-2">
                {unusedTokens.map((t) => (
                  <Button key={t} size="sm" onClick={() => set("naming_order", [...v.naming_order, t])}><Plus className="size-4" aria-hidden="true" />{NAMING_LABEL[t]}</Button>
                ))}
              </div>
            )}
          </Panel>

          <Panel title="OU và giữ mailbox">
            <Sub title="Active Directory OU">
              <div className="grid gap-4 sm:grid-cols-3">
                <Field label="Base OU" hint="User ngoài OU này không bao giờ bị đụng tới. Vd. OU=Users,DC=corp,DC=local.">
                  <Input value={v.ad_base_ou} onChange={(e) => set("ad_base_ou", e.target.value)} className="font-mono" />
                </Field>
                <Field label="OU mặc định" hint="Dùng khi không có dòng ánh xạ nào khớp.">
                  <Input value={v.ad_default_ou} onChange={(e) => set("ad_default_ou", e.target.value)} className="font-mono" />
                </Field>
                <Field label="OU Ban_Users" hint="Nơi chuyển user nghỉ việc.">
                  <Input value={v.ad_ban_ou} onChange={(e) => set("ad_ban_ou", e.target.value)} className="font-mono" />
                </Field>
              </div>
            </Sub>
            <Sub
              title="Giữ mailbox khi nghỉ việc"
              helpTitle="OU giữ mailbox"
              help={
                <>
                  <span className="block">OU này phải nằm trong phạm vi Entra Connect sync để giữ mailbox.</span>
                  <span className="block">Khi quản lý yêu cầu giữ mailbox, tài khoản được chuyển vào OU này; hết hạn giữ, một Job riêng chuyển tiếp vào Ban_Users (Entra xoá user, mailbox và license, khôi phục được trong 30 ngày).</span>
                </>
              }
            >
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="OU giữ mailbox" hint="Nằm trong Base OU, khác OU Ban_Users.">
                  <Input value={v.ad_retained_ou} onChange={(e) => set("ad_retained_ou", e.target.value)} className="font-mono" />
                </Field>
                <Field label="Số ngày giữ mailbox" hint="Từ 1 đến 3650 ngày.">
                  <Input type="number" min={1} max={3650} value={v.mailbox_retention_days} onChange={num("mailbox_retention_days")} className="w-28" />
                </Field>
              </div>
            </Sub>
          </Panel>

          <Panel title="Ánh xạ OU theo tổ chức" description="Dòng khớp cụ thể nhất (có nhiều ô khớp nhất) thắng. Ô để trống khớp mọi giá trị.">
            <ul className="space-y-3">
              {ouRules.map((r, i) => (
                <li key={i} className="grid items-start gap-2 rounded-sm border border-line p-3 sm:grid-cols-[1fr_1fr_1fr_2fr_auto]">
                  <Field label="Khối"><Input value={r.division} onChange={(e) => setRule(i, { division: e.target.value })} /></Field>
                  <Field label="Phòng"><Input value={r.department} onChange={(e) => setRule(i, { department: e.target.value })} /></Field>
                  <Field label="Bộ phận"><Input value={r.unit} onChange={(e) => setRule(i, { unit: e.target.value })} /></Field>
                  <Field label="OU DN" hint="Để trống nếu dòng chỉ khai nhóm."><Input value={r.ou} onChange={(e) => setRule(i, { ou: e.target.value })} className="font-mono" placeholder="OU=Kinh doanh,DC=corp,DC=local" /></Field>
                  <Button size="icon" variant="ghost" className="mt-6" aria-label={`Bỏ dòng ánh xạ OU ${i + 1}`} onClick={() => set("ad_ou_map", ouRules.filter((_, j) => j !== i))}>
                    <Trash2 className="size-4" aria-hidden="true" />
                  </Button>
                  <div className="grid gap-2 sm:col-span-full sm:grid-cols-2">
                    <Field label="Nhóm AD (mỗi DN một dòng)" hint="Thuyên chuyển thêm nhóm của phòng ban mới và gỡ nhóm của phòng ban cũ.">
                      <ListInput value={r.groups} separator={"\n"} onCommit={(x) => setRule(i, { groups: x })} className="font-mono" />
                    </Field>
                    <Field label="Nhóm quyền ra vào BioStar (ID, phân cách bằng dấu phẩy)" hint="Áp dụng cho onboard và thuyên chuyển. ID nhóm xem bằng nút “Tải danh sách nhóm từ BioStar” ở tab BioStar.">
                      <ListInput value={r.biostar_access_group_ids} separator="," onCommit={(x) => setRule(i, { biostar_access_group_ids: x })} className="font-mono" />
                    </Field>
                  </div>
                </li>
              ))}
            </ul>
            <Field label="OU chứa nhóm AD" hint="Nhóm khai trong quy tắc phải nằm trong OU này (để trống = không kiểm tra)." className="mt-3 max-w-xl">
              <Input value={v.ad_group_base} onChange={(e) => set("ad_group_base", e.target.value)} className="font-mono" placeholder="OU=Groups,DC=corp,DC=local" />
            </Field>
            <Button className="mt-3" disabled={ouRules.length >= 200} onClick={() => set("ad_ou_map", [...ouRules, { division: "", department: "", unit: "", ou: "", groups: [], biostar_access_group_ids: [] }])}>
              <Plus className="size-4" aria-hidden="true" />Thêm dòng ánh xạ
            </Button>
          </Panel>
        </>
      )}
    </div>
  );

  const devices = (
    <div className="space-y-4">
      <Panel title="Kho thiết bị theo site">
        <StockSitesPicker value={v.stock_sites} onChange={(x) => set("stock_sites", x)} />
      </Panel>
      <Panel
        title={
          <span className="inline-flex items-center gap-1">
            Ma trận cấp phát thiết bị
            <HelpTip title="Ma trận cấp phát">
              <span className="block"><b>Hàng</b> là cấp bậc (nhóm band), <b>cột</b> là thiết bị. Tích ô để cấp thiết bị đó cho cấp bậc đó, chọn số lượng và cấu hình tham chiếu.</span>
              <span className="block">Bấm tên hàng / cột để sửa: band đúng như HR ghi ở dòng “{v.field_labels.band || "Band"}” trong request RTR, loại tài sản SDP, tên trong bảng giá. Hàng để trống band nhận mọi band chưa có ở hàng khác; hàng giới hạn phòng ban thay cho hàng chung cùng band.</span>
              <span className="block">Trang Kho thiết bị dùng ma trận để gợi ý lấy tài sản trong kho (hàng thu hồi trước) hoặc đề xuất mua; Playbook dùng để so “số lượng theo tiêu chuẩn band”.</span>
            </HelpTip>
          </span>
        }
        description="Tiêu chuẩn cho nhân viên mới (Onboarding). Thiết bị ngoài ô đã tích đi theo Adhoc / Exception và cần phê duyệt."
      >
        <AllocationMatrixEditor value={v.allocation_matrix} tiers={v.device_tiers} onChange={(m) => set("allocation_matrix", m)} />
        <Field label="Bỏ qua onboard có ngày hiệu lực cũ hơn (ngày)" className="mt-4 w-64">
          <Input type="number" min={0} max={365} value={v.allocation_past_days} onChange={num("allocation_past_days")} />
        </Field>
      </Panel>
      <Panel
        title="Cấu hình thiết bị tham chiếu"
        description="Cấu hình tối thiểu cho từng loại máy; ô trong ma trận chọn theo tên ở đây. Đổi tên cấu hình thì ma trận đổi theo."
      >
        <TiersEditor
          value={v.device_tiers}
          used={new Set(v.allocation_matrix.cells.flat().filter((c) => c.on && c.tier).map((c) => c.tier))}
          onChange={(next) => {
            // A renamed tier keeps the matrix cells that use it.
            const renamed = new Map(next.length !== v.device_tiers.length ? [] : v.device_tiers.map((t, i) => [t.name, next[i]?.name]).filter(([a, b]) => b !== undefined && a !== b) as [string, string][]);
            setV((cur) =>
              cur && {
                ...cur,
                device_tiers: next,
                allocation_matrix: renamed.size
                  ? { ...cur.allocation_matrix, cells: cur.allocation_matrix.cells.map((r) => r.map((c) => (renamed.has(c.tier) ? { ...c, tier: renamed.get(c.tier)! } : c))) }
                  : cur.allocation_matrix,
              },
            );
          }}
        />
      </Panel>
    </div>
  );

  const documents = (
    <div className="space-y-4">
      <Panel title="Biên bản" description="Dùng khi lập Biên bản Bàn giao / Thu hồi.">
        <Field label="Người kiểm tra (Nội dung B)" className="max-w-md">
          <Input value={v.reviewer_name} onChange={(e) => set("reviewer_name", e.target.value)} placeholder="Họ tên trưởng nhóm IT" />
        </Field>
      </Panel>
      <Panel title="Rà soát nghỉ việc hằng tháng (ISO 27001)" description="Người nhận email nháp gửi phòng Nhân sự. Nhiều địa chỉ cách nhau bằng dấu phẩy.">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Gửi đến (To)">
            <Input type="text" inputMode="email" value={hrTo} onChange={(e) => setHrTo(e.target.value)} placeholder="hr@congty.com.vn" />
          </Field>
          <Field label="Đồng gửi (Cc)">
            <Input type="text" inputMode="email" value={hrCc} onChange={(e) => setHrCc(e.target.value)} placeholder="it-manager@congty.com.vn" />
          </Field>
        </div>
      </Panel>
    </div>
  );

  const content: Record<TabKey, ReactNode> = { general, sdp, biostar, microsoft, devices, documents };

  return (
    <>
      <PageHeader
        title="Cấu hình module Vòng đời nhân sự"
        description="Kết nối, đối soát, Job onboard / offboard, thiết bị và biên bản của module. Thay đổi được ghi vào Nhật ký kiểm tra."
      />
      <form onSubmit={submit} noValidate className="space-y-4">
        <Tabs
          label="Nhóm cấu hình"
          value={tab}
          onChange={goTab}
          tabs={TAB_ORDER.map((k) => ({
            key: k,
            label: (
              <span className="inline-flex items-center gap-1.5">
                {TAB_LABEL[k]}
                {dirtyTabs.includes(k) && (
                  <>
                    <span className="size-2 rounded-full bg-primary" aria-hidden="true" />
                    <span className="sr-only">(có thay đổi chưa lưu)</span>
                  </>
                )}
              </span>
            ),
          }))}
        >
          {content[tab]}
        </Tabs>

        {serverError && (
          <p role="alert" className="rounded-sm bg-failed-soft px-3 py-2 text-sm text-failed">
            {serverError}
            {dirty && ` Các tab đã sửa: ${dirtyTabs.map((k) => TAB_LABEL[k]).join(", ")}.`}
          </p>
        )}
        <div className="sticky bottom-[calc(var(--tabbar-h)+env(safe-area-inset-bottom))] z-20 -mx-4 flex flex-wrap items-center justify-end gap-2 border-t border-line bg-paper/95 px-5 py-3 backdrop-blur sm:-mx-5 sm:bottom-0">
          {dirty && (
            <span role="status" className="mr-auto flex items-center gap-1.5 text-sm text-waiting">
              <CircleAlert className="size-4 shrink-0" aria-hidden="true" />
              Có thay đổi chưa lưu ({dirtyTabs.map((k) => TAB_LABEL[k]).join(", ")})
            </span>
          )}
          <Button disabled={!dirty} onClick={() => load(d.values)}>Hoàn tác thay đổi</Button>
          <Button type="submit" variant="primary" loading={save.isPending} disabled={!dirty}>Lưu cấu hình</Button>
        </div>
      </form>
    </>
  );
}

const splitGroups = (text: string) => text.split(",").map((x) => x.trim()).filter(Boolean);

/** BioStar user groups as removable chips; add one from the groups read live from BioStar, or by name. */
function GroupPicker({ id, label, hint, placeholder, value, onChange, className }: {
  id: string;
  label: string;
  hint: string;
  placeholder: string;
  value: string;
  onChange: (next: string) => void;
  className?: string;
}) {
  const groups = useQuery({
    queryKey: ["lifecycle", "biostar-user-groups"],
    queryFn: () => api<{ items: { name: string; users: number | null }[]; errors: string[] }>("/api/lifecycle/biostar/user-groups"),
    staleTime: 60_000,
  });
  const [draft, setDraft] = useState("");
  const chosen = splitGroups(value);
  const known = new Set(chosen.map((g) => g.toLowerCase()));
  const add = (raw: string) => {
    const name = raw.trim();
    if (name && !name.includes(",") && !known.has(name.toLowerCase())) onChange([...chosen, name].join(", "));
    setDraft("");
  };
  const available = (groups.data?.items ?? []).filter((g) => !known.has(g.name.toLowerCase()));
  return (
    <fieldset className={className}>
      <legend className="mb-1.5 text-sm font-medium">{label}</legend>
      <p className="mb-2 text-sm text-muted">{hint}</p>
      {chosen.length > 0 ? (
        <ul className="mb-2 flex flex-wrap gap-1.5" aria-label={`${label} đã chọn`}>
          {chosen.map((g) => (
            <li key={g} className="inline-flex h-7 items-center gap-1 rounded-full border border-primary bg-primary-soft pl-2.5 pr-1 text-sm text-primary">
              {g}
              <button type="button" className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full hover:bg-surface" aria-label={`Bỏ nhóm ${g}`} onClick={() => onChange(chosen.filter((x) => x !== g).join(", "))}>
                <X className="size-3.5" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mb-2 text-sm text-muted">Chưa chọn nhóm nào.</p>
      )}
      <p className="mb-1 text-xs text-muted">Nhóm trên BioStar – bấm để thêm:</p>
      {groups.isLoading && <p className="text-sm text-muted">Đang đọc nhóm từ BioStar…</p>}
      {available.length > 0 && (
        <ul className="mb-2 flex max-h-40 flex-wrap gap-1.5 overflow-y-auto" aria-label={`Nhóm BioStar có thể thêm vào ${label.toLowerCase()}`}>
          {available.map((g) => (
            <li key={g.name}>
              <button type="button" onClick={() => add(g.name)} className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-full border border-line-strong bg-surface px-2.5 text-sm hover:bg-surface-2">
                <Plus className="size-3.5" aria-hidden="true" />
                {g.name}
                {g.users != null && <span className="text-muted tabular">({g.users})</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {groups.data && groups.data.errors.length > 0 && (
        <p role="status" className="mb-2 text-sm text-waiting">Không đọc được nhóm từ một hệ thống BioStar: {groups.data.errors.join("; ")}. Danh sách lấy theo lần đồng bộ gần nhất.</p>
      )}
      <div className="flex gap-2">
        <Input
          id={id}
          aria-label={`Thêm tên nhóm khác vào ${label.toLowerCase()}`}
          value={draft}
          placeholder={`Hoặc gõ tên nhóm, vd. ${placeholder}`}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              add(draft);
            }
          }}
        />
        <Button type="button" onClick={() => add(draft)} disabled={!draft.trim()}>
          <Plus className="size-4" aria-hidden="true" />Thêm
        </Button>
      </div>
      <p className="mt-1 text-xs text-muted">Thay đổi có hiệu lực sau khi bấm Lưu và chạy đồng bộ.</p>
    </fieldset>
  );
}
