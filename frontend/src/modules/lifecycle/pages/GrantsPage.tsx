import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { api } from "@/core/api/client";
import { ErrorState, LoadingRows, PageHeader } from "@/core/ui/feedback";
import { HelpTip } from "@/core/ui/help-tip";
import { Tabs } from "@/core/ui/tabs";
import { API, POLICY_KEY, type PolicyOut } from "./grantsShared";
import { GrantsClassify } from "./GrantsClassify";
import { GrantsMatrix } from "./GrantsMatrix";
import { GrantsReconcile } from "./GrantsReconcile";

const TABS = [
  { key: "matrix", label: "Ma trận" },
  { key: "classify", label: "Phân loại nhanh" },
  { key: "reconcile", label: "Đối soát" },
] as const;

export function GrantsPage() {
  const [params, setParams] = useSearchParams();
  const tab = TABS.find((t) => t.key === params.get("tab"))?.key ?? "matrix";
  const policy = useQuery({ queryKey: POLICY_KEY, queryFn: () => api<PolicyOut>(`${API}/policy`) });
  const types = policy.data?.policy.types;
  return (
    <>
      <PageHeader
        title="Ma trận loại cấp phát"
        description={
          <>
            Mỗi yêu cầu cấp thiết bị thuộc đúng một loại; loại quyết định ai duyệt, bằng chứng nào bắt buộc và sổ TSCĐ thay đổi ra sao.
            <HelpTip title="Cách dùng trang này">
              <span className="block">Ma trận: xem (và Manager sửa) quy định cho từng loại cấp phát.</span>
              <span className="block">Phân loại nhanh: trả lời vài câu Có / Không để biết yêu cầu thuộc loại nào.</span>
              <span className="block">Đối soát: mỗi lần bàn giao / thu hồi trong tháng; IT phân loại và xác nhận bằng chứng, Finance đánh dấu đã đối soát.</span>
            </HelpTip>
          </>
        }
      />
      {policy.isLoading && <LoadingRows />}
      {policy.isError && <ErrorState error={policy.error} onRetry={() => policy.refetch()} />}
      {types && (
        <Tabs
          label="Ma trận loại cấp phát"
          value={tab}
          tabs={[...TABS]}
          onChange={(k) => setParams(k === "matrix" ? {} : { tab: k }, { replace: false })}
        >
          {tab === "matrix" && <GrantsMatrix types={types} />}
          {tab === "classify" && <GrantsClassify types={types} />}
          {tab === "reconcile" && <GrantsReconcile types={types} />}
        </Tabs>
      )}
    </>
  );
}
