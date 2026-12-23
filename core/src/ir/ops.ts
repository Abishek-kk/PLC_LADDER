/**
 * Pure, immutable helpers for walking and editing the IR.
 * Every editor action in the UI goes through these functions so that the
 * diagram can never hold anything the IR cannot represent.
 */
import type {
  LogicNode,
  OutputElement,
  PlcProject,
  Program,
  Rung,
  Tag,
  ContactNode,
  Operand,
} from './schema';

let counter = 0;
/** Short unique element id. Deterministic order within a session; uniqueness checked by validator. */
export function newId(prefix = 'E'): string {
  counter = (counter + 1) % 1_000_000;
  return `${prefix}${Date.now().toString(36).slice(-5)}${counter.toString(36)}`;
}

/** Deterministic id factory used by the rule engine so the same input gives the same IR. */
export function idFactory(prefix: string) {
  let n = 0;
  return (kind = 'E') => `${prefix}_${kind}${++n}`;
}

export function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v)) as T;
}

// ---------------------------------------------------------------- traversal
export function walkLogic(node: LogicNode | null, fn: (n: LogicNode, parent: LogicNode | null) => void, parent: LogicNode | null = null): void {
  if (!node) return;
  fn(node, parent);
  if (node.kind === 'series') node.items.forEach((c) => walkLogic(c, fn, node));
  if (node.kind === 'parallel') node.branches.forEach((c) => walkLogic(c, fn, node));
}

export function operandTags(op: Operand | undefined): string[] {
  return op && op.kind === 'tag' ? [op.tag] : [];
}

/** Tags read by the rung's condition network. */
export function logicTagRefs(node: LogicNode | null): string[] {
  const out: string[] = [];
  walkLogic(node, (n) => {
    if (n.kind === 'contact') out.push(n.tag);
    if (n.kind === 'compare') out.push(...operandTags(n.a), ...operandTags(n.b));
  });
  return out;
}

/** Tags read by an output instruction (inputs to boxes). */
export function outputReadRefs(o: OutputElement): string[] {
  switch (o.kind) {
    case 'coil':
      return [];
    case 'timer':
      return [];
    case 'counter':
      return o.resetTag ? [o.resetTag] : [];
    case 'math':
      return [...operandTags(o.in1), ...operandTags(o.in2)];
  }
}

/** Tag written by an output instruction. */
export function outputWriteRef(o: OutputElement): string {
  switch (o.kind) {
    case 'coil':
      return o.tag;
    case 'timer':
    case 'counter':
      return o.instance;
    case 'math':
      return o.out;
  }
}

/** Strip member access: "T_PUMP.Q" -> "T_PUMP". Contacts may reference FB members. */
export function baseTag(ref: string): string {
  const i = ref.indexOf('.');
  return i < 0 ? ref : ref.slice(0, i);
}

export function allRungs(p: PlcProject): Array<{ program: Program; rung: Rung; index: number }> {
  const out: Array<{ program: Program; rung: Rung; index: number }> = [];
  for (const program of p.programs) program.rungs.forEach((rung, index) => out.push({ program, rung, index }));
  return out;
}

export function findTag(p: PlcProject, name: string): Tag | undefined {
  const base = baseTag(name);
  return p.tags.find((t) => t.name.toUpperCase() === base.toUpperCase());
}

export function findLogicNode(root: LogicNode | null, id: string): LogicNode | null {
  let found: LogicNode | null = null;
  walkLogic(root, (n) => {
    if (n.id === id) found = n;
  });
  return found;
}

// ---------------------------------------------------------------- editing
function mapLogic(node: LogicNode, fn: (n: LogicNode) => LogicNode | null): LogicNode | null {
  let next: LogicNode = node;
  if (node.kind === 'series') {
    const items = node.items.map((c) => mapLogic(c, fn)).filter((c): c is LogicNode => c !== null);
    next = { ...node, items };
  } else if (node.kind === 'parallel') {
    const branches = node.branches.map((c) => mapLogic(c, fn)).filter((c): c is LogicNode => c !== null);
    next = { ...node, branches };
  }
  return fn(next);
}

/** Collapse degenerate groups: empty -> removed, single child -> the child, nested same-kind -> flattened. */
export function normalizeLogic(node: LogicNode | null): LogicNode | null {
  if (!node) return null;
  if (node.kind === 'series') {
    const items: LogicNode[] = [];
    for (const c of node.items) {
      const n = normalizeLogic(c);
      if (!n) continue;
      if (n.kind === 'series') items.push(...n.items);
      else items.push(n);
    }
    if (items.length === 0) return null;
    if (items.length === 1) return items[0];
    return { ...node, items };
  }
  if (node.kind === 'parallel') {
    const branches: LogicNode[] = [];
    for (const c of node.branches) {
      const n = normalizeLogic(c);
      if (!n) continue;
      if (n.kind === 'parallel') branches.push(...n.branches);
      else branches.push(n);
    }
    if (branches.length === 0) return null;
    if (branches.length === 1) return branches[0];
    return { ...node, branches };
  }
  return node;
}

export function removeLogicNode(root: LogicNode | null, id: string): LogicNode | null {
  if (!root) return null;
  if (root.id === id) return null;
  return normalizeLogic(mapLogic(root, (n) => (n.id === id ? null : n)));
}

export function replaceLogicNode(root: LogicNode | null, id: string, replacement: LogicNode): LogicNode | null {
  if (!root) return null;
  return normalizeLogic(mapLogic(root, (n) => (n.id === id ? replacement : n)));
}

/** Insert `node` in series directly after (or before) the element `targetId`. targetId null -> append at end of rung. */
export function insertSeries(root: LogicNode | null, targetId: string | null, node: LogicNode, position: 'after' | 'before' = 'after'): LogicNode {
  if (!root) return node;
  if (targetId === null) return normalizeLogic({ kind: 'series', id: newId('S'), items: [root, node] })!;
  // If the target sits inside a series, splice next to it; otherwise wrap target in a new series.
  let done = false;
  const visit = (n: LogicNode): LogicNode => {
    if (n.kind === 'series') {
      const idx = n.items.findIndex((c) => c.id === targetId);
      if (idx >= 0 && !done) {
        done = true;
        const items = [...n.items];
        items.splice(position === 'after' ? idx + 1 : idx, 0, node);
        return { ...n, items };
      }
      return { ...n, items: n.items.map(visit) };
    }
    if (n.kind === 'parallel') {
      return {
        ...n,
        branches: n.branches.map((b) => {
          if (b.id === targetId && !done) {
            done = true;
            return { kind: 'series', id: newId('S'), items: position === 'after' ? [b, node] : [node, b] } as LogicNode;
          }
          return visit(b);
        }),
      };
    }
    return n;
  };
  if (root.id === targetId) {
    return normalizeLogic({ kind: 'series', id: newId('S'), items: position === 'after' ? [root, node] : [node, root] })!;
  }
  const result = visit(root);
  return normalizeLogic(done ? result : { kind: 'series', id: newId('S'), items: [result, node] })!;
}

/** Place `node` in a new parallel branch around element `targetId` (null -> around the whole condition). */
export function insertParallel(root: LogicNode | null, targetId: string | null, node: LogicNode): LogicNode {
  if (!root) return node;
  const target = targetId ? findLogicNode(root, targetId) : root;
  if (!target) return insertParallel(root, null, node);
  if (target.kind === 'parallel') {
    return replaceLogicNode(root, target.id, { ...target, branches: [...target.branches, node] })!;
  }
  const wrapped: LogicNode = { kind: 'parallel', id: newId('P'), branches: [target, node] };
  if (target.id === root.id) return wrapped;
  return replaceLogicNode(root, target.id, wrapped)!;
}

/** Move a series element one place left/right within its series. */
export function moveInSeries(root: LogicNode | null, id: string, dir: -1 | 1): LogicNode | null {
  if (!root) return root;
  const visit = (n: LogicNode): LogicNode => {
    if (n.kind === 'series') {
      const idx = n.items.findIndex((c) => c.id === id);
      if (idx >= 0) {
        const j = idx + dir;
        if (j < 0 || j >= n.items.length) return n;
        const items = [...n.items];
        [items[idx], items[j]] = [items[j], items[idx]];
        return { ...n, items };
      }
      return { ...n, items: n.items.map(visit) };
    }
    if (n.kind === 'parallel') return { ...n, branches: n.branches.map(visit) };
    return n;
  };
  return visit(root);
}

export function updateRung(p: PlcProject, programIndex: number, rungId: string, fn: (r: Rung) => Rung): PlcProject {
  return {
    ...p,
    programs: p.programs.map((prog, i) =>
      i !== programIndex ? prog : { ...prog, rungs: prog.rungs.map((r) => (r.id === rungId ? fn(r) : r)) },
    ),
  };
}

export function renameTagEverywhere(p: PlcProject, from: string, to: string): PlcProject {
  const ren = (s: string) => {
    const base = baseTag(s);
    return base === from ? to + s.slice(base.length) : s;
  };
  const renOp = (o: Operand | undefined): Operand | undefined => (o && o.kind === 'tag' ? { ...o, tag: ren(o.tag) } : o);
  const renLogic = (n: LogicNode | null): LogicNode | null => {
    if (!n) return n;
    switch (n.kind) {
      case 'contact':
        return { ...n, tag: ren(n.tag) } as ContactNode;
      case 'compare':
        return { ...n, a: renOp(n.a)!, b: renOp(n.b)! };
      case 'series':
        return { ...n, items: n.items.map((c) => renLogic(c)!) };
      case 'parallel':
        return { ...n, branches: n.branches.map((c) => renLogic(c)!) };
    }
  };
  const renOut = (o: OutputElement): OutputElement => {
    switch (o.kind) {
      case 'coil':
        return { ...o, tag: ren(o.tag) };
      case 'timer':
        return { ...o, instance: ren(o.instance) };
      case 'counter':
        return { ...o, instance: ren(o.instance), resetTag: o.resetTag ? ren(o.resetTag) : undefined };
      case 'math':
        return { ...o, in1: renOp(o.in1)!, in2: renOp(o.in2), out: ren(o.out) };
    }
  };
  return {
    ...p,
    tags: p.tags.map((t) => (t.name === from ? { ...t, name: to } : t)),
    programs: p.programs.map((prog) => ({
      ...prog,
      rungs: prog.rungs.map((r) => ({ ...r, logic: renLogic(r.logic), outputs: r.outputs.map(renOut) })),
    })),
  };
}

/** Stable content hash (FNV-1a 32-bit) of the IR, used to detect diagram/code divergence. */
export function irHash(p: PlcProject): string {
  const { generatedAt: _g, ...rest } = p;
  const s = stableStringify(rest);
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(16).padStart(8, '0');
}

export function stableStringify(v: unknown): string {
  if (v === null || typeof v !== 'object') return JSON.stringify(v);
  if (Array.isArray(v)) return '[' + v.map(stableStringify).join(',') + ']';
  const o = v as Record<string, unknown>;
  return (
    '{' +
    Object.keys(o)
      .filter((k) => o[k] !== undefined)
      .sort()
      .map((k) => JSON.stringify(k) + ':' + stableStringify(o[k]))
      .join(',') +
    '}'
  );
}
