import type { LogicNode, OutputElement, PlcProject, Rung, Tag, DataType } from '@plc/core';
import { IDENTIFIER_RE, logicTagRefs, outputReadRefs, baseTag } from '@plc/core';

export type Located =
  | { where: 'logic'; rung: Rung; rungIndex: number; node: LogicNode }
  | { where: 'output'; rung: Rung; rungIndex: number; output: OutputElement };

export function locate(ir: PlcProject, id: string): Located | null {
  const rungs = ir.programs[0]?.rungs ?? [];
  for (let i = 0; i < rungs.length; i++) {
    const r = rungs[i];
    const out = r.outputs.find((o) => o.id === id);
    if (out) return { where: 'output', rung: r, rungIndex: i, output: out };
    const n = findNode(r.logic, id);
    if (n) return { where: 'logic', rung: r, rungIndex: i, node: n };
  }
  return null;
}

function findNode(n: LogicNode | null, id: string): LogicNode | null {
  if (!n) return null;
  if (n.id === id) return n;
  if (n.kind === 'series') for (const c of n.items) { const f = findNode(c, id); if (f) return f; }
  if (n.kind === 'parallel') for (const c of n.branches) { const f = findNode(c, id); if (f) return f; }
  return null;
}

/** Id of the parallel-branch path (direct child of a parallel node) that contains `id`. */
export function branchOf(root: LogicNode | null, id: string): string | null {
  let found: string | null = null;
  const visit = (n: LogicNode, branchId: string | null): boolean => {
    if (n.id === id) { found = branchId; return true; }
    if (n.kind === 'series') return n.items.some((c) => visit(c, branchId));
    if (n.kind === 'parallel') return n.branches.some((b) => visit(b, b.id));
    return false;
  };
  if (root) visit(root, null);
  return found;
}

/** Is the node a direct element of some series (so it can be moved left/right)? */
export function inSeries(root: LogicNode | null, id: string): { index: number; length: number } | null {
  let res: { index: number; length: number } | null = null;
  const visit = (n: LogicNode) => {
    if (res) return;
    if (n.kind === 'series') {
      const i = n.items.findIndex((c) => c.id === id);
      if (i >= 0) { res = { index: i, length: n.items.length }; return; }
      n.items.forEach(visit);
    } else if (n.kind === 'parallel') n.branches.forEach(visit);
  };
  if (root) visit(root);
  return res;
}

export const NUMERIC: DataType[] = ['INT', 'DINT', 'REAL', 'WORD'];
const TIMERS: DataType[] = ['TON', 'TOF', 'TP'];
const COUNTERS: DataType[] = ['CTU', 'CTD'];

/** Readable BOOL references: BOOL tags and FB status bits. */
export function boolRefs(ir: PlcProject): string[] {
  const out: string[] = [];
  for (const t of ir.tags) {
    if (t.dataType === 'BOOL') out.push(t.name);
    else if (TIMERS.includes(t.dataType) || COUNTERS.includes(t.dataType)) out.push(`${t.name}.Q`);
  }
  return out;
}
/** Readable numeric references. */
export function numRefs(ir: PlcProject): string[] {
  const out: string[] = [];
  for (const t of ir.tags) {
    if (NUMERIC.includes(t.dataType)) out.push(t.name);
    else if (COUNTERS.includes(t.dataType)) out.push(`${t.name}.CV`);
  }
  return out;
}
export function writableBool(ir: PlcProject): string[] {
  return ir.tags.filter((t) => t.dataType === 'BOOL' && t.direction !== 'INPUT').map((t) => t.name);
}
export function writableNum(ir: PlcProject): string[] {
  return ir.tags.filter((t) => NUMERIC.includes(t.dataType) && t.direction !== 'INPUT').map((t) => t.name);
}

export function tagExists(ir: PlcProject, name: string): boolean {
  return ir.tags.some((t) => t.name.toUpperCase() === name.toUpperCase());
}

export function nameError(ir: PlcProject, name: string): string | null {
  if (!name) return 'Name is required.';
  if (name.length > 64) return 'Maximum 64 characters.';
  if (!IDENTIFIER_RE.test(name) || name.includes('__')) return 'Use letters, digits and single underscores; do not start with a digit.';
  if (tagExists(ir, name)) return 'A tag with this name already exists.';
  return null;
}

export function uniqueName(ir: PlcProject, prefix: string): string {
  for (let i = 1; ; i++) {
    const n = `${prefix}${i}`;
    if (!tagExists(ir, n)) return n;
  }
}

export function ioKindFor(t: Pick<Tag, 'dataType' | 'direction'>): Tag['ioKind'] {
  if (t.direction === 'INTERNAL') return 'MEMORY';
  const analog = t.dataType !== 'BOOL';
  if (t.direction === 'INPUT') return analog ? 'AI' : 'DI';
  return analog ? 'AO' : 'DO';
}

export function addTags(ir: PlcProject, tags: Tag[]): PlcProject {
  if (!tags.length) return ir;
  return { ...ir, tags: [...ir.tags, ...tags.filter((t) => !tagExists(ir, t.name))] };
}

/** Remove timer/counter instance tags that are no longer called or read anywhere. */
export function pruneUnusedInstances(ir: PlcProject): PlcProject {
  const used = new Set<string>();
  for (const r of ir.programs.flatMap((p) => p.rungs)) {
    for (const ref of logicTagRefs(r.logic)) used.add(baseTag(ref));
    for (const o of r.outputs) {
      if (o.kind === 'timer' || o.kind === 'counter') used.add(o.instance);
      for (const ref of outputReadRefs(o)) used.add(baseTag(ref));
    }
  }
  const fb = new Set([...TIMERS, ...COUNTERS]);
  return { ...ir, tags: ir.tags.filter((t) => !fb.has(t.dataType) || used.has(t.name)) };
}

export function msToText(ms: number): string {
  if (ms % 1000 === 0) return `${ms / 1000} s`;
  return `${ms} ms`;
}
