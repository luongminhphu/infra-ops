import type { LucideIcon } from "lucide-react";
import { ArrowLeftRight, Plus, Recycle, TriangleAlert, UserPlus, RefreshCw } from "lucide-react";

export type TypeKey = "onboarding" | "transfer" | "adhoc" | "replacement" | "utilization" | "exception";
export type EvidenceAuto = "none" | "request" | "handover_signed";

export interface GrantItem {
  key: string;
  label: string;
}
export interface GrantEvidence extends GrantItem {
  auto: EvidenceAuto;
}
export interface GrantType {
  key: TypeKey;
  name: string;
  summary: string;
  recipients: string;
  requester: string;
  scope: string;
  basis: string;
  approvals: GrantItem[];
  escalation: string;
  source: string;
  fa_impact: string;
  evidence: GrantEvidence[];
}
export interface PolicyOut {
  policy: { types: GrantType[] };
  is_default: boolean;
  updated_by: string | null;
}

export const POLICY_KEY = ["lifecycle", "grants", "policy"] as const;
export const API = "/api/lifecycle/grants";

/** Every type has its own icon + label + status-token colour, so colour is never the only cue. */
export const TYPE_STYLE: Record<TypeKey, { icon: LucideIcon; fg: string; bg: string; ring: string }> = {
  onboarding: { icon: UserPlus, fg: "text-progress", bg: "bg-progress-soft", ring: "border-progress" },
  transfer: { icon: ArrowLeftRight, fg: "text-mismatch", bg: "bg-mismatch-soft", ring: "border-mismatch" },
  adhoc: { icon: Plus, fg: "text-done", bg: "bg-done-soft", ring: "border-done" },
  replacement: { icon: RefreshCw, fg: "text-waiting", bg: "bg-waiting-soft", ring: "border-waiting" },
  utilization: { icon: Recycle, fg: "text-skipped", bg: "bg-skipped-soft", ring: "border-skipped" },
  exception: { icon: TriangleAlert, fg: "text-failed", bg: "bg-failed-soft", ring: "border-failed" },
};

/** Stable item key from a label: a-z0-9_ without accents, unique among `taken`. */
export function slugKey(label: string, taken: Set<string>): string {
  const base =
    label
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .replace(/đ/gi, "d")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 36) || "muc";
  let key = base;
  for (let n = 2; taken.has(key); n++) key = `${base}_${n}`;
  return key;
}
