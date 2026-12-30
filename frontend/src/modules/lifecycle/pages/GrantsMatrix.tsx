import { useState } from "react";
import { Link } from "react-router-dom";
import { Check, Gem, Grid3x3, Laptop, Pencil, Table2, TriangleAlert, X } from "lucide-react";
import { useAuth } from "@/core/auth/AuthProvider";
import { cn } from "@/core/lib/cn";
import { Button } from "@/core/ui/button";
import { EmptyState, Panel } from "@/core/ui/feedback";
import { HelpTip } from "@/core/ui/help-tip";
import { Popover } from "@/core/ui/popover";
import { isValuable, toneOf, type GrantPolicy, type GrantType, type PolicyOut, type Tone } from "./grantsShared";
import { GrantDetail } from "./GrantDetail";
import { GrantsEditor, UnknownValueWarning } from "./GrantsEditor";
import { GrantsLevelMatrix } from "./GrantsLevelMatrix";
import { GrantsTree } from "./GrantsTree";

export function TypeBadge({ code, name, tone, className }: { code?: string | null; name: string; tone: Tone; className?: string }) {
  return (
    <span className={cn("inline-flex h-6 items-center gap-1.5 rounded-full px-2 text-sm font-medium whitespace-nowrap", tone.fg, tone.bg, className)}>
      {code && <strong className="font-semibold">{code}</strong>}
      {name}
    </span>
  );
}

/** Group label of a device: icon + label, never colour alone. */
export function DeviceTag({ valuable }: { valuable: boolean | null }) {
  if (valuable === null)
    return (
      <span className="inline-flex items-center gap-1 whitespace-nowrap text-xs text-muted">
        <TriangleAlert className="size-3.5" aria-hidden="true" />
        Chưa xác định nhóm
      </span>
    );
  const Icon = valuable ? Gem : Laptop;
  return (
    <span className={cn("inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 text-xs font-medium", valuable ? "bg-mismatch-soft text-mismatch" : "bg-surface-2 text-muted")}>
      <Icon className="size-3.5" aria-hidden="true" />
      {valuable ? "Giá trị lớn" : "Thông thường"}
    </span>
  );
}

export function GrantsMatrix({ data }: { data: PolicyOut }) {
  const { can } = useAuth();
  const { policy, devices } = data;
  const [sel, setSel] = useState("");
  const [open, setOpen] = useState<{ anchor: HTMLElement } | null>(null);
  const [editing, setEditing] = useState(false);
  const [levels, setLevels] = useState(false);
  const [table, setTable] = useState(false);
  // The situation shown stays set after closing, so the bubble keeps its content while it fades out.
  const pick = (key: string, anchor: HTMLElement) => {
    setSel(key);
    setOpen(open?.anchor === anchor ? null : { anchor });
  };
  const t: GrantType | undefined = policy.types.find((x) => x.key === sel);
  const selected = open ? sel : "";
  const tone = toneOf(policy.contexts, t?.context);
  const ctx = policy.contexts.find((c) => c.key === t?.context);

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="min-w-0 max-w-3xl text-sm text-muted text-pretty">
          Đi theo các câu hỏi từ trên xuống để ra tình huống cấp phát. Bấm một tình huống để xem quy trình, người duyệt và bằng chứng.
          <HelpTip title="Thuật ngữ">
            <span className="block"><strong>RTR</strong>: request tuyển dụng / thuyên chuyển / nghỉ việc do HR tạo trên ServiceDesk Plus.</span>
            <span className="block"><strong>FAD</strong>: phòng Tài chính – Kế toán: rà soát ngân sách và xác nhận thanh toán; không phải cấp duyệt.</span>
            <span className="block"><strong>TSCĐ</strong>: tài sản cố định; "Sổ TSCĐ" là sổ Finance ghi nhận tài sản.</span>
            <span className="block"><strong>Green Policy</strong>: thay thế thiết bị theo Green Policy của công ty.</span>
          </HelpTip>
        </p>
        {can("lifecycle.grant.manage") && (
          <Button variant="secondary" onClick={() => setEditing(true)}>
            <Pencil className="size-4" aria-hidden="true" />
            Sửa ma trận
          </Button>
        )}
      </div>

      <Panel
        title="Danh mục thiết bị"
        description={
          <>
            Các cột của Ma trận cấp phát thiết bị; nhóm giá trị lớn đổi được khi sửa ma trận.
            {can("lifecycle.settings.manage") && (
              <>
                {" "}
                <Link to="/lifecycle/settings?tab=devices" className="font-medium text-primary underline">Cấu hình module › Ma trận cấp phát thiết bị</Link>
              </>
            )}
          </>
        }
      >
        {devices.length === 0 ? (
          <EmptyState icon={Laptop} title="Chưa có thiết bị nào trong Ma trận cấp phát thiết bị">
            Khai báo các cột thiết bị ở Cấu hình module để phân nhóm thiết bị cho từng dòng cấp phát.
          </EmptyState>
        ) : (
          <ul aria-label="Danh mục thiết bị" className="flex flex-wrap gap-2">
            {devices.map((d, i) => (
              <li key={d.label} className="flex items-center gap-2 rounded-md border border-line bg-surface px-2.5 py-1.5">
                <span className="tabular text-muted">{i + 1}</span>
                <strong className="font-semibold">{d.label}</strong>
                <DeviceTag valuable={isValuable(policy, d.label)} />
              </li>
            ))}
          </ul>
        )}
        {/* in the body (not the header actions) so the title never gets squeezed into a narrow column on phones */}
        <div className="mt-3">
          <Button variant="secondary" onClick={() => setLevels(true)}>
            <Grid3x3 className="size-4" aria-hidden="true" />
            Xem ma trận phân cấp nhân viên
          </Button>
        </div>
        {(data.unknown_value_devices?.length ?? 0) > 0 && <UnknownValueWarning labels={data.unknown_value_devices!} />}
      </Panel>

      <Panel
        title={
          <span className="inline-flex items-center gap-1">
            Sơ đồ phân loại
            <HelpTip title="Cách đọc sơ đồ">
              <span className="block">Mỗi làn là một ngữ cảnh; nét đứt là câu hỏi còn lại trong làn; thẻ là tình huống cấp phát.</span>
              <span className="block">Tình huống được chọn là tình huống đầu tiên (theo thứ tự trong ma trận) khớp mọi điều kiện.</span>
              <span className="block">"Bị … che": có một tình huống đứng trước (mã ghi trên thẻ) luôn khớp trước, nên tình huống này không bao giờ được chọn tự động; chỉ gán tay được.</span>
            </HelpTip>
          </span>
        }
      >
        <GrantsTree policy={policy} selected={selected} onSelect={pick} onOpenMatrix={() => setLevels(true)} />
      </Panel>
      {t && (
        <Popover
          open={open !== null}
          anchor={open?.anchor ?? null}
          onClose={() => setOpen(null)}
          title={
            <>
              <span className={cn("mr-2 inline-block rounded-full px-2 text-sm", tone.fg, tone.bg)}>{t.code}</span>
              {t.name}
            </>
          }
          description={
            <>
              {ctx && <span className="block">Ngữ cảnh {ctx.name}</span>}
              {t.summary && <span className="block">{`Áp dụng khi: ${t.summary}`}</span>}
            </>
          }
        >
          <GrantDetail type={t} tone={tone} />
        </Popover>
      )}

      <Panel
        actions={
          <Button variant="secondary" aria-expanded={table} aria-controls="grants-table" onClick={() => setTable((v) => !v)}>
            <Table2 className="size-4" aria-hidden="true" />
            {table ? "Ẩn dạng bảng" : "Xem dạng bảng"}
          </Button>
        }
        bodyClassName={table ? undefined : "hidden"}
        title={
          <span className="inline-flex items-center gap-1">
            Bảng ma trận
            <HelpTip title="Cách đọc bảng">
              <span className="block">Mỗi dòng là một tình huống; cột câu hỏi cho biết câu trả lời cần có (– là không xét).</span>
            </HelpTip>
          </span>
        }
      >
        <div id="grants-table">{table && <MatrixTable policy={policy} selected={selected} onSelect={pick} />}</div>
      </Panel>

      {editing && <GrantsEditor data={data} onClose={() => setEditing(false)} />}
      <GrantsLevelMatrix open={levels} onClose={() => setLevels(false)} policy={policy} matrix={data.level_matrix} />
    </div>
  );
}

const approval = (t: GrantType, i: number) => t.approvals[i]?.label;

/** Rows = situations grouped by context, columns = what each one needs (conditions, approvals, steps, evidence). */
function MatrixTable({ policy, selected, onSelect }: { policy: GrantPolicy; selected: string; onSelect: (key: string, anchor: HTMLElement) => void }) {
  const cols = 7 + policy.questions.length;
  const none = (label: string) => (
    <>
      <span aria-hidden="true">–</span>
      <span className="sr-only">{label}</span>
    </>
  );
  return (
    <div role="region" aria-label="Bảng ma trận cấp phát" tabIndex={0} className="relative max-w-full overflow-x-auto">
      <table className="w-full min-w-[84rem] border-collapse text-left text-sm">
        <caption className="sr-only">Tình huống cấp phát theo ngữ cảnh, điều kiện, phê duyệt và bằng chứng</caption>
        <thead>
          <tr className="border-b border-line-strong">
            <th scope="col" className="px-2 py-1.5">Mã</th>
            <th scope="col" className="w-48 px-2 py-1.5">Tình huống</th>
            <th scope="col" className="px-2 py-1.5">Áp dụng khi</th>
            {policy.questions.map((x) => (
              <th key={x.key} scope="col" title={x.text} className="w-28 px-2 py-1.5 align-bottom text-xs font-medium">{x.text}</th>
            ))}
            <th scope="col" className="w-40 px-2 py-1.5">Phê duyệt cấp 1</th>
            <th scope="col" className="w-36 px-2 py-1.5">Phê duyệt cấp 2</th>
            <th scope="col" className="w-20 px-2 py-1.5">Số bước</th>
            <th scope="col" className="px-2 py-1.5">Bằng chứng</th>
          </tr>
        </thead>
        {policy.contexts.map((c) => {
          const ts = policy.types.filter((x) => x.context === c.key);
          if (ts.length === 0) return null;
          const tone = toneOf(policy.contexts, c.key);
          return (
            <tbody key={c.key}>
              <tr>
                <th scope="colgroup" colSpan={cols} className={cn("px-2 py-1.5 font-semibold", tone.fg, tone.bg)}>
                  {c.key.toUpperCase()} · {c.name}
                  {c.summary && <span className="font-normal"> – {c.summary}</span>}
                </th>
              </tr>
              {ts.map((x) => (
                <tr key={x.key} className={cn("border-b border-line align-top", selected === x.key && "bg-surface-2")}>
                  <th scope="row" className="px-2 py-1.5">
                    <button type="button" aria-haspopup="dialog" aria-expanded={selected === x.key} onClick={(e) => onSelect(x.key, e.currentTarget)} className={cn("cursor-pointer rounded-full px-2 font-semibold", tone.fg, tone.bg)}>
                      {x.code}
                    </button>
                  </th>
                  <td className="px-2 py-1.5 font-medium">{x.name}</td>
                  <td className="w-64 px-2 py-1.5 text-muted">{x.summary}</td>
                  {policy.questions.map((qu) => {
                    const w = x.when.find((y) => y.question === qu.key);
                    return (
                      <td key={qu.key} className="px-2 py-1.5">
                        {!w ? (
                          none("Không xét")
                        ) : (
                          <span className={cn("inline-flex items-center gap-1", w.answer ? "text-done" : "text-failed")}>
                            {w.answer ? <Check className="size-4" aria-hidden="true" /> : <X className="size-4" aria-hidden="true" />}
                            {w.answer ? "Có" : "Không"}
                          </span>
                        )}
                      </td>
                    );
                  })}
                  <td className="px-2 py-1.5">{approval(x, 0) ?? none("Không có")}</td>
                  <td className="px-2 py-1.5">{approval(x, 1) ?? none("Không có")}</td>
                  <td className="tabular px-2 py-1.5">{x.steps.length}</td>
                  <td className="w-64 px-2 py-1.5">{x.evidence.length === 0 ? none("Không có") : x.evidence.map((e) => e.label).join("; ")}</td>
                </tr>
              ))}
            </tbody>
          );
        })}
      </table>
    </div>
  );
}
