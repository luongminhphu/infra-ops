import { useState } from "react";
import { Copy, RotateCcw } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/core/ui/button";
import { Panel } from "@/core/ui/feedback";
import { cn } from "@/core/lib/cn";
import type { GrantType, TypeKey } from "./grantsShared";
import { TypeBadge } from "./GrantsMatrix";

// A first "Có" gives the type; five "Không" end in the exception (over standard).
const QUESTIONS: { text: string; type: TypeKey }[] = [
  { text: "Người nhận là nhân sự mới, có RTR đã duyệt?", type: "onboarding" },
  { text: "Do điều chuyển phòng ban hoặc đổi chức danh (có quyết định của HR)?", type: "transfer" },
  { text: "Thay cho thiết bị đang dùng bị hỏng hoặc mất?", type: "replacement" },
  { text: "Người nhận ngoài diện cấp laptop theo chuẩn và chỉ cần máy cũ còn tốt?", type: "utilization" },
  { text: "Sau khi cấp, người dùng vẫn trong chuẩn cấp bậc (không vượt số lượng / cấu hình)?", type: "adhoc" },
];

export function GrantsClassify({ types }: { types: GrantType[] }) {
  const [answers, setAnswers] = useState<boolean[]>([]);
  const yesAt = answers.indexOf(true);
  const done = yesAt >= 0 || answers.length === QUESTIONS.length;
  const resultKey: TypeKey | null = yesAt >= 0 ? QUESTIONS[yesAt]!.type : answers.length === QUESTIONS.length ? "exception" : null;
  const result = types.find((t) => t.key === resultKey);

  const copy = async () => {
    if (!result) return;
    const text = [
      `Loại cấp phát: ${result.name}`,
      "Phê duyệt:",
      ...result.approvals.map((a, i) => `${i + 1}. ${a.label}`),
      "Thu trước khi bàn giao:",
      ...result.evidence.map((e) => `- ${e.label}`),
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      toast.success("Đã sao chép checklist");
    } catch {
      toast.error("Không sao chép được. Hãy chọn và sao chép thủ công.");
    }
  };

  return (
    <div className="space-y-4">
      <Panel
        title="Câu hỏi"
        description="Câu đầu tiên trả lời “Có” là loại của yêu cầu."
        actions={
          <Button size="sm" onClick={() => setAnswers([])}>
            <RotateCcw className="size-4" aria-hidden="true" />
            Làm lại
          </Button>
        }
      >
        <ol className="space-y-2">
          {QUESTIONS.map((q, i) => {
            const active = !done && i === answers.length;
            const answered = i < answers.length;
            return (
              <li key={q.type} className={cn("flex flex-wrap items-center gap-3 rounded-md border px-3 py-2", active ? "border-primary" : "border-line", !active && !answered && "opacity-60")}>
                <span className={cn("flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold", active ? "bg-primary text-on-primary" : "bg-surface-2")}>{i + 1}</span>
                <span className="min-w-0 flex-1">{q.text}</span>
                {active && (
                  <span className="flex gap-2">
                    <Button size="sm" variant="primary" aria-label={`Có: ${q.text}`} onClick={() => setAnswers([...answers, true])}>Có</Button>
                    <Button size="sm" aria-label={`Không: ${q.text}`} onClick={() => setAnswers([...answers, false])}>Không</Button>
                  </span>
                )}
                {answered && <span className="font-medium">{answers[i] ? "Có" : "Không"}</span>}
              </li>
            );
          })}
        </ol>
      </Panel>

      {result && (
        <div role="status">
          <Panel title={`Kết quả: ${result.name}`} actions={<TypeBadge t={result} />} bodyClassName="space-y-4">
            <div className="grid grid-cols-[repeat(auto-fit,minmax(240px,1fr))] gap-4">
              <div>
                <h3 className="mb-1.5 text-sm font-semibold text-muted">Phê duyệt</h3>
                <ol className="list-decimal pl-5">{result.approvals.map((a) => <li key={a.key}>{a.label}</li>)}</ol>
                {result.escalation && <p className="mt-1 text-xs text-waiting">{result.escalation}</p>}
              </div>
              <div>
                <h3 className="mb-1.5 text-sm font-semibold text-muted">Thu trước khi bàn giao</h3>
                <ul className="list-disc pl-5">{result.evidence.map((e) => <li key={e.key}>{e.label}</li>)}</ul>
              </div>
            </div>
            <Button onClick={copy}>
              <Copy className="size-4" aria-hidden="true" />
              Sao chép checklist
            </Button>
          </Panel>
        </div>
      )}
    </div>
  );
}
