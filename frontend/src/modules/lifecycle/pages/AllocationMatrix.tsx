import { useState } from "react";
import { LayoutGrid, Pencil, Plus, Recycle, Trash2 } from "lucide-react";
import { Button } from "@/core/ui/button";
import { Dialog } from "@/core/ui/dialog";
import { Field, Input, Select } from "@/core/ui/field";
import { HelpTip } from "@/core/ui/help-tip";
import { cn } from "@/core/lib/cn";

export interface DeviceTier {
  name: string;
  cpu: string;
  ram: string;
  storage: string;
  description: string;
  catalog_name: string;
}
export interface MatrixDevice {
  label: string;
  product_types: string[];
  product_contains: string;
  catalog_name: string;
  note: string;
}
export interface MatrixLevel {
  name: string;
  titles: string[];
  bands: string[];
  departments: string[];
  group: string;
  license_skus?: string[]; // Microsoft 365 SKU GUIDs; license_names[i] labels license_skus[i]
  license_names?: string[];
  software?: string[]; // Office tools, never allocated as devices
}
export interface MatrixCell {
  on: boolean;
  quantity: number;
  tier: string;
  reuse_only: boolean; // tận dụng máy cũ trong kho; none free = wait, never buy
}
export interface Matrix {
  devices: MatrixDevice[];
  levels: MatrixLevel[];
  cells: MatrixCell[][];
}

const list = (text: string) => text.split(",").map((s) => s.trim()).filter(Boolean);
const fold = (s: string) => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/\s+/g, "");
export const isGuid = (s: string) => /^[0-9a-f]{8}-([0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(s.trim());
const emptyCell = (): MatrixCell => ({ on: false, quantity: 1, tier: "", reuse_only: false });

/** Tiers offered in a column: those named after the device (e.g. "PC - Standard" under PC); none for a monitor. */
export function tiersFor(device: MatrixDevice, tiers: DeviceTier[]): DeviceTier[] {
  return tiers.filter((t) => fold(t.name).startsWith(fold(device.label)) || device.product_types.some((p) => fold(t.name).startsWith(fold(p))));
}

/** Title keywords (or bands) more than one general row lists: the first row wins, which is rarely meant. */
export function overlappingKeys(levels: MatrixLevel[]): string[] {
  const seen = new Map<string, number>();
  const keys = (lv: MatrixLevel) => [...lv.titles, ...lv.bands];
  for (const lv of levels) if (!lv.departments.length) for (const k of new Set(keys(lv).map(fold))) seen.set(k, (seen.get(k) ?? 0) + 1);
  return levels.flatMap((lv) => (lv.departments.length ? [] : keys(lv))).filter((k, i, all) => (seen.get(fold(k)) ?? 0) > 1 && all.findIndex((x) => fold(x) === fold(k)) === i);
}

/** The row with no title, band or department: everyone no other row takes. */
export const isPlain = (lv: MatrixLevel) => !lv.titles.length && !lv.bands.length && !lv.departments.length;

const on = (tier = "", quantity = 1, reuse_only = false): MatrixCell => ({ on: true, quantity, tier, reuse_only });
const no = emptyCell;
const device = (label: string, product_types: string[], note = ""): MatrixDevice => ({ label, product_types, product_contains: "", catalog_name: "", note });

/** A starting matrix shaped like the company's allocation sheet (5 levels × 9 devices), matched by job title.
 * The keywords are examples to adjust to the titles HR writes. */
export const PRESET: Matrix = {
  devices: [
    device("PC", ["Desktop"]),
    device("Laptop", ["Laptop"], "Mặc định không – cấp theo RTR, Adhoc / Exception hoặc tận dụng máy cũ theo phê duyệt"),
    device("Màn hình", ["Monitor"], "24\" FHD"),
    device("Bàn phím", ["Keyboard"]),
    device("Chuột", ["Mouse"]),
    device("Headset", ["Headset"]),
    device("Điện thoại bàn", ["IP Phone"]),
    device("UPS", ["UPS"]),
    device("Phụ kiện khác", ["Accessory"], "Theo nhu cầu công việc (bàn nâng, tay arm, màn hình thứ 3 trở lên) – Adhoc"),
  ],
  levels: [
    { name: "Intern / Vendor", group: "Thực tập sinh / Đối tác", titles: ["Thực tập sinh", "Intern", "Vendor", "Đối tác", "Cộng tác viên"], bands: [], departments: [] },
    { name: "Nhân viên", group: "Nhân viên văn phòng", titles: [], bands: [], departments: [] },
    { name: "Nhân viên kỹ thuật", group: "Nhân viên khối IT / DTI / DATA", titles: [], bands: [], departments: ["IT", "DTI", "DATA"] },
    { name: "Quản lý", group: "Manager / Senior Manager / Director", titles: ["Manager", "Director", "Trưởng phòng", "Phó phòng", "Giám đốc"], bands: [], departments: [] },
    { name: "Lãnh đạo cấp cao", group: "Senior Director / C-level", titles: ["Senior Director", "C-level", "CEO", "CFO", "COO", "CTO", "Tổng giám đốc", "Phó tổng giám đốc", "Giám đốc điều hành", "Giám đốc khối"], bands: [], departments: [] },
  ],
  cells: [
    [on("PC - Standard"), no(), on(), on(), on(), on(), on(), on(), no()],
    [on("PC - Standard"), no(), on(), on(), on(), on(), on(), on(), no()],
    [on("PC - Performance"), on("", 1, true), on("", 2), on(), on(), on(), on(), on(), no()], // laptop: reuse a returned one
    [on("PC - Performance"), on("Laptop - Standard"), on("", 2), on(), on(), on(), on(), on(), no()],
    [on("PC - Performance"), on("Laptop - Standard"), on("", 2), on(), on(), on(), on(), on(), no()],
  ],
};

export function addLevel(m: Matrix, level: MatrixLevel): Matrix {
  return { ...m, levels: [...m.levels, level], cells: [...m.cells, m.devices.map(emptyCell)] };
}
export function addDevice(m: Matrix, device: MatrixDevice): Matrix {
  return { ...m, devices: [...m.devices, device], cells: m.cells.map((r) => [...r, emptyCell()]) };
}
export function removeLevel(m: Matrix, i: number): Matrix {
  return { ...m, levels: m.levels.filter((_, j) => j !== i), cells: m.cells.filter((_, j) => j !== i) };
}
export function removeDevice(m: Matrix, i: number): Matrix {
  return { ...m, devices: m.devices.filter((_, j) => j !== i), cells: m.cells.map((r) => r.filter((_, j) => j !== i)) };
}
const move = <T,>(xs: T[], from: number, to: number): T[] => {
  const out = [...xs];
  const [x] = out.splice(from, 1);
  out.splice(to, 0, x!);
  return out;
};
/** Put row `from` at position `to` (its cells move with it). */
export function moveLevel(m: Matrix, from: number, to: number): Matrix {
  return { ...m, levels: move(m.levels, from, to), cells: move(m.cells, from, to) };
}
/** Put column `from` at position `to` (its cells move with it). */
export function moveDevice(m: Matrix, from: number, to: number): Matrix {
  return { ...m, devices: move(m.devices, from, to), cells: m.cells.map((r) => move(r, from, to)) };
}

/** "Vị trí": first, or after one of the other rows / columns; the value is the index it takes. */
function PositionField({ label, others, value, onChange }: { label: string; others: string[]; value: number; onChange: (i: number) => void }) {
  return (
    <Field label={label}>
      <Select value={value} onChange={(e) => onChange(Number(e.target.value))}>
        <option value={0}>Đầu tiên</option>
        {others.map((o, i) => <option key={`${o}-${i}`} value={i + 1}>Sau “{o}”</option>)}
      </Select>
    </Field>
  );
}

/**
 * Ma trận cấp phát: rows are band groups, columns are devices, a tick gives that group the device (with how many
 * and which reference configuration). Rows and columns are edited in a dialog from their header.
 */
export function AllocationMatrixEditor({ value, tiers, onChange }: { value: Matrix; tiers: DeviceTier[]; onChange: (m: Matrix) => void }) {
  const [editLevel, setEditLevel] = useState<number | "new" | null>(null);
  const [editDevice, setEditDevice] = useState<number | "new" | null>(null);
  const [presetOpen, setPresetOpen] = useState(false);
  const m = value;
  const setCell = (r: number, c: number, patch: Partial<MatrixCell>) =>
    onChange({ ...m, cells: m.cells.map((row, i) => (i === r ? row.map((x, j) => (j === c ? { ...x, ...patch } : x)) : row)) });
  const overlap = overlappingKeys(m.levels);
  const fallback = m.levels.filter(isPlain);

  return (
    <div className="space-y-3">
      <div className="relative overflow-x-auto rounded-md border border-line" tabIndex={0} role="region" aria-label="Ma trận cấp phát, cuộn ngang khi hẹp">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">Ma trận cấp phát: hàng là cấp bậc, cột là thiết bị</caption>
          <thead>
            <tr className="bg-surface-2">
              <th scope="col" className="sticky left-0 z-10 min-w-56 border-b border-r border-line bg-surface-2 px-3 py-2 text-left font-medium">
                Cấp bậc <span className="font-normal text-muted">/ thiết bị</span>
              </th>
              {m.devices.map((d, c) => (
                <th key={c} scope="col" className="min-w-44 border-b border-line px-3 py-2 text-left align-top font-medium">
                  <button type="button" className="group inline-flex items-center gap-1 rounded-xs text-left hover:text-primary" onClick={() => setEditDevice(c)} aria-label={`Sửa cột ${d.label}`}>
                    {d.label}
                    <Pencil className="size-3.5 text-muted opacity-60 group-hover:opacity-100" aria-hidden="true" />
                  </button>
                  <span className="block text-xs font-normal text-muted">{d.product_types.join(", ")}</span>
                  {d.note && <span className="mt-0.5 line-clamp-2 text-xs font-normal text-pretty text-muted" title={d.note}>{d.note}</span>}
                </th>
              ))}
              <th scope="col" className="w-12 border-b border-line px-2 py-2">
                <Button size="icon" variant="ghost" aria-label="Thêm cột thiết bị" title="Thêm cột thiết bị" onClick={() => setEditDevice("new")}><Plus className="size-4" aria-hidden="true" /></Button>
              </th>
            </tr>
          </thead>
          <tbody>
            {m.levels.map((lv, r) => (
              <tr key={r} className="border-b border-line last:border-b-0">
                <th scope="row" className="sticky left-0 z-10 border-r border-line bg-surface px-3 py-2 text-left align-top font-normal">
                  <button type="button" className="group inline-flex items-center gap-1 rounded-xs text-left font-medium hover:text-primary" onClick={() => setEditLevel(r)} aria-label={`Sửa hàng ${lv.name}`}>
                    {lv.name}
                    <Pencil className="size-3.5 text-muted opacity-60 group-hover:opacity-100" aria-hidden="true" />
                  </button>
                  {lv.group && <span className="block text-xs text-muted">{lv.group}</span>}
                  {((lv.license_skus?.length ?? 0) > 0 || (lv.software?.length ?? 0) > 0) && (
                    <span className="block text-xs text-muted">
                      {(lv.license_skus?.length ?? 0) > 0 && <>License: {lv.license_skus!.map((s, i) => lv.license_names?.[i] || s.slice(0, 8)).join(", ")}</>}
                      {(lv.license_skus?.length ?? 0) > 0 && (lv.software?.length ?? 0) > 0 && " · "}
                      {(lv.software?.length ?? 0) > 0 && <>Office: {lv.software!.join(", ")}</>}
                    </span>
                  )}
                  <span className="block text-xs text-muted">
                    {lv.titles.length > 0 && <span className="line-clamp-2" title={lv.titles.join(", ")}>Chức danh có: {lv.titles.join(", ")}</span>}
                    {lv.bands.length > 0 && <span className="block">Band: {lv.bands.join(", ")}</span>}
                    {lv.departments.length > 0 && <span className="block">Phòng ban: {lv.departments.join(", ")}</span>}
                    {isPlain(lv) && <span className="block">Mọi chức danh không khớp hàng khác</span>}
                  </span>
                </th>
                {m.devices.map((d, c) => {
                  const cell = m.cells[r]?.[c] ?? emptyCell();
                  const options = tiersFor(d, tiers);
                  return (
                    <td key={c} className={cn("px-3 py-2 align-top transition-colors", cell.on && "bg-primary-soft/60")}>
                      <div className="flex min-h-8 items-center gap-2">
                        <label className="inline-flex cursor-pointer items-center gap-2">
                          <input
                            type="checkbox"
                            className="size-4 accent-primary"
                            checked={cell.on}
                            onChange={(e) => setCell(r, c, { on: e.target.checked })}
                            aria-label={`${lv.name}: cấp ${d.label}`}
                          />
                          <span className={cell.on ? "font-medium" : "text-muted"}>{cell.on ? "Cấp" : "Không"}</span>
                        </label>
                        {cell.on && (
                          <Select
                            aria-label={`${lv.name}: số lượng ${d.label}`}
                            className="ml-auto h-8 w-16 px-2 text-xs tabular"
                            value={cell.quantity}
                            onChange={(e) => setCell(r, c, { quantity: Number(e.target.value) })}
                          >
                            {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>×{n}</option>)}
                          </Select>
                        )}
                      </div>
                      {cell.on && (options.length > 0 || cell.tier) && (
                        <Select aria-label={`${lv.name}: cấu hình ${d.label}`} className="mt-1 h-8 w-full px-2 text-xs" value={cell.tier} onChange={(e) => setCell(r, c, { tier: e.target.value })}>
                          <option value="">Cấu hình bất kỳ</option>
                          {options.map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
                          {cell.tier && !options.some((t) => t.name === cell.tier) && <option value={cell.tier}>{cell.tier}</option>}
                        </Select>
                      )}
                      {cell.on && (options.length > 0 || cell.reuse_only) && (
                        <label className="mt-1 flex cursor-pointer items-center gap-1.5 text-xs" title="Chỉ lấy máy thu hồi còn trong kho; kho không có thì chờ, không đề xuất mua mới.">
                          <input
                            type="checkbox"
                            className="size-3.5 accent-primary"
                            checked={cell.reuse_only}
                            onChange={(e) => setCell(r, c, { reuse_only: e.target.checked })}
                            aria-label={`${lv.name}: ${d.label} chỉ tận dụng máy cũ trong kho, không mua mới`}
                          />
                          <Recycle className="size-3.5 text-muted" aria-hidden="true" />
                          <span className={cell.reuse_only ? "font-medium" : "text-muted"}>Chỉ máy cũ</span>
                        </label>
                      )}
                    </td>
                  );
                })}
                <td />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={() => setEditLevel("new")}><Plus className="size-4" aria-hidden="true" />Thêm cấp bậc</Button>
        <Button onClick={() => setEditDevice("new")}><Plus className="size-4" aria-hidden="true" />Thêm thiết bị</Button>
        <Button variant="ghost" className="ml-auto" onClick={() => setPresetOpen(true)}><LayoutGrid className="size-4" aria-hidden="true" />Nạp ma trận mẫu</Button>
      </div>
      <Dialog
        open={presetOpen}
        onClose={() => setPresetOpen(false)}
        size="sm"
        title="Nạp ma trận mẫu?"
        description="Thay ma trận đang soạn bằng mẫu 5 cấp bậc × 9 thiết bị (Intern / Vendor, Band 1–6, Band 4–6 kỹ thuật, Band 7–9, Band 10 trở lên). Sửa lại band cho đúng cách HR ghi trong RTR rồi mới lưu; chưa lưu thì “Hoàn tác thay đổi” vẫn quay lại được."
        footer={
          <>
            <Button onClick={() => setPresetOpen(false)}>Huỷ</Button>
            <Button variant="primary" onClick={() => { onChange(structuredClone(PRESET)); setPresetOpen(false); }}>Nạp mẫu</Button>
          </>
        }
      />
      {(overlap.length > 0 || fallback.length > 1) && (
        <p role="status" className="rounded-sm bg-waiting-soft px-3 py-2 text-sm text-pretty">
          {overlap.length > 0 && <>“{overlap.join("”, “")}” nằm ở nhiều hàng – chức danh khớp sẽ vào hàng đứng trước. </>}
          {fallback.length > 1 && <>Chỉ một hàng được để trống cả chức danh, band và phòng ban (hàng mặc định).</>}
        </p>
      )}
      {editLevel !== null && (
        <LevelDialog
          level={editLevel === "new" ? null : m.levels[editLevel]!}
          others={m.levels.filter((_, i) => i !== editLevel).map((x) => x.name)}
          position={editLevel === "new" ? m.levels.length : editLevel}
          onClose={() => setEditLevel(null)}
          onSave={(lv, pos) => {
            const next = editLevel === "new" ? addLevel(m, lv) : { ...m, levels: m.levels.map((x, i) => (i === editLevel ? lv : x)) };
            onChange(moveLevel(next, editLevel === "new" ? m.levels.length : editLevel, pos));
            setEditLevel(null);
          }}
          onRemove={editLevel === "new" ? undefined : () => { onChange(removeLevel(m, editLevel)); setEditLevel(null); }}
        />
      )}
      {editDevice !== null && (
        <DeviceDialog
          device={editDevice === "new" ? null : m.devices[editDevice]!}
          others={m.devices.filter((_, i) => i !== editDevice).map((x) => x.label)}
          position={editDevice === "new" ? m.devices.length : editDevice}
          onClose={() => setEditDevice(null)}
          onSave={(d, pos) => {
            const next = editDevice === "new" ? addDevice(m, d) : { ...m, devices: m.devices.map((x, i) => (i === editDevice ? d : x)) };
            onChange(moveDevice(next, editDevice === "new" ? m.devices.length : editDevice, pos));
            setEditDevice(null);
          }}
          onRemove={editDevice === "new" ? undefined : () => { onChange(removeDevice(m, editDevice)); setEditDevice(null); }}
        />
      )}
    </div>
  );
}

function LevelDialog({ level, others, position, onClose, onSave, onRemove }: { level: MatrixLevel | null; others: string[]; position: number; onClose: () => void; onSave: (lv: MatrixLevel, pos: number) => void; onRemove?: () => void }) {
  const [pos, setPos] = useState(position);
  const [name, setName] = useState(level?.name ?? "");
  const [group, setGroup] = useState(level?.group ?? "");
  const [titles, setTitles] = useState((level?.titles ?? []).join(", "));
  const [bands, setBands] = useState((level?.bands ?? []).join(", "));
  const [depts, setDepts] = useState((level?.departments ?? []).join(", "));
  const [licenses, setLicenses] = useState((level?.license_skus ?? []).map((sku, i) => ({ sku, name: level?.license_names?.[i] ?? "" })));
  const [software, setSoftware] = useState((level?.software ?? []).join(", "));
  const [touched, setTouched] = useState(false);
  const kept = licenses.filter((l) => l.sku.trim());
  const skusOk = kept.every((l) => isGuid(l.sku)) && new Set(kept.map((l) => l.sku.trim().toLowerCase())).size === kept.length;
  const save = () => {
    setTouched(true);
    if (!name.trim() || !skusOk) return;
    onSave(
      { name: name.trim(), group: group.trim(), titles: list(titles), bands: list(bands), departments: list(depts),
        license_skus: kept.map((l) => l.sku.trim()), license_names: kept.map((l) => l.name.trim()), software: list(software) },
      pos,
    );
  };
  return (
    <Dialog
      open
      onClose={onClose}
      title={level ? `Sửa cấp bậc “${level.name}”` : "Thêm cấp bậc"}
      footer={
        <>
          {onRemove && <Button variant="ghost" className="mr-auto" onClick={onRemove}><Trash2 className="size-4" aria-hidden="true" />Xoá hàng</Button>}
          <Button onClick={onClose}>Huỷ</Button>
          <Button variant="primary" onClick={save}>Lưu</Button>
        </>
      }
    >
      <div className="grid gap-4">
        <Field label="Tên cấp bậc" required error="Nhập tên, vd. Quản lý." showError={touched && !name.trim()} hint="Tối đa 32 ký tự – IT chọn theo tên này khi cần đặt tay cho một nhân viên.">
          <Input value={name} maxLength={32} onChange={(e) => setName(e.target.value)} placeholder="Quản lý" />
        </Field>
        <Field label="Nhóm người dùng tham chiếu">
          <Input value={group} maxLength={200} onChange={(e) => setGroup(e.target.value)} placeholder="Manager / Senior Manager / Director" />
        </Field>
        <Field label="Từ khoá trong chức danh" hint="Chức danh trong request RTR chứa một từ khoá là vào hàng này (nguyên từ, không phân biệt hoa thường, dấu). Cách nhau dấu phẩy, vd. Manager, Director, Trưởng phòng. Khớp nhiều hàng thì từ khoá dài hơn thắng – “Senior Director” hơn “Director”.">
          <Input value={titles} onChange={(e) => setTitles(e.target.value)} placeholder="Manager, Director, Trưởng phòng" />
        </Field>
        <Field label="Phòng ban" hint="Có từ khoá: chỉ khi nhân viên thuộc các phòng ban này. Không từ khoá: mọi chức danh của các phòng ban này (vd. nhân viên kỹ thuật IT / DATA). Để trống cả hai ô = hàng mặc định cho mọi chức danh còn lại.">
          <Input value={depts} onChange={(e) => setDepts(e.target.value)} placeholder="IT, DATA" />
        </Field>
        <Field label="Band trong RTR (tuỳ chọn)" hint="Chỉ khi HR có ghi band: đúng như dòng Band của RTR, cách nhau dấu phẩy.">
          <Input value={bands} onChange={(e) => setBands(e.target.value)} />
        </Field>
        <fieldset>
          <legend className="mb-1 flex items-center gap-1 text-sm font-medium">
            License M365
            <HelpTip title="License M365">
              <span className="block">Lấy SKU ID ở Microsoft 365 admin center → Billing → Licenses, hoặc nút Kiểm tra kết nối Microsoft Graph.</span>
              <span className="block">SKU là GUID, vd. 6fd2c87f-b296-42f0-b197-1e91e994b900. Tên hiển thị chỉ để dễ đọc.</span>
            </HelpTip>
          </legend>
          <ul className="space-y-2">
            {licenses.map((l, i) => {
              const upd = (patch: Partial<typeof l>) => setLicenses(licenses.map((x, j) => (j === i ? { ...x, ...patch } : x)));
              const dup = l.sku.trim() !== "" && licenses.findIndex((x) => x.sku.trim().toLowerCase() === l.sku.trim().toLowerCase()) !== i;
              return (
                <li key={i} className="grid items-start gap-2 sm:grid-cols-[3fr_2fr_auto]">
                  <Field label="SKU ID" error={dup ? "SKU bị trùng." : "SKU phải là GUID."} showError={touched && l.sku.trim() !== "" && (!isGuid(l.sku) || dup)}>
                    <Input value={l.sku} className="font-mono" onChange={(e) => upd({ sku: e.target.value })} placeholder="00000000-0000-0000-0000-000000000000" />
                  </Field>
                  <Field label="Tên hiển thị">
                    <Input value={l.name} maxLength={100} onChange={(e) => upd({ name: e.target.value })} placeholder="Microsoft 365 E3" />
                  </Field>
                  <Button size="icon" variant="ghost" className="mt-6" aria-label={`Bỏ license ${i + 1}`} onClick={() => setLicenses(licenses.filter((_, j) => j !== i))}>
                    <Trash2 className="size-4" aria-hidden="true" />
                  </Button>
                </li>
              );
            })}
          </ul>
          <Button className="mt-2" disabled={licenses.length >= 10} onClick={() => setLicenses([...licenses, { sku: "", name: "" }])}>
            <Plus className="size-4" aria-hidden="true" />Thêm license
          </Button>
        </fieldset>
        <Field label="Bộ Office tools" hint="Phần mềm cài cho cấp bậc này, cách nhau dấu phẩy, vd. Teams, Outlook, Excel. Không phải thiết bị.">
          <Input value={software} onChange={(e) => setSoftware(e.target.value)} placeholder="Teams, Outlook, Excel" />
        </Field>
        <PositionField label="Vị trí hàng" others={others} value={pos} onChange={setPos} />
      </div>
    </Dialog>
  );
}

function DeviceDialog({ device, others, position, onClose, onSave, onRemove }: { device: MatrixDevice | null; others: string[]; position: number; onClose: () => void; onSave: (d: MatrixDevice, pos: number) => void; onRemove?: () => void }) {
  const [pos, setPos] = useState(position);
  const [d, setD] = useState<Omit<MatrixDevice, "product_types"> & { product_types: string }>({
    label: device?.label ?? "",
    product_types: (device?.product_types ?? []).join(", "),
    product_contains: device?.product_contains ?? "",
    catalog_name: device?.catalog_name ?? "",
    note: device?.note ?? "",
  });
  const [touched, setTouched] = useState(false);
  const types = list(d.product_types);
  const ok = d.label.trim() && types.length > 0;
  const save = () => { setTouched(true); if (ok) onSave({ ...d, label: d.label.trim(), product_types: types }, pos); };
  return (
    <Dialog
      open
      onClose={onClose}
      title={device ? `Sửa thiết bị “${device.label}”` : "Thêm thiết bị"}
      footer={
        <>
          {onRemove && <Button variant="ghost" className="mr-auto" onClick={onRemove}><Trash2 className="size-4" aria-hidden="true" />Xoá cột</Button>}
          <Button onClick={onClose}>Huỷ</Button>
          <Button variant="primary" onClick={save}>Lưu</Button>
        </>
      }
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Tên thiết bị" required error="Nhập tên, vd. Màn hình." showError={touched && !d.label.trim()}>
          <Input value={d.label} maxLength={100} onChange={(e) => setD({ ...d, label: e.target.value })} placeholder="Màn hình" />
        </Field>
        <Field label="Loại tài sản SDP" required error="Nhập ít nhất một product type." showError={touched && types.length === 0} hint="Product type trên SDP, cách nhau dấu phẩy.">
          <Input value={d.product_types} onChange={(e) => setD({ ...d, product_types: e.target.value })} placeholder="Monitor" />
        </Field>
        <Field label="Model chứa (tuỳ chọn)" hint="Lọc tài sản trong kho theo tên model.">
          <Input value={d.product_contains} maxLength={100} onChange={(e) => setD({ ...d, product_contains: e.target.value })} placeholder='24"' />
        </Field>
        <Field label="Tên trong bảng giá" hint="Điền sẵn khi đề xuất mua (cấu hình có tên riêng thì dùng tên đó).">
          <Input value={d.catalog_name} maxLength={300} onChange={(e) => setD({ ...d, catalog_name: e.target.value })} />
        </Field>
        <Field label="Ghi chú chính sách" className="sm:col-span-2" hint="Hiện dưới tên cột, vd. “Theo nhu cầu công việc – cấp qua Adhoc”.">
          <Input value={d.note} maxLength={300} onChange={(e) => setD({ ...d, note: e.target.value })} />
        </Field>
        <PositionField label="Vị trí cột" others={others} value={pos} onChange={setPos} />
      </div>
    </Dialog>
  );
}

/** Danh mục cấu hình tham chiếu: the minimum CPU / RAM / storage each tier stands for. */
export function TiersEditor({ value, onChange, used }: { value: DeviceTier[]; onChange: (t: DeviceTier[]) => void; used: Set<string> }) {
  const upd = (i: number, patch: Partial<DeviceTier>) => onChange(value.map((t, j) => (j === i ? { ...t, ...patch } : t)));
  return (
    <div className="space-y-3">
      <div className="relative overflow-x-auto rounded-md border border-line" tabIndex={0} role="region" aria-label="Bảng cấu hình tham chiếu, cuộn ngang khi hẹp">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">Cấu hình PC / laptop tham chiếu</caption>
          <thead>
            <tr className="bg-surface-2 text-left">
              {["Cấu hình", "CPU tối thiểu", "RAM", "Ổ cứng", "Mục đích sử dụng", "Tên trong bảng giá"].map((h) => (
                <th key={h} scope="col" className="border-b border-line px-2 py-2 font-medium">{h}</th>
              ))}
              <th scope="col" className="border-b border-line px-2 py-2"><span className="sr-only">Xoá</span></th>
            </tr>
          </thead>
          <tbody>
            {value.map((t, i) => (
              <tr key={i} className="border-b border-line last:border-b-0 align-top">
                <td className="min-w-52 px-2 py-1.5"><Input aria-label={`Tên cấu hình ${i + 1}`} value={t.name} maxLength={100} onChange={(e) => upd(i, { name: e.target.value })} className="font-medium" /></td>
                <td className="min-w-96 px-2 py-1.5"><Input aria-label={`CPU của ${t.name}`} value={t.cpu} maxLength={200} onChange={(e) => upd(i, { cpu: e.target.value })} /></td>
                <td className="w-24 min-w-24 px-2 py-1.5"><Input aria-label={`RAM của ${t.name}`} value={t.ram} maxLength={50} onChange={(e) => upd(i, { ram: e.target.value })} /></td>
                <td className="w-32 min-w-32 px-2 py-1.5"><Input aria-label={`Ổ cứng của ${t.name}`} value={t.storage} maxLength={50} onChange={(e) => upd(i, { storage: e.target.value })} /></td>
                <td className="min-w-80 px-2 py-1.5"><Input aria-label={`Mục đích của ${t.name}`} value={t.description} maxLength={300} onChange={(e) => upd(i, { description: e.target.value })} /></td>
                <td className="min-w-48 px-2 py-1.5"><Input aria-label={`Tên trong bảng giá của ${t.name}`} value={t.catalog_name} maxLength={300} onChange={(e) => upd(i, { catalog_name: e.target.value })} /></td>
                <td className="px-2 py-1.5">
                  <Button
                    size="icon"
                    variant="ghost"
                    disabled={used.has(t.name)}
                    title={used.has(t.name) ? "Đang dùng trong ma trận – bỏ chọn ở ma trận trước" : undefined}
                    aria-label={`Xoá cấu hình ${t.name}`}
                    onClick={() => onChange(value.filter((_, j) => j !== i))}
                  >
                    <Trash2 className="size-4" aria-hidden="true" />
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Button onClick={() => onChange([...value, { name: "", cpu: "", ram: "", storage: "", description: "", catalog_name: "" }])}>
        <Plus className="size-4" aria-hidden="true" />Thêm cấu hình
      </Button>
    </div>
  );
}
