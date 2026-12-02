export type EvidenceAuto = "none" | "request" | "handover_signed";

export interface GrantItem {
  key: string;
  label: string;
}
export interface GrantEvidence extends GrantItem {
  auto: EvidenceAuto;
}
export interface GrantContext {
  key: string;
  name: string;
  summary: string;
}
export interface GrantQuestion {
  key: string;
  text: string;
  auto: "none" | "valuable_device";
}
export interface GrantCondition {
  question: string;
  answer: boolean;
}
/** One grant situation (tình huống). The key is stable; `code` ("A1") is the label people see. */
export interface GrantType {
  key: string;
  code: string;
  context: string;
  name: string;
  when: GrantCondition[];
  approvals: GrantItem[];
  self_approval: string;
  steps: string[];
  evidence: GrantEvidence[];
  requester: string;
  basis: string;
  source: string;
  fa_impact: string;
  note: string;
}
export interface GrantPolicy {
  value_devices: string[];
  contexts: GrantContext[];
  questions: GrantQuestion[];
  types: GrantType[];
}
export interface MatrixDevice {
  label: string;
  product_types: string[];
}
export interface PolicyOut {
  policy: GrantPolicy;
  devices: MatrixDevice[];
  is_default: boolean;
  updated_by: string | null;
}

export const POLICY_KEY = ["lifecycle", "grants", "policy"] as const;
export const API = "/api/lifecycle/grants";

export interface Tone {
  fg: string;
  bg: string;
  ring: string;
}
/** Colour follows the context (by its order); the code badge and labels carry the meaning, so colour is never the only cue. */
const TONES: Tone[] = [
  { fg: "text-progress", bg: "bg-progress-soft", ring: "border-progress" },
  { fg: "text-done", bg: "bg-done-soft", ring: "border-done" },
  { fg: "text-failed", bg: "bg-failed-soft", ring: "border-failed" },
  { fg: "text-mismatch", bg: "bg-mismatch-soft", ring: "border-mismatch" },
  { fg: "text-waiting", bg: "bg-waiting-soft", ring: "border-waiting" },
  { fg: "text-skipped", bg: "bg-skipped-soft", ring: "border-skipped" },
];
export const NEUTRAL_TONE: Tone = { fg: "text-muted", bg: "bg-surface-2", ring: "border-line-strong" };
export const toneOf = (contexts: GrantContext[], key: string | undefined): Tone => {
  const i = contexts.findIndex((c) => c.key === key);
  return i < 0 ? NEUTRAL_TONE : TONES[i % TONES.length]!;
};
export const GONE_LABEL = "Không còn trong ma trận";

const plain = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/gi, "d").toLowerCase().trim();
export const isValuable = (policy: GrantPolicy, label: string) => policy.value_devices.some((v) => plain(v) === plain(label));

/**
 * Same rule as the backend: the first situation (in order) whose every condition matches. Returns the situation
 * once decided, or the next question that still matters (the first open condition of the first situation that is
 * not yet ruled out). A situation without conditions is only ever assigned by hand.
 */
export function nextStep(
  types: GrantType[],
  answers: Record<string, boolean>,
): { type: GrantType; question: null } | { type: null; question: string } | { type: null; question: null } {
  for (const t of types) {
    if (t.when.length === 0 || t.when.some((c) => c.question in answers && answers[c.question] !== c.answer)) continue;
    const open = t.when.find((c) => !(c.question in answers));
    return open ? { type: null, question: open.question } : { type: t, question: null };
  }
  return { type: null, question: null };
}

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
