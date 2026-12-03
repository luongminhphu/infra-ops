import { Link } from "react-router-dom";
import { Check } from "lucide-react";
import { useAuth } from "@/core/auth/AuthProvider";
import { Dialog } from "@/core/ui/dialog";
import { isValuable, type GrantPolicy, type LevelMatrix } from "./grantsShared";
import { DeviceTag } from "./GrantsMatrix";

/** Read-only view of the Ma trận phân cấp nhân viên (edited in module settings, never here). */
export function GrantsLevelMatrix({ open, onClose, policy, matrix }: { open: boolean; onClose: () => void; policy: GrantPolicy; matrix: LevelMatrix }) {
  const { can } = useAuth();
  return (
    <Dialog open={open} onClose={onClose} size="xl" title="Ma trận phân cấp nhân viên (chỉ xem)" description="Mỗi dòng là một cấp bậc, mỗi cột là một thiết bị được cấp theo tiêu chuẩn của cấp bậc đó.">
      <div className="space-y-3">
        <div role="region" aria-label="Bảng ma trận phân cấp nhân viên" tabIndex={0} className="overflow-x-auto rounded-md border border-line">
          <table className="w-full min-w-[60rem] border-collapse text-sm">
            <caption className="sr-only">Thiết bị được cấp theo từng cấp bậc</caption>
            <thead>
              <tr className="bg-surface-2 text-left">
                <th scope="col" className="w-64 min-w-64 p-2 font-semibold">Cấp bậc</th>
                {matrix.devices.map((d) => (
                  <th key={d.label} scope="col" className="min-w-24 p-2 font-semibold">
                    <span className="block">{d.label}</span>
                    {isValuable(policy, d.label) && <DeviceTag valuable />}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {matrix.levels.map((lv, i) => {
                const extra = [lv.titles.length > 0 && `Chức danh: ${lv.titles.join(", ")}`, lv.bands.length > 0 && `Band: ${lv.bands.join(", ")}`, lv.departments.length > 0 && `Phòng ban: ${lv.departments.join(", ")}`].filter(Boolean);
                return (
                  <tr key={lv.name} className="border-t border-line align-top">
                    <th scope="row" className="w-64 min-w-64 p-2 text-left font-normal">
                      <strong className="font-semibold">{lv.name}</strong>
                      {lv.group && <span className="block text-muted">{lv.group}</span>}
                      {extra.map((x) => (
                        <span key={String(x)} className="block text-xs text-muted">{x}</span>
                      ))}
                    </th>
                    {matrix.devices.map((d, j) => {
                      const c = matrix.cells[i]?.[j];
                      return (
                        <td key={d.label} className="p-2">
                          {c?.on ? (
                            <span className="inline-flex flex-wrap items-center gap-1">
                              <Check className="size-4 text-done" aria-hidden="true" />
                              <span className="sr-only">Cấp </span>
                              <span className="tabular">×{c.quantity}</span>
                              {c.tier && <span className="text-xs text-muted">{c.tier}</span>}
                              {c.reuse_only && <span className="rounded-full bg-waiting-soft px-2 text-xs font-medium text-waiting">Chỉ máy cũ</span>}
                            </span>
                          ) : (
                            <>
                              <span aria-hidden="true" className="text-muted">–</span>
                              <span className="sr-only">Không cấp</span>
                            </>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {!matrix.saved && <p className="text-sm text-muted">Chưa lưu ma trận – đang hiển thị tiêu chuẩn mặc định.</p>}
        <p className="text-sm text-muted">
          Sửa ở{" "}
          {can("lifecycle.settings.manage") ? (
            <Link to="/lifecycle/settings?tab=devices" className="font-medium text-primary underline">Cấu hình module › Ma trận cấp phát thiết bị</Link>
          ) : (
            "Cấu hình module › Ma trận cấp phát thiết bị"
          )}
        </p>
      </div>
    </Dialog>
  );
}
