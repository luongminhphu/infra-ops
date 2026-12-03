import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { api } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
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
  const { can } = useAuth();
  const ledger = can("lifecycle.grant.classify") || can("lifecycle.grant.reconcile");
  const tabs = TABS.filter((t) => t.key !== "reconcile" || ledger);
  const tab = tabs.find((t) => t.key === params.get("tab"))?.key ?? "matrix";
  const policy = useQuery({ queryKey: POLICY_KEY, queryFn: () => api<PolicyOut>(`${API}/policy`) });
  const data = policy.data;
  return (
    <>
      <PageHeader
        title="Ma trận cấp phát tài sản"
        description={
          <>
            Mỗi yêu cầu cấp thiết bị thuộc đúng một tình huống; tình huống quyết định quy trình, ai duyệt, bằng chứng nào bắt buộc và sổ TSCĐ thay đổi ra sao.
            <HelpTip title="Cách dùng trang này">
              <span className="block">Ma trận: xem (và Manager sửa) sơ đồ và quy định cho từng tình huống cấp phát.</span>
              <span className="block">Phân loại nhanh: trả lời vài câu Có / Không để biết yêu cầu thuộc tình huống nào.</span>
              {ledger && <span className="block">Đối soát: mỗi lần bàn giao / thu hồi trong tháng; IT phân loại và xác nhận bằng chứng, Finance đánh dấu đã đối soát.</span>}
            </HelpTip>
          </>
        }
      />
      {policy.isLoading && <LoadingRows />}
      {policy.isError && <ErrorState error={policy.error} onRetry={() => policy.refetch()} />}
      {data && (
        <Tabs
          label="Ma trận cấp phát tài sản"
          value={tab}
          tabs={tabs}
          onChange={(k) => setParams(k === "matrix" ? {} : { tab: k }, { replace: false })}
        >
          {tab === "matrix" && <GrantsMatrix data={data} />}
          {tab === "classify" && <GrantsClassify data={data} />}
          {tab === "reconcile" && <GrantsReconcile policy={data.policy} />}
        </Tabs>
      )}
    </>
  );
}
