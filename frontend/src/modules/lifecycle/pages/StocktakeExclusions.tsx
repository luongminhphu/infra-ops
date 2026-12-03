import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban } from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { Button } from "@/core/ui/button";
import { Dialog } from "@/core/ui/dialog";
import { ErrorState, LoadingRows, Panel } from "@/core/ui/feedback";
import { Field, Input } from "@/core/ui/field";
import { HelpTip } from "@/core/ui/help-tip";
import { AREAS_KEY, EXCLUSIONS_KEY, takenDepartments, type Areas, type Exclusions } from "./StocktakeAreas";

const Chips = ({ label, items }: { label: string; items: string[] }) => (
  <div className="flex flex-wrap items-center gap-2 text-sm">
    <span className="font-medium">{label}:</span>
    {items.length === 0 ? <span className="text-muted">Chưa có</span> : items.map((x) => <span key={x} className="inline-flex items-center gap-1 rounded-md border border-line bg-surface-2 px-2 py-0.5"><Ban className="size-3 text-muted" aria-hidden="true" />{x}</span>)}
  </div>
);

/** Loại trừ khỏi kiểm kê: SDP departments / sites whose assets stay out of the register of a new stocktake. */
export function ExclusionsPanel() {
  const { can } = useAuth();
  const [editing, setEditing] = useState(false);
  const q = useQuery({ queryKey: EXCLUSIONS_KEY, queryFn: () => api<Exclusions>("/api/lifecycle/stocktake-exclusions") });
  const areas = useQuery({ queryKey: AREAS_KEY, queryFn: () => api<Areas>("/api/lifecycle/stocktake-areas") });
  if (q.isLoading) return <LoadingRows rows={2} />;
  if (q.isError || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return (
    <Panel
      className="mt-6"
      title={
        <span className="inline-flex items-center gap-1.5">
          Loại trừ khỏi kiểm kê
          <HelpTip title="Loại trừ khỏi kiểm kê">
            <span className="block">Tài sản của người dùng thuộc phòng ban hoặc site này, và tài sản không người dùng có site này, không vào sổ khi mở kỳ mới. Mã NV ghi đích danh trong một khu vẫn được kiểm. Kỳ đang mở không đổi.</span>
          </HelpTip>
        </span>
      }
      actions={can("lifecycle.stocktake.manage") && areas.data && <Button size="sm" onClick={() => setEditing(true)}>Sửa</Button>}
    >
      <div className="grid gap-2">
        <Chips label="Phòng ban" items={q.data.departments} />
        <Chips label="Site" items={q.data.sites} />
      </div>
      {editing && areas.data && <ExclusionsDialog current={q.data} data={areas.data} onClose={() => setEditing(false)} />}
    </Panel>
  );
}

function Picker({ legend, options, picked, setPicked, disabled }: { legend: string; options: { name: string; assets: number }[]; picked: string[]; setPicked: (v: string[]) => void; disabled?: Map<string, string> }) {
  const [filter, setFilter] = useState("");
  const [extra, setExtra] = useState("");
  // Picked values the sync does not list (typed in, or gone from SDP) stay visible so they can be removed.
  const names = new Set(options.map((o) => o.name.toLowerCase()));
  const all = [...options, ...picked.filter((p) => !names.has(p.toLowerCase())).map((name) => ({ name, assets: 0 }))];
  const shown = all.filter((x) => x.name.toLowerCase().includes(filter.trim().toLowerCase()));
  const has = (n: string) => picked.some((p) => p.toLowerCase() === n.toLowerCase());
  const toggle = (n: string) => setPicked(has(n) ? picked.filter((p) => p.toLowerCase() !== n.toLowerCase()) : [...picked, n]);
  const add = () => { const v = extra.trim(); if (v && !has(v)) setPicked([...picked, v]); setExtra(""); };
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-1 text-sm font-medium">{legend} <span className="font-normal text-muted">({picked.length} đã chọn)</span></legend>
      <Input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={`Lọc ${legend.toLowerCase()}`} aria-label={`Lọc ${legend.toLowerCase()}`} />
      <ul className="max-h-48 overflow-y-auto rounded-md border border-line px-3 py-1" aria-label={legend}>
        {shown.map((x) => {
          const other = disabled?.get(x.name.toLowerCase());
          return (
            <li key={x.name}>
              <label className="flex min-h-9 items-center gap-2 text-sm">
                <input type="checkbox" checked={has(x.name)} disabled={Boolean(other)} onChange={() => toggle(x.name)} />
                <span className="flex-1">{x.name}</span>
                <span className="text-muted tabular">{other ? `thuộc ${other}` : `${x.assets} tài sản`}</span>
              </label>
            </li>
          );
        })}
        {shown.length === 0 && <li className="py-2 text-sm text-muted">Không có mục nào (chạy Đồng bộ dữ liệu để lấy từ SDP).</li>}
      </ul>
      <div className="flex items-end gap-2">
        <Field label={`Gõ thêm ${legend.toLowerCase()}`} className="flex-1">
          <Input value={extra} maxLength={200} onChange={(e) => setExtra(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
        </Field>
        <Button onClick={add}>Thêm</Button>
      </div>
    </fieldset>
  );
}

function ExclusionsDialog({ current, data, onClose }: { current: Exclusions; data: Areas; onClose: () => void }) {
  const qc = useQueryClient();
  const [depts, setDepts] = useState(current.departments);
  const [sites, setSites] = useState(current.sites);
  const save = useMutation({
    mutationFn: () => api("/api/lifecycle/stocktake-exclusions", { method: "PUT", json: { departments: depts, sites } }),
    onSuccess: async () => {
      toast.success("Đã lưu danh sách loại trừ. Áp dụng từ kỳ mở sau.");
      await Promise.all([qc.invalidateQueries({ queryKey: EXCLUSIONS_KEY }), qc.invalidateQueries({ queryKey: AREAS_KEY })]);
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog
      open
      size="lg"
      onClose={onClose}
      title="Sửa danh sách loại trừ"
      footer={
        <>
          <Button onClick={onClose}>Huỷ</Button>
          <Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}>Lưu</Button>
        </>
      }
    >
      <div className="grid gap-4">
        <Picker legend="Phòng ban" options={data.departments} picked={depts} setPicked={setDepts} disabled={takenDepartments(data.areas, null)} />
        <Picker legend="Site" options={data.sites} picked={sites} setPicked={setSites} />
      </div>
    </Dialog>
  );
}
