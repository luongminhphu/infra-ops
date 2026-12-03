import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, Pencil } from "lucide-react";
import { api } from "@/core/api/client";
import { useAuth } from "@/core/auth/AuthProvider";
import { buttonVariants } from "@/core/ui/button";
import { FlaskConical } from "lucide-react";
import { ErrorState, LoadingRows, PageHeader, Panel } from "@/core/ui/feedback";
import { Field, Select } from "@/core/ui/field";
import { formatDate } from "@/core/lib/format";
import { getGuide, type Fact, type GuideVersionInfo } from "../api";
import { Mindmap } from "../Mindmap";
import { RunPanel } from "../Run";
import { StepView } from "../StepView";

export function GuidePage() {
  const { id = "" } = useParams();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const version = params.get("v") ?? "published";
  const q = useQuery({ queryKey: ["playbook", "guide", id, version], queryFn: () => getGuide(id, version) });
  const history = useQuery({ queryKey: ["playbook", "versions", id], queryFn: () => api<GuideVersionInfo[]>(`/api/playbook/guides/${id}/versions`) });
  const facts = useQuery({ queryKey: ["playbook", "facts"], queryFn: () => api<Fact[]>("/api/playbook/facts"), staleTime: Infinity });
  const [selected, setSelected] = useState<string | null>(null);
  const [path, setPath] = useState<Set<string>>(new Set());
  const g = q.data;
  const wanted = params.get("step"); // from a Job's "Hướng dẫn trong Playbook"
  useEffect(() => {
    if (g) setSelected((s) => (s && g.tree.nodes[s] ? s : wanted && g.tree.nodes[wanted] ? wanted : g.tree.root));
  }, [g, wanted]);

  const back = (
    <Link to="/playbook" className="mb-2 inline-flex items-center gap-1 text-sm text-muted hover:text-ink">
      <ChevronLeft className="size-4" aria-hidden="true" />Infra Playbook
    </Link>
  );
  if (q.isLoading) return <>{back}<LoadingRows rows={8} /></>;
  if (q.isError || !g) return <>{back}<ErrorState error={q.error} onRetry={() => q.refetch()} /></>;
  const node = selected ? g.tree.nodes[selected] : undefined;
  // The guide's Job steps name the workflow; one kind -> filter the request list by it, otherwise no kind.
  const kinds = new Set(Object.values(g.tree.nodes).flatMap((n) => (n.job ? [n.job.workflow.replace("lifecycle.", "")] : [])));
  const kind = kinds.size === 1 && ["onboard", "offboard", "transfer", "title_change"].includes([...kinds][0]!) ? [...kinds][0] : "";
  const dryRun = (
    <Link to={`/lifecycle/requests?dry_run=1${kind ? `&kind=${kind}` : ""}`} className={buttonVariants({})}>
      <FlaskConical className="size-4" aria-hidden="true" />Chạy thử với một request
    </Link>
  );
  return (
    <>
      <nav aria-label="Đường dẫn">{back}</nav>
      <PageHeader
        title={g.title}
        description={
          <>
            {g.description && <span className="block">{g.description}</span>}
            <span className="block">Phiên bản {g.version} · xuất bản {formatDate(g.published_at)}{g.published_by ? ` bởi ${g.published_by}` : ""}. Bấm vào từng bước trên sơ đồ để đọc hướng dẫn.</span>
          </>
        }
        actions={
          <span className="inline-flex flex-wrap gap-2">
            {kinds.size > 0 && can("core.workflow.dry_run") && can("lifecycle.job.execute") && can("lifecycle.job.view_all") && can("lifecycle.reconciliation.view") && dryRun}
            {can("playbook.guides.edit") && <Link to={`/playbook/${id}/edit`} className={buttonVariants({})}><Pencil className="size-4" aria-hidden="true" />Soạn</Link>}
          </span>
        }
      />
      {can("playbook.guides.edit") && (history.data?.length ?? 0) > 1 && (
        <Field label="Phiên bản" className="mb-3 w-64">
          <Select value={version === "published" ? String(g.version) : version} onChange={(e) => setParams(e.target.value === String(g.published_version) ? {} : { v: e.target.value }, { replace: true })}>
            {history.data!.map((v) => <option key={v.version} value={v.version}>{`Phiên bản ${v.version} – ${formatDate(v.published_at)}${v.version === g.published_version ? " (đang dùng)" : ""}`}</option>)}
          </Select>
        </Field>
      )}
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_400px]">
        <Mindmap tree={g.tree} selected={selected} onSelect={setSelected} label={`Sơ đồ ${g.title}`} path={path} />
        <div className="space-y-4 xl:sticky xl:top-4 xl:self-start">
          <Panel title={node?.title ?? "Chọn một bước"}>
            {node && <StepView tree={g.tree} node={node} facts={facts.data ?? []} onSelect={setSelected} />}
          </Panel>
          {version === "published" && can("playbook.guides.run") && <RunPanel guideId={id} tree={g.tree} version="published" onPath={setPath} onSelect={setSelected} />}
        </div>
      </div>
    </>
  );
}
