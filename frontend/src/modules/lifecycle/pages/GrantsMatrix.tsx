import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Check, ChevronRight, CircleCheck, Gem, Grid3x3, Laptop, Pencil, Table2, TriangleAlert, X, Zap } from "lucide-react";
import { useAuth } from "@/core/auth/AuthProvider";
import { cn } from "@/core/lib/cn";
import { Button } from "@/core/ui/button";
import { EmptyState, Panel } from "@/core/ui/feedback";
import { HelpTip } from "@/core/ui/help-tip";
import { isValuable, toneOf, type GrantPolicy, type GrantType, type PolicyOut, type Tone } from "./grantsShared";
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
  const [sel, setSel] = useState(policy.types[0]?.key ?? "");
  const [editing, setEditing] = useState(false);
  const [levels, setLevels] = useState(false);
  const [table, setTable] = useState(false);
  const detail = useRef<HTMLDivElement>(null);
  // Bumped only by a user pick (not on first render), so the detail is brought into view and announced by focusing its heading.
  const [picked, setPicked] = useState(0);
  const pick = (key: string) => {
    setSel(key);
    setPicked((n) => n + 1);
  };
  useEffect(() => {
    if (picked === 0) return;
    const h = detail.current?.querySelector("h2");
    if (!h) return;
    h.tabIndex = -1;
    // At 2xl the detail sits beside the diagram (sticky) and is already in view: focus it without moving the page.
    // Below 2xl it sits under the diagram: bring its heading to the top and focus it.
    const side = window.matchMedia?.("(min-width: 1536px)").matches ?? false;
    h.focus({ preventScroll: true });
    if (!side) h.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [picked]);
  const t: GrantType | undefined = policy.types.find((x) => x.key === sel) ?? policy.types[0];
  const tone = toneOf(policy.contexts, t?.context);
  const ctx = policy.contexts.find((c) => c.key === t?.context);

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="min-w-0 max-w-3xl text-sm text-muted text-pretty">
          Đi theo các câu hỏi từ trên xuống để ra tình huống cấp phát. Bấm một tình huống để xem quy trình, người duyệt và bằng chứng.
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

      <div className="grid items-start gap-4 2xl:grid-cols-[minmax(0,1fr)_26rem]">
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
        <GrantsTree policy={policy} selected={t?.key ?? ""} onSelect={pick} onOpenMatrix={() => setLevels(true)} />
      </Panel>
      {t && (
        <div ref={detail} className="min-w-0 scroll-mt-4 2xl:sticky 2xl:top-4 2xl:max-h-[calc(100dvh-2rem)] 2xl:self-start 2xl:overflow-y-auto">
        <Panel
          title={
            <span className="inline-flex flex-wrap items-center gap-2">
              <TypeBadge code={t.code} name={t.name} tone={tone} />
              {ctx && <span className="text-sm font-normal text-muted">Ngữ cảnh {ctx.name}</span>}
            </span>
          }
          description={t.summary ? <span className="text-pretty">{`Áp dụng khi: ${t.summary}`}</span> : undefined}
          bodyClassName="space-y-4"
        >
          <div>
            <h3 className="mb-1.5 text-sm font-semibold text-muted">
              Quy trình
              <HelpTip title="Thuật ngữ">
                <span className="block"><strong>RTR</strong>: request tuyển dụng / thuyên chuyển / nghỉ việc do HR tạo trên ServiceDesk Plus.</span>
                <span className="block"><strong>FAD</strong>: phòng Tài chính – Kế toán: rà soát ngân sách và xác nhận thanh toán; không phải cấp duyệt.</span>
                <span className="block"><strong>TSCĐ</strong>: tài sản cố định; "Sổ TSCĐ" là sổ Finance ghi nhận tài sản.</span>
                <span className="block"><strong>Green Policy</strong>: thay thế thiết bị theo Green Policy của công ty.</span>
              </HelpTip>
            </h3>
            <ol aria-label="Quy trình" className="flex flex-wrap items-center gap-1.5">
              {t.steps.map((s, i) => (
                <li key={i} className="flex items-center gap-1.5">
                  <span className={cn("inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5", /duyệt|fad/i.test(s) ? cn(tone.bg, "border-transparent") : "border-line bg-surface-2")}>
                    <span className="tabular text-xs text-muted">{i + 1}</span>
                    {s}
                  </span>
                  {i < t.steps.length - 1 && <ChevronRight className="size-4 shrink-0 text-muted" aria-hidden="true" />}
                </li>
              ))}
              {t.steps.length === 0 && <li className="text-muted">Chưa khai báo quy trình.</li>}
            </ol>
          </div>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,16rem),1fr))] gap-4">
            <div className="space-y-1.5">
              <h3 className="text-sm font-semibold text-muted">Phê duyệt</h3>
              {t.approvals.length === 0 ? (
                <p className="flex items-center gap-1.5 text-done">
                  <CircleCheck className="size-4" aria-hidden="true" />
                  Không cần phê duyệt mua sắm
                </p>
              ) : (
                <ol className="list-decimal pl-5">{t.approvals.map((a) => <li key={a.key}>{a.label}</li>)}</ol>
              )}
              {t.self_approval && (
                <p className="flex items-start gap-2 rounded-sm bg-waiting-soft px-2.5 py-2 text-sm text-waiting">
                  <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  {t.self_approval}
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <h3 className="text-sm font-semibold text-muted">Bằng chứng bắt buộc</h3>
              <ul className="space-y-1.5">
                {t.evidence.map((e) => (
                  <li key={e.key} className="flex items-start gap-2">
                    <CircleCheck className="mt-0.5 size-4 shrink-0 text-done" aria-hidden="true" />
                    <span>
                      {e.label}
                      {e.auto !== "none" && <span className="ml-1.5 inline-flex items-center gap-0.5 rounded-full bg-surface-2 px-1.5 text-xs text-muted"><Zap className="size-3" aria-hidden="true" />Tự động</span>}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
            <dl className="space-y-2">
              {(
                [
                  ["Ghi chú vận hành", t.note],
                  ["Nguồn thiết bị", t.source],
                  ["Sổ TSCĐ (Finance)", t.fa_impact],
                  ["Người yêu cầu", t.requester],
                  ["Căn cứ cấp", t.basis],
                ] as const
              )
                .filter(([, v]) => v)
                .map(([k, v]) => (
                  <div key={k}>
                    <dt className="text-sm font-semibold text-muted">{k}</dt>
                    <dd>{v}</dd>
                  </div>
                ))}
            </dl>
          </div>
        </Panel>
        </div>
      )}
      </div>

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
        <div id="grants-table">{table && <MatrixTable policy={policy} selected={t?.key ?? ""} onSelect={pick} />}</div>
      </Panel>

      {editing && <GrantsEditor data={data} onClose={() => setEditing(false)} />}
      <GrantsLevelMatrix open={levels} onClose={() => setLevels(false)} policy={policy} matrix={data.level_matrix} />
    </div>
  );
}

const approval = (t: GrantType, i: number) => t.approvals[i]?.label;

/** Rows = situations grouped by context, columns = what each one needs (conditions, approvals, steps, evidence). */
function MatrixTable({ policy, selected, onSelect }: { policy: GrantPolicy; selected: string; onSelect: (key: string) => void }) {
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
                    <button type="button" aria-pressed={selected === x.key} onClick={() => onSelect(x.key)} className={cn("cursor-pointer rounded-full px-2 font-semibold", tone.fg, tone.bg)}>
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
