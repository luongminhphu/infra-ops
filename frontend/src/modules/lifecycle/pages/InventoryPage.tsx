import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Boxes, CheckCircle2, CircleAlert, Hourglass, PackageOpen, PackageSearch, Pencil, ShoppingCart, Wand2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { cn } from "@/core/lib/cn";
import { formatDate, isoDateVn } from "@/core/lib/format";
import { Button } from "@/core/ui/button";
import { Dialog } from "@/core/ui/dialog";
import { EmptyState, Mono, Panel } from "@/core/ui/feedback";
import { Field, Input, Select } from "@/core/ui/field";
import { buyLink as buyLinkFor, proposedFor } from "../buy";
import { StatusBadge, type Status } from "@/core/ui/status";

interface Asset {
  id: string;
  name: string | null;
  asset_tag: string | null;
  product: string | null;
  product_type: string | null;
  returned?: boolean;
  out_of_scope?: boolean; // picked on a job draft but not of the stock sites (site changed on SDP since)
}
interface Line {
  label: string;
  quantity: number;
  catalog_name: string;
  picked: Asset[];
  reuse: Asset[];
  buy: number;
  wait: number; // reuse-only line: waiting for a returned device, never bought
}
export interface PlanRequest {
  id: string;
  display_id: string | null;
  full_name: string | null;
  employee_id: string | null;
  department: string | null;
  job_title: string | null;
  effective_date: string | null;
  band: string | null;
  band_source: "rtr" | "override" | null;
  level: string | null; // allocation-matrix row (cấp bậc), from the job title
  level_reason: string;
  job: { id: string; status: string; version: number } | null;
  status: "no_band" | "buy" | "wait" | "covered" | "other_site";
  site_warning?: string | null; // free-text work location outside the stock sites (no SDP user site): still counted
  other_site: string | null; // the employee sits at a site the stock does not serve
  lines: Line[];
}
export interface Allocation {
  as_of: string | null;
  stock: StockLine[];
  requests: PlanRequest[];
  bands: string[]; // matrix: its row names (what IT can pick by hand)
  matrix: boolean; // the allocation matrix decides by job title
  no_band: number; // hires without a band / matrix row: their need is not in to_buy
  stock_sites: string[]; // empty = every site (filter off)
  out_of_scope: { count: number; held: number }; // stock assets of other sites / without a site
}
export interface PurchaseLite {
  source_ref: string | null;
  item: string;
  status: string;
}

const REQ_STATUS: Record<PlanRequest["status"], { status: Status; label: string }> = {
  covered: { status: "done", label: "Đủ thiết bị" },
  buy: { status: "warning", label: "Thiếu thiết bị" },
  wait: { status: "waiting", label: "Chờ máy cũ" },
  no_band: { status: "waiting", label: "Chưa có band" },
  other_site: { status: "waiting", label: "Cấp phát tại site khác" },
};

interface StockItem extends Asset {
  serial: string | null;
  reserved_for: { name: string | null; display_id: string; chosen: boolean } | null;
}
export interface StockLine {
  label: string;
  bands: string[];
  product_types: string[];
  in_store: number;
  planned: number; // in stock and allocated to an upcoming hire (chosen on a job + suggested)
  chosen: number;
  to_buy: number;
  waiting: number; // reuse-only lines waiting for a returned device
  items: StockItem[];
  standard: boolean; // false: In Store device type outside the allocation standard (PC, UPS, …)
}

const assetText = (a: Asset) => `${a.name ?? a.id}${a.asset_tag ? ` (${a.asset_tag})` : ""}`;
function LevelDialog({ req, levels, onClose }: { req: PlanRequest; levels: string[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [level, setLevel] = useState(req.band_source === "override" ? (req.band ?? "") : "");
  const save = useMutation({
    mutationFn: () => api(`/api/lifecycle/requests/${req.id}/band`, { method: "PUT", json: { band: level } }),
    onSuccess: () => {
      toast.success(level ? `Đã đặt cấp bậc ${level} cho ${req.full_name}.` : "Đã quay lại xác định cấp bậc theo chức danh.");
      void qc.invalidateQueries({ queryKey: ["lifecycle", "allocation"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      size="sm"
      onClose={onClose}
      title={`Cấp bậc của ${req.full_name ?? req.employee_id}`}
      description={`Chức danh trong request RTR: ${req.job_title ?? "không có"}.`}
      footer={
        <>
          <Button onClick={onClose}>Huỷ</Button>
          <Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}>Lưu</Button>
        </>
      }
    >
      <Field label="Cấp bậc (hàng của Ma trận cấp phát)" hint="Chỉ đặt tay khi chức danh không khớp đúng; đổi từ khoá trong Cấu hình module thì áp dụng cho mọi người.">
        <Select data-autofocus value={level} onChange={(e) => setLevel(e.target.value)}>
          <option value="">Theo chức danh (tự động)</option>
          {levels.map((b) => <option key={b} value={b}>{b}</option>)}
        </Select>
      </Field>
    </Dialog>
  );
}

function BandDialog({ req, bands, onClose }: { req: PlanRequest; bands: string[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [band, setBand] = useState(req.band_source === "override" ? (req.band ?? "") : "");
  const save = useMutation({
    mutationFn: () => api(`/api/lifecycle/requests/${req.id}/band`, { method: "PUT", json: { band } }),
    onSuccess: () => {
      toast.success(band ? `Đã đặt band ${band} cho ${req.full_name}.` : "Đã dùng lại band trong request RTR.");
      void qc.invalidateQueries({ queryKey: ["lifecycle", "allocation"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      size="sm"
      onClose={onClose}
      title={`Band của ${req.full_name ?? req.employee_id}`}
      description={req.band_source === "rtr" ? `Request RTR ghi band ${req.band}.` : "Request RTR không ghi band."}
      footer={
        <>
          <Button onClick={onClose}>Huỷ</Button>
          <Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}>Lưu</Button>
        </>
      }
    >
      <Field label="Band" hint={`Để trống để dùng band trong request RTR.${bands.length ? ` Band có trong tiêu chuẩn: ${bands.join(", ")}.` : ""}`}>
        <Input data-autofocus value={band} maxLength={32} list="known-bands" onChange={(e) => setBand(e.target.value)} />
      </Field>
      <datalist id="known-bands">{bands.map((b) => <option key={b} value={b} />)}</datalist>
    </Dialog>
  );
}

export function RequestCard({ r, purchases, bands, matrix = false }: { r: PlanRequest; purchases: PurchaseLite[] | null; bands: string[]; matrix?: boolean }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [editBand, setEditBand] = useState(false);
  const ref = r.display_id ?? r.id;
  const reuse = r.lines.flatMap((l) => l.reuse);
  const apply = useMutation({
    mutationFn: () =>
      api(`/api/lifecycle/jobs/${r.job!.id}/params`, {
        method: "PUT",
        json: {
          version: r.job!.version,
          assets: r.lines.flatMap((l) => [...l.picked, ...l.reuse]).map((a) => ({ id: a.id, name: a.name ?? a.id, tag: a.asset_tag, product_type: a.product_type })),
        },
      }),
    onSuccess: () => {
      toast.success(`Đã chọn ${reuse.length} tài sản từ kho vào Job của ${r.full_name}.`);
      void qc.invalidateQueries({ queryKey: ["lifecycle"] });
    },
  });
  const proposed = (l: Line) => proposedFor(purchases, r, l);
  const buyLink = (l: Line) => buyLinkFor(r, l);

  return (
    <li className="rounded-md border border-line bg-surface p-4 shadow-card">
      <div className="flex flex-col gap-1 sm:flex-row sm:flex-wrap sm:items-start sm:gap-x-3">
        <div className="min-w-0 sm:flex-1">
          <p className="font-semibold">{r.full_name} <span className="font-normal text-muted">({r.employee_id})</span></p>
          <p className="text-sm text-muted">
            Hiệu lực {formatDate(r.effective_date)} · {r.department ?? "—"}{r.job_title ? ` · ${r.job_title}` : ""} · request <Mono>#{ref}</Mono>
          </p>
        </div>
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="inline-flex items-center gap-1 text-sm">
          {matrix ? (
            <>
              Cấp bậc <b className={cn(!r.level && "text-waiting")}>{r.level ?? "chưa xác định"}</b>
              {r.level_reason && <span className="text-xs text-muted">({r.level_reason})</span>}
            </>
          ) : (
            <>
              Band <b className={cn(!r.band && "text-waiting")}>{r.band ?? "chưa có"}</b>
              {r.band_source === "override" && <span className="text-xs text-muted">(nhập tay)</span>}
            </>
          )}
          {can("lifecycle.job.execute") && (
            <Button size="icon" variant="ghost" aria-label={matrix ? `Chọn cấp bậc của ${r.full_name}` : `Sửa band của ${r.full_name}`} onClick={() => setEditBand(true)}>
              <Pencil className="size-4" aria-hidden="true" />
            </Button>
          )}
        </span>
        <StatusBadge {...(matrix && r.status === "no_band" ? { status: "waiting" as const, label: "Chưa xác định cấp bậc" } : REQ_STATUS[r.status])} />
        </span>
      </div>

      {r.site_warning && r.status !== "other_site" && (
        <p className="mt-3 flex items-start gap-1.5 text-sm text-waiting">
          <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          Chưa xác định được site (nơi làm việc ghi trong request: {r.site_warning}) – vẫn tính cấp phát từ kho; kiểm tra nếu nhân viên làm ở site khác.
        </p>
      )}
      {r.status === "other_site" ? (
        <p className="mt-3 flex items-start gap-1.5 text-sm text-waiting">
          <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          Cấp phát tại site khác – xử lý ngoài app{r.other_site ? ` (nơi làm việc: ${r.other_site})` : ""}. Kho chỉ phục vụ site đã cấu hình nên không gợi ý thiết bị và không tính vào số Thiếu.
          {r.lines.flatMap((l) => l.picked).map((a) => (
            <span key={a.id} className="ml-2 inline-flex items-center gap-1 rounded-sm bg-done-soft px-1.5 py-0.5 text-done"><CheckCircle2 className="size-3.5" aria-hidden="true" />Đã chọn (đang giữ chỗ): {assetText(a)}</span>
          ))}
        </p>
      ) : r.status === "no_band" ? (
        <p className="mt-3 text-sm text-waiting">
          {matrix
            ? "Chức danh không khớp hàng nào của Ma trận cấp phát – bấm biểu tượng bút để chọn cấp bậc, hoặc thêm hàng mặc định trong Cấu hình module."
            : "Request RTR không ghi band – bấm biểu tượng bút để nhập, hệ thống mới tính được thiết bị cần cấp."}
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-line text-sm">
          {r.lines.map((l) => {
            const po = proposed(l);
            return (
              <li key={l.label} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 py-2">
                <span className="w-36 shrink-0 font-medium">{l.label} × {l.quantity}</span>
                <span className="flex min-w-0 flex-1 flex-wrap gap-1.5">
                  {l.picked.map((a) => (
                    <span key={a.id} className="inline-flex items-center gap-1 rounded-sm bg-done-soft px-1.5 py-0.5 text-done"><CheckCircle2 className="size-3.5" aria-hidden="true" />Đã chọn: {assetText(a)}</span>
                  ))}
                  {l.picked.filter((a) => a.out_of_scope).map((a) => (
                    <span key={`site-${a.id}`} className="inline-flex items-center gap-1 rounded-sm bg-waiting-soft px-1.5 py-0.5 text-waiting"><CircleAlert className="size-3.5" aria-hidden="true" />{assetText(a)} không còn thuộc site kho – bỏ chọn hoặc sửa site trên SDP</span>
                  ))}
                  {l.reuse.map((a) => (
                    <Link
                      key={a.id}
                      to={`/lifecycle/stock?tab=assets&q=${encodeURIComponent(a.asset_tag ?? a.name ?? a.id)}`}
                      className="inline-flex items-center gap-1 rounded-sm bg-primary-soft px-1.5 py-0.5 text-primary hover:underline"
                    >
                      <PackageOpen className="size-3.5" aria-hidden="true" />Dự kiến: {assetText(a)}{a.returned ? " · Thu hồi" : ""}
                    </Link>
                  ))}
                  {l.buy > 0 && (
                    <span className="inline-flex items-center gap-1 rounded-sm bg-waiting-soft px-1.5 py-0.5 text-waiting"><ShoppingCart className="size-3.5" aria-hidden="true" />Thiếu {l.buy}</span>
                  )}
                  {l.wait > 0 && (
                    <span className="inline-flex items-center gap-1 rounded-sm bg-waiting-soft px-1.5 py-0.5 text-waiting" title="Chỉ cấp máy thu hồi còn trong kho – không đề xuất mua mới">
                      <Hourglass className="size-3.5" aria-hidden="true" />Chờ máy cũ {l.wait}
                    </span>
                  )}
                </span>
                {l.buy > 0 &&
                  (po ? (
                    <span className="text-xs text-muted">Đã đề xuất mua ({po.status === "proposed" ? "chờ duyệt" : "đã duyệt/đặt"})</span>
                  ) : (
                    can("workload.purchase.create") && (
                      <Link to={buyLink(l)} className="inline-flex h-8 items-center gap-1.5 rounded-sm border border-line-strong bg-surface px-3 font-medium hover:bg-surface-2">
                        <ShoppingCart className="size-4" aria-hidden="true" />Lập đề xuất mua {l.buy}
                      </Link>
                    )
                  ))}
              </li>
            );
          })}
        </ul>
      )}

      <div className="mt-2 flex flex-wrap gap-2">
        {r.job?.status === "draft" && reuse.length > 0 && can("lifecycle.job.execute") && (
          <Button size="sm" variant="primary" loading={apply.isPending} onClick={() => apply.mutate()}>
            <Wand2 className="size-4" aria-hidden="true" />Chọn {reuse.length} tài sản dự kiến vào Job
          </Button>
        )}
        {r.job && (
          <Link to={`/lifecycle/jobs/${r.job.id}`} className="inline-flex h-8 items-center rounded-sm px-2 text-sm font-medium text-primary hover:underline">Mở Job</Link>
        )}
      </div>
      {editBand && (matrix ? <LevelDialog req={r} levels={bands} onClose={() => setEditBand(false)} /> : <BandDialog req={r} bands={bands} onClose={() => setEditBand(false)} />)}
    </li>
  );
}

/** People who need devices: most urgent first (start date passed, within 7 days, later). */
export function OnboardTab({ d, purchases }: { d: Allocation; purchases: PurchaseLite[] | null }) {
  if (d.requests.length === 0)
    return (
      <Panel>
        <EmptyState icon={d.as_of ? Boxes : PackageSearch} title="Không có nhân viên mới nào cần chuẩn bị thiết bị">
          Request Nhân viên mới chưa đóng sẽ hiện ở đây sau khi đồng bộ.
        </EmptyState>
      </Panel>
    );
  const today = isoDateVn();
  const week = isoDateVn(7);
  const byDate = [...d.requests].sort((x, y) => (x.effective_date ?? "9999").localeCompare(y.effective_date ?? "9999"));
  const groups = [
    { key: "late", title: "Đã qua ngày bắt đầu", items: byDate.filter((r) => r.effective_date && r.effective_date < today) },
    { key: "soon", title: "Bắt đầu trong 7 ngày", items: byDate.filter((r) => r.effective_date && r.effective_date >= today && r.effective_date <= week) },
    { key: "later", title: "Sau đó", items: byDate.filter((r) => !r.effective_date || r.effective_date > week) },
  ].filter((g) => g.items.length);
  return (
    <div className="space-y-5">
      {groups.map((g) => (
        <section key={g.key} aria-labelledby={`onboard-${g.key}`}>
          <h2 id={`onboard-${g.key}`} className={cn("mb-2 text-sm font-semibold", g.key === "late" ? "text-failed" : "text-muted")}>
            {g.title} ({g.items.length})
          </h2>
          <ul className="space-y-3">
            {g.items.map((r) => <RequestCard key={r.id} r={r} purchases={purchases} bands={d.bands} matrix={d.matrix} />)}
          </ul>
        </section>
      ))}
    </div>
  );
}
