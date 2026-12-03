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
  /** "Áp dụng khi": one line saying when the situation applies. */
  summary: string;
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
export interface LevelMatrix {
  devices: { label: string; note: string }[];
  levels: { name: string; group: string; titles: string[]; bands: string[]; departments: string[] }[];
  cells: { on: boolean; quantity: number; tier: string; reuse_only: boolean }[][];
  saved: boolean;
}
export interface PolicyOut {
  level_matrix: LevelMatrix;
  policy: GrantPolicy;
  devices: MatrixDevice[];
  unknown_value_devices?: string[];
  orphaned?: Record<string, number>;
  is_default: boolean;
  updated_by: string | null;
}

export const POLICY_KEY = ["lifecycle", "grants", "policy"] as const;
export const API = "/api/lifecycle/grants";

export interface Tone {
  fg: string;
  bg: string;
  ring: string;
  /** Lane highlight on hover / keyboard focus (literal classes so Tailwind generates them). */
  lane: string;
}
/** Colour follows the context (by its order); the code badge and labels carry the meaning, so colour is never the only cue. */
const TONES: Tone[] = [
  { fg: "text-progress", bg: "bg-progress-soft", ring: "border-progress", lane: "hover:border-progress focus-within:border-progress" },
  { fg: "text-done", bg: "bg-done-soft", ring: "border-done", lane: "hover:border-done focus-within:border-done" },
  { fg: "text-failed", bg: "bg-failed-soft", ring: "border-failed", lane: "hover:border-failed focus-within:border-failed" },
  { fg: "text-mismatch", bg: "bg-mismatch-soft", ring: "border-mismatch", lane: "hover:border-mismatch focus-within:border-mismatch" },
  { fg: "text-waiting", bg: "bg-waiting-soft", ring: "border-waiting", lane: "hover:border-waiting focus-within:border-waiting" },
  { fg: "text-skipped", bg: "bg-skipped-soft", ring: "border-skipped", lane: "hover:border-skipped focus-within:border-skipped" },
];
export const NEUTRAL_TONE: Tone = { fg: "text-muted", bg: "bg-surface-2", ring: "border-line-strong", lane: "hover:border-line-strong focus-within:border-line-strong" };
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
export function slugKey(label: string, taken: Set<string>, max = 36): string {
  const base =
    label
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .replace(/đ/gi, "d")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, max) || "muc";
  let key = base;
  for (let n = 2; taken.has(key); n++) key = `${base.slice(0, max - String(n).length - 1)}_${n}`;
  return key;
}

/** Key of the situation the Job onboard assigns by itself (stock hand-over). */
export const ONBOARD_STOCK_KEY = "a1_stock";
export const KEY_MAX = 32;

/** Situation key -> code of the earlier situation that always wins first (its conditions are a subset of this one's), so this one is never picked automatically. */
export function shadowedBy(types: GrantType[]): Map<string, string> {
  const out = new Map<string, string>();
  types.forEach((b, j) => {
    if (b.when.length === 0) return;
    const a = types.slice(0, j).find((x) => x.when.length > 0 && x.when.every((c) => b.when.some((w) => w.question === c.question && w.answer === c.answer)));
    if (a) out.set(b.key || `#${j}`, a.code || a.name || "?");
  });
  return out;
}
