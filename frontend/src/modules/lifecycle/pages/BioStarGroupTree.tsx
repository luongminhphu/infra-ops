import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Input } from "@/core/ui/field";

export interface TreeNode {
  key: string; source: string; id: string; name: string; path: string[]; path_label: string; depth: number;
  parent_key: string | null; users_direct: number; users_total: number; is_root: boolean;
}

const SEP = " / ";
const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/gi, "d").toLowerCase().trim();

const PREFIX = "/ ";

/** Same matching as the backend (biostar_tree.resolve): "/ A / B" (or "A / B") = full path below the root, bare text = any node with that name. */
export function resolveSelector(tree: TreeNode[], selector: string): TreeNode[] {
  const absolute = selector.startsWith(PREFIX);
  if (absolute || selector.includes(SEP)) {
    const want = (absolute ? selector.slice(PREFIX.length) : selector).split(SEP).map(fold).join(SEP);
    return tree.filter((n) => n.path.map(fold).join(SEP) === want);
  }
  const want = fold(selector);
  return tree.filter((n) => fold(n.name) === want);
}

/** Always the absolute path from level 1 with the "/ " prefix, so "/ IT" is never confused with "FL-05 / IT". */
export function selectorOf(_tree: TreeNode[], node: TreeNode): string {
  return PREFIX + node.path_label;
}

export function BioStarGroupTree({ tree, chosen, owner, onChange }: {
  tree: TreeNode[];
  chosen: string[];
  /** selectors of the other attendance groups: group name by selector */
  owner: Map<string, string>;
  onChange: (chosen: string[]) => void;
}) {
  const [open, setOpen] = useState<Set<string>>(() => new Set(tree.filter((n) => n.depth === 0).map((n) => n.key)));
  const [q, setQ] = useState("");
  const byKey = useMemo(() => new Map(tree.map((n) => [n.key, n])), [tree]);
  const children = useMemo(() => {
    const m = new Map<string | null, TreeNode[]>();
    for (const n of tree) m.set(n.parent_key, [...(m.get(n.parent_key) ?? []), n]);
    return m;
  }, [tree]);
  const own = useMemo(() => new Set(chosen.flatMap((s) => resolveSelector(tree, s).map((n) => n.key))), [tree, chosen]);
  const taken = useMemo(() => {
    const m = new Map<string, string>(); // node key -> other group's name
    for (const [sel, g] of owner) for (const n of resolveSelector(tree, sel)) m.set(n.key, g);
    return m;
  }, [tree, owner]);
  const ancestor = (n: TreeNode, set: Map<string, string> | Set<string>) => {
    for (let p = n.parent_key ? byKey.get(n.parent_key) : undefined; p; p = p.parent_key ? byKey.get(p.parent_key) : undefined) if (set.has(p.key)) return p;
    return undefined;
  };

  const needle = fold(q);
  const shown = useMemo(() => {
    if (!needle) return null;
    const keep = new Set<string>();
    for (const n of tree) if (fold(n.name).includes(needle)) for (let x: TreeNode | undefined = n; x; x = x.parent_key ? byKey.get(x.parent_key) : undefined) keep.add(x.key);
    return keep;
  }, [needle, tree, byKey]);

  const toggle = (n: TreeNode) => {
    if (own.has(n.key)) onChange(chosen.filter((s) => !resolveSelector(tree, s).some((x) => x.key === n.key)));
    else onChange([...chosen, selectorOf(tree, n)]);
  };

  const row = (n: TreeNode) => {
    if (shown && !shown.has(n.key)) return null;
    const kids = (children.get(n.key) ?? []).filter((c) => !shown || shown.has(c.key));
    const expanded = !!shown || open.has(n.key);
    const parentChosen = ancestor(n, own);
    const takenAnc = ancestor(n, taken);
    const otherName = taken.get(n.key) ?? (takenAnc ? taken.get(takenAnc.key) : undefined);
    const viaParent = !own.has(n.key) && parentChosen;
    const disabled = n.is_root || !!otherName || !!viaParent;
    return (
      <li key={n.key}>
        <div className="flex items-center gap-1" style={{ paddingLeft: `${n.depth * 1.25}rem` }}>
          {(children.get(n.key)?.length ?? 0) > 0 ? (
            <button type="button" aria-expanded={expanded} aria-label={`${expanded ? "Thu gọn" : "Mở rộng"} ${n.name}`} disabled={!!shown}
              className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-sm hover:bg-surface-2 disabled:cursor-default"
              onClick={() => setOpen((s) => { const x = new Set(s); if (!x.delete(n.key)) x.add(n.key); return x; })}>
              {expanded ? <ChevronDown className="size-4" aria-hidden="true" /> : <ChevronRight className="size-4" aria-hidden="true" />}
            </button>
          ) : <span className="size-6 shrink-0" aria-hidden="true" />}
          <label className={`flex min-h-7 items-center gap-2 text-sm ${disabled ? "text-muted" : "cursor-pointer"}`}>
            <input type="checkbox" checked={own.has(n.key) || !!viaParent} disabled={disabled} onChange={() => toggle(n)} />
            <span>
              {n.name}
              <span className="tabular text-muted"> ({n.users_total})</span>
              {n.is_root && <span> – gồm mọi người</span>}
              {viaParent && <span> – đã gồm trong {viaParent.name}</span>}
              {otherName && <span> – thuộc {otherName}</span>}
            </span>
          </label>
        </div>
        {expanded && kids.length > 0 && <ul>{kids.map(row)}</ul>}
      </li>
    );
  };

  return (
    <div>
      <Input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Lọc theo tên nhóm" aria-label="Lọc nhóm BioStar" className="mb-2"
        onKeyDown={(e) => e.key === "Enter" && e.preventDefault()} />
      <ul className="max-h-60 overflow-y-auto" aria-label="Cây nhóm BioStar">{(children.get(null) ?? []).map(row)}</ul>
    </div>
  );
}
