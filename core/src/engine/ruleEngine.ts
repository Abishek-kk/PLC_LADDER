/**
 * Industrial PLC rule engine: confirmed parser statements → validated IR.
 *
 * Construction rules (all deterministic, each recorded as a decision):
 *  R1  Output with ON and OFF conditions       → seal-in circuit:
 *        (ON₁ OR ON₂ … OR OUTPUT) AND NOT OFF₁ AND NOT OFF₂ … AND PERMISSIVES → OUTPUT
 *  R2  Output with ON conditions only          → direct coil: (ON₁ OR …) AND PERMISSIVES → OUTPUT
 *  R3  Output with OFF conditions only         → error (nothing turns it on)
 *  R4  "after N s" / held condition            → TON rung, its .Q used as condition
 *  R5  "for N s"                               → TP rung, its .Q used as ON source
 *  R6  "keep on for N s after X"               → TOF rung (IN = NOT X), its .Q used as ON source
 *  R7  "after N items"                         → CTU rung (CU = count input, R = reset input), .Q used as condition
 *  R8  latch / unlatch verbs                   → SET / RESET coils (cannot be mixed with ON/OFF on the same output)
 *  R9  Stop "everything"                       → OFF condition added to every output in scope
 *  R10 Same condition both turns an output ON and OFF → conflict error
 */
import { z } from 'zod';
import { PlcProject, type LogicNode, type OutputElement, type Rung, type Tag, type Target, IR_SCHEMA_VERSION } from '../ir/schema';
import { idFactory } from '../ir/ops';
import type { Cond, Decision, Entity, Issue, ParseResult, Statement } from '../parser/types';
import { condToText, negateCond } from '../parser/parser';
import { toTagName } from '../parser/normalize';

export const BuildOptions = z.object({
  projectName: z.string().min(1).max(120),
  machineName: z.string().max(120).optional(),
  target: z.enum(['IEC_61131_3', 'SIEMENS', 'ROCKWELL', 'MITSUBISHI', 'SCHNEIDER', 'OMRON']).default('IEC_61131_3'),
  manufacturer: z.string().max(60).optional(),
  model: z.string().max(60).optional(),
  /** Rename map applied to recognised tags before construction (from the analysis table). */
  tagOverrides: z.record(z.string(), z.string()).default({}),
  /** Issue ids of assumptions the user explicitly accepted. */
  acceptedAssumptions: z.array(z.string()).default([]),
});
export type BuildOptions = z.input<typeof BuildOptions>;

export interface BuildResult {
  ok: boolean;
  ir?: PlcProject;
  issues: Issue[];
  decisions: Decision[];
}

class BuildError extends Error {}

function renameCond(c: Cond | null, m: (s: string) => string): Cond | null {
  if (!c) return c;
  switch (c.t) {
    case 'atom':
      return { ...c, tag: m(c.tag) };
    case 'cmp':
      return { ...c, tag: m(c.tag) };
    case 'and':
    case 'or':
      return { ...c, items: c.items.map((i) => renameCond(i, m)!) };
    case 'delayed':
      return { ...c, cond: renameCond(c.cond, m)! };
    case 'not':
      return { ...c, cond: renameCond(c.cond, m)! };
    default:
      return c;
  }
}

function applyOverrides(pr: ParseResult, overrides: Record<string, string>, issues: Issue[]): { entities: Entity[]; statements: Statement[] } {
  const clean: Record<string, string> = {};
  for (const [from, toRaw] of Object.entries(overrides)) {
    const to = toTagName([toRaw.trim()]);
    if (!to || to === from) continue;
    clean[from] = to;
  }
  const m = (s: string) => clean[s] ?? s;
  const entities = pr.entities.map((e) => ({ ...e, tag: m(e.tag) }));
  const seen = new Map<string, Entity>();
  const merged: Entity[] = [];
  for (const e of entities) {
    const prev = seen.get(e.tag);
    if (prev) {
      if (prev.role !== e.role || prev.dataType !== e.dataType) {
        issues.push({ id: `B_RENAME_${e.tag}`, level: 'error', code: 'B_RENAME_CONFLICT', tag: e.tag, message: `Renaming makes two different signals share the name ${e.tag} (${prev.role} ${prev.dataType} vs ${e.role} ${e.dataType}).` });
      }
      continue;
    }
    seen.set(e.tag, e);
    merged.push(e);
  }
  const statements = pr.statements.map((s) => ({
    ...s,
    targets: Array.isArray(s.targets) ? s.targets.map(m) : s.targets,
    trigger: renameCond(s.trigger, m),
    permissive: renameCond(s.permissive, m),
    count: s.count ? { ...s.count, sourceTag: s.count.sourceTag ? m(s.count.sourceTag) : undefined, resetTag: s.count.resetTag ? m(s.count.resetTag) : undefined } : undefined,
  }));
  return { entities: merged, statements };
}

interface OutPlan {
  tag: string;
  on: Array<{ cond: Cond | 'FB'; node?: LogicNode; text: string; si: number }>;
  off: Array<{ cond: Cond | 'FB'; node?: LogicNode; text: string; si: number }>;
  set: Array<{ node: LogicNode; text: string; si: number }>;
  reset: Array<{ node: LogicNode; text: string; si: number }>;
  permissives: Array<{ node: LogicNode; text: string }>;
  sentences: Set<number>;
  preRungs: Rung[];
}

export function buildIr(pr: ParseResult, optsIn: BuildOptions): BuildResult {
  const opts = BuildOptions.parse(optsIn);
  const issues: Issue[] = [];
  const decisions: Decision[] = [];

  const blocking = pr.issues.filter((i) => i.level === 'error');
  const unaccepted = pr.issues.filter((i) => i.level === 'assumption' && !opts.acceptedAssumptions.includes(i.id));
  if (blocking.length || unaccepted.length) {
    return {
      ok: false,
      issues: [
        ...blocking,
        ...unaccepted.map((u) => ({ ...u, level: 'error' as const, code: 'B_ASSUMPTION_NOT_ACCEPTED', message: `Assumption not accepted: ${u.message}` })),
      ],
      decisions,
    };
  }

  const { entities, statements } = applyOverrides(pr, opts.tagOverrides, issues);
  if (issues.some((i) => i.level === 'error')) return { ok: false, issues, decisions };

  const id = idFactory('R');
  const tags: Tag[] = entities.map((e) => ({
    name: e.tag,
    dataType: e.dataType,
    direction: e.role === 'input' ? 'INPUT' : e.role === 'output' ? 'OUTPUT' : 'INTERNAL',
    ioKind: e.role === 'input' ? (e.dataType === 'REAL' ? 'AI' : 'DI') : e.role === 'output' ? 'DO' : 'MEMORY',
    deviceType: e.deviceType,
    description: e.feedback ? `${e.deviceType} feedback (from: "${e.phrase}")` : `${e.deviceType} (from: "${e.phrase}")`,
    safetyRelated: e.safety || undefined,
  }));
  const tagSet = new Set(tags.map((t) => t.name));
  const addTag = (t: Tag) => {
    if (!tagSet.has(t.name)) {
      tags.push(t);
      tagSet.add(t.name);
    }
  };
  const entityOf = (tag: string) => entities.find((e) => e.tag === tag);
  const outputs = entities.filter((e) => e.role === 'output');

  const plans = new Map<string, OutPlan>();
  const plan = (tag: string): OutPlan => {
    let p = plans.get(tag);
    if (!p) {
      p = { tag, on: [], off: [], set: [], reset: [], permissives: [], sentences: new Set(), preRungs: [] };
      plans.set(tag, p);
    }
    return p;
  };
  // Pre-create in order of first mention so rung order follows the instruction.
  outputs.forEach((o) => plan(o.tag));

  let fbSeq = 0;
  const fbName = (prefix: string, base: string) => {
    let n = `${prefix}_${base}`.slice(0, 40);
    while (tagSet.has(n)) n = `${prefix}_${base}_${++fbSeq}`.slice(0, 44);
    return n;
  };

  /** Convert a condition tree to a ladder network. FB-producing conditions emit rungs into `pre`. */
  const toLogic = (c: Cond, neg: boolean, pre: Rung[], ownerTag: string, si: number): LogicNode => {
    switch (c.t) {
      case 'atom':
        return { kind: 'contact', id: id('C'), variant: c.neg !== neg ? 'NC' : 'NO', tag: c.tag };
      case 'cmp': {
        const inv = { EQ: 'NE', NE: 'EQ', GT: 'LE', LE: 'GT', LT: 'GE', GE: 'LT' } as const;
        return { kind: 'compare', id: id('K'), op: neg ? inv[c.op] : c.op, a: { kind: 'tag', tag: c.tag }, b: { kind: 'const', value: c.value } };
      }
      case 'and':
      case 'or': {
        const series = (c.t === 'and') !== neg;
        const kids = c.items.map((i) => toLogic(i, neg, pre, ownerTag, si));
        return series ? { kind: 'series', id: id('S'), items: kids } : { kind: 'parallel', id: id('P'), branches: kids };
      }
      case 'not':
        return toLogic(c.cond, !neg, pre, ownerTag, si);
      case 'delayed': {
        const inst = fbName('T', `${ownerTag}_DLY`);
        addTag({ name: inst, dataType: 'TON', direction: 'INTERNAL', ioKind: 'MEMORY', description: `On-delay ${c.ms} ms: ${condToText(c.cond)}` });
        pre.push({
          id: id('RG'),
          comment: `On-delay: ${condToText(c.cond)} held for ${c.ms} ms`,
          logic: toLogic(c.cond, false, pre, ownerTag, si),
          outputs: [{ kind: 'timer', id: id('T'), timerType: 'TON', instance: inst, presetMs: c.ms }],
          source: { kind: 'parser', sentenceIndex: si },
        });
        decisions.push({ sentenceIndex: si, rule: 'R4', detail: `${inst}: TON ${c.ms} ms on (${condToText(c.cond)})` });
        return { kind: 'contact', id: id('C'), variant: neg ? 'NC' : 'NO', tag: `${inst}.Q` };
      }
      case 'count':
        throw new BuildError('Counted quantities must be attached to a statement.');
    }
  };

  const describeTargets = (st: Statement): string[] => {
    if (Array.isArray(st.targets)) return st.targets;
    const dt = st.targets.deviceType;
    const list = outputs.filter((o) => !dt || o.deviceType === dt).map((o) => o.tag);
    if (list.length === 0) {
      issues.push({ id: `B_ALL_${st.id}`, level: 'error', code: 'B_NO_OUTPUTS_IN_SCOPE', sentenceIndex: st.sentenceIndex, message: `"${st.text}" applies to all ${dt ? dt.toLowerCase() + ' ' : ''}outputs, but none are defined.` });
    }
    return list;
  };

  try {
    for (const st of statements) {
      const targets = describeTargets(st);
      for (const tag of targets) {
        const p = plan(tag);
        p.sentences.add(st.sentenceIndex);
        const pre = p.preRungs;
        let condNode: LogicNode | undefined = st.trigger ? toLogic(st.trigger, false, pre, tag, st.sentenceIndex) : undefined;
        let text = condToText(st.trigger);

        if (st.count) {
          const inst = fbName('C', tag);
          addTag({ name: inst, dataType: 'CTU', direction: 'INTERNAL', ioKind: 'MEMORY', description: `Counts ${st.count.noun}, preset ${st.count.preset}` });
          pre.push({
            id: id('RG'),
            comment: `Count ${st.count.noun} (preset ${st.count.preset})`,
            logic: { kind: 'contact', id: id('C'), variant: 'NO', tag: st.count.sourceTag! },
            outputs: [{ kind: 'counter', id: id('CT'), counterType: 'CTU', instance: inst, preset: st.count.preset, resetTag: st.count.resetTag }],
            source: { kind: 'parser', sentenceIndex: st.sentenceIndex },
          });
          const q: LogicNode = { kind: 'contact', id: id('C'), variant: 'NO', tag: `${inst}.Q` };
          condNode = condNode ? { kind: 'series', id: id('S'), items: [condNode, q] } : q;
          text = text === '—' ? `${inst}.Q` : `${text} AND ${inst}.Q`;
          decisions.push({ sentenceIndex: st.sentenceIndex, rule: 'R7', detail: `${inst}: CTU preset ${st.count.preset}, CU=${st.count.sourceTag}, R=${st.count.resetTag}` });
        }
        if (st.delayMs && condNode) {
          const inst = fbName('T', `${tag}_${st.action === 'OFF' ? 'OFF' : 'ON'}`);
          addTag({ name: inst, dataType: 'TON', direction: 'INTERNAL', ioKind: 'MEMORY', description: `On-delay ${st.delayMs} ms before ${tag} ${st.action}` });
          pre.push({ id: id('RG'), comment: `Delay ${st.delayMs} ms before ${tag} ${st.action}`, logic: condNode, outputs: [{ kind: 'timer', id: id('T'), timerType: 'TON', instance: inst, presetMs: st.delayMs }], source: { kind: 'parser', sentenceIndex: st.sentenceIndex } });
          condNode = { kind: 'contact', id: id('C'), variant: 'NO', tag: `${inst}.Q` };
          decisions.push({ sentenceIndex: st.sentenceIndex, rule: 'R4', detail: `${inst}: TON ${st.delayMs} ms, IN = ${text}` });
          text = `${inst}.Q`;
          if (st.trigger && hasMomentary(st.trigger, entityOf)) {
            issues.push({
              id: `B_MOMENTARY_TON_${inst}`, level: 'warning', code: 'B_MOMENTARY_TIMER_INPUT', sentenceIndex: st.sentenceIndex, tag: inst,
              message: `${inst} is driven by a push button. The button must be held for the full ${st.delayMs} ms, otherwise the timer resets.`,
              suggestion: 'If the delay should start from a short press, describe a latched condition (e.g. "after the conveyor starts").',
            });
          }
        }
        if (st.pulseMs && condNode) {
          const inst = fbName('T', `${tag}_PULSE`);
          addTag({ name: inst, dataType: 'TP', direction: 'INTERNAL', ioKind: 'MEMORY', description: `Pulse ${st.pulseMs} ms for ${tag}` });
          pre.push({ id: id('RG'), comment: `Pulse ${tag} for ${st.pulseMs} ms`, logic: condNode, outputs: [{ kind: 'timer', id: id('T'), timerType: 'TP', instance: inst, presetMs: st.pulseMs }], source: { kind: 'parser', sentenceIndex: st.sentenceIndex } });
          condNode = { kind: 'contact', id: id('C'), variant: 'NO', tag: `${inst}.Q` };
          decisions.push({ sentenceIndex: st.sentenceIndex, rule: 'R5', detail: `${inst}: TP ${st.pulseMs} ms, IN = ${text}` });
          text = `${inst}.Q`;
        }
        if (st.offDelayMs && st.trigger) {
          const inst = fbName('T', `${tag}_HOLD`);
          addTag({ name: inst, dataType: 'TOF', direction: 'INTERNAL', ioKind: 'MEMORY', description: `Off-delay ${st.offDelayMs} ms for ${tag}` });
          const inNode = toLogic(st.trigger, true, pre, tag, st.sentenceIndex);
          pre.push({ id: id('RG'), comment: `Keep ${tag} on for ${st.offDelayMs} ms after: ${condToText(st.trigger)}`, logic: inNode, outputs: [{ kind: 'timer', id: id('T'), timerType: 'TOF', instance: inst, presetMs: st.offDelayMs }], source: { kind: 'parser', sentenceIndex: st.sentenceIndex } });
          condNode = { kind: 'contact', id: id('C'), variant: 'NO', tag: `${inst}.Q` };
          decisions.push({ sentenceIndex: st.sentenceIndex, rule: 'R6', detail: `${inst}: TOF ${st.offDelayMs} ms, IN = NOT (${condToText(st.trigger)})` });
          text = `${inst}.Q`;
        }
        if (!condNode) throw new BuildError(`Statement "${st.text}" has no condition.`);

        const entry = { cond: st.trigger ?? ('FB' as const), node: condNode, text, si: st.sentenceIndex };
        if (st.permissive) {
          const perm = toLogic(st.permissive, false, pre, tag, st.sentenceIndex);
          if (st.action === 'ON' || st.action === 'SET') p.permissives.push({ node: perm, text: condToText(st.permissive) });
          else condNode = { kind: 'series', id: id('S'), items: [condNode, perm] };
        }
        switch (st.action) {
          case 'ON':
            p.on.push(entry);
            break;
          case 'OFF':
            p.off.push({ ...entry, node: condNode });
            break;
          case 'SET':
            p.set.push({ node: condNode, text, si: st.sentenceIndex });
            break;
          case 'RESET':
            p.reset.push({ node: condNode, text, si: st.sentenceIndex });
            break;
        }
      }
    }
  } catch (e) {
    if (e instanceof BuildError) {
      issues.push({ id: 'B_INTERNAL', level: 'error', code: 'B_CONSTRUCTION', message: e.message });
      return { ok: false, issues, decisions };
    }
    throw e;
  }

  // ---------------------------------------------------------------- rungs
  const rungs: Rung[] = [];
  for (const p of plans.values()) {
    const sentenceText = [...p.sentences].sort((a, b) => a - b).map((i) => pr.sentences[i]).filter(Boolean);
    rungs.push(...p.preRungs);
    const ent = entityOf(p.tag);
    const usesLatch = p.set.length + p.reset.length > 0;
    const usesOnOff = p.on.length + p.off.length > 0;

    if (usesLatch && usesOnOff) {
      issues.push({ id: `B_MIX_${p.tag}`, level: 'error', code: 'B_MIXED_LATCH', tag: p.tag, message: `${p.tag} is controlled both by latch/unlatch (SET/RESET) and by on/off conditions.`, suggestion: 'Use one style per output.' });
      continue;
    }
    // R10 conflicts.
    for (const on of p.on) {
      for (const off of p.off) {
        if (on.cond !== 'FB' && off.cond !== 'FB' && condToText(on.cond) === condToText(off.cond)) {
          issues.push({
            id: `B_CONFLICT_${p.tag}`, level: 'error', code: 'B_CONFLICTING_COMMANDS', tag: p.tag, sentenceIndex: off.si,
            message: `The same condition (${condToText(on.cond)}) both turns ${p.tag} ON (sentence ${on.si + 1}) and OFF (sentence ${off.si + 1}).`,
            suggestion: 'Correct the transcription so ON and OFF use different conditions.',
          });
        }
      }
    }
    if (usesLatch) {
      if (p.set.length === 0) issues.push({ id: `B_NOSET_${p.tag}`, level: 'error', code: 'B_RESET_WITHOUT_SET', tag: p.tag, message: `${p.tag} is reset but never set.` });
      for (const s of p.set) {
        const logic = p.permissives.length ? { kind: 'series' as const, id: id('S'), items: [s.node, ...p.permissives.map((x) => x.node)] } : s.node;
        rungs.push({ id: id('RG'), comment: `Latch ${p.tag}: ${s.text}`, logic, outputs: [{ kind: 'coil', id: id('O'), variant: 'SET', tag: p.tag }], source: { kind: 'parser', sentenceIndex: s.si, text: pr.sentences[s.si] } });
      }
      for (const r of p.reset) {
        rungs.push({ id: id('RG'), comment: `Unlatch ${p.tag}: ${r.text}`, logic: r.node, outputs: [{ kind: 'coil', id: id('O'), variant: 'RESET', tag: p.tag }], source: { kind: 'parser', sentenceIndex: r.si, text: pr.sentences[r.si] } });
      }
      if (p.reset.length === 0) issues.push({ id: `B_NORESET_${p.tag}`, level: 'warning', code: 'B_SET_WITHOUT_RESET', tag: p.tag, message: `${p.tag} is latched (SET) but nothing resets it.`, suggestion: 'Describe how the latch is reset, e.g. "reset the alarm when the reset button is pressed".' });
      decisions.push({ rule: 'R8', detail: `${p.tag}: SET/RESET coils` });
      continue;
    }
    if (p.on.length === 0 && p.off.length > 0) {
      issues.push({
        id: `B_NOON_${p.tag}`, level: 'error', code: 'B_NO_ON_CONDITION', tag: p.tag,
        message: `${p.tag} has stop conditions but nothing turns it on.`,
        suggestion: `Add an instruction such as "when the start button is pressed, turn on the ${p.tag.toLowerCase().replace(/_/g, ' ')}".`,
      });
      continue;
    }
    if (p.on.length === 0) continue;

    const onNode: LogicNode = p.on.length === 1 ? p.on[0].node! : { kind: 'parallel', id: id('P'), branches: p.on.map((o) => o.node!) };
    let logic: LogicNode;
    let comment: string;
    const offNodes = p.off.map((o) => negateNode(o.node!, id));
    // R1 simplification: a single stop condition that is exactly the inverse of the single start
    // condition needs no seal-in ("on when the motor runs, off when it stops" → follows the motor).
    const inverse =
      p.on.length === 1 && p.off.length === 1 && p.on[0].cond !== 'FB' && p.off[0].cond !== 'FB' && condToText(negateCond(p.on[0].cond)) === condToText(p.off[0].cond);
    if (inverse) {
      logic = p.permissives.length ? { kind: 'series', id: id('S'), items: [onNode, ...p.permissives.map((x) => x.node)] } : onNode;
      comment = `${p.tag}: ON while ${p.on[0].text} (stop condition is its inverse)`;
      decisions.push({ rule: 'R1-simplified', detail: `${p.tag}: OFF condition (${p.off[0].text}) is the inverse of the ON condition → direct coil, no seal-in` });
    } else if (p.off.length) {
      const seal: LogicNode = { kind: 'parallel', id: id('P'), branches: [onNode, { kind: 'contact', id: id('C'), variant: 'NO', tag: p.tag }] };
      logic = { kind: 'series', id: id('S'), items: [seal, ...offNodes, ...p.permissives.map((x) => x.node)] };
      comment = `${p.tag}: start ${p.on.map((o) => o.text).join(' OR ')}; stop ${p.off.map((o) => o.text).join(' OR ')}; seal-in`;
      decisions.push({ rule: 'R1', detail: `${p.tag}: seal-in circuit (ON: ${p.on.map((o) => o.text).join(' OR ')}; OFF: ${p.off.map((o) => o.text).join(' OR ')})` });
    } else {
      logic = p.permissives.length ? { kind: 'series', id: id('S'), items: [onNode, ...p.permissives.map((x) => x.node)] } : onNode;
      comment = `${p.tag}: ON while ${p.on.map((o) => o.text).join(' OR ')}`;
      decisions.push({ rule: 'R2', detail: `${p.tag}: direct coil, follows its condition` });
      const momentary = p.on.some((o) => o.cond !== 'FB' && hasMomentary(o.cond, entityOf));
      if (momentary) {
        issues.push({
          id: `B_MOMENTARY_${p.tag}`, level: 'warning', code: 'B_MOMENTARY_NO_LATCH', tag: p.tag,
          message: `${p.tag} is switched by a push button but no stop condition was given, so it is ON only while the button is held.`,
          suggestion: `To latch it, add a stop instruction, e.g. "when the stop button is pressed, turn off the ${p.tag.toLowerCase().replace(/_/g, ' ')}".`,
        });
      }
    }
    if (p.permissives.length) decisions.push({ rule: 'R1/R2', detail: `${p.tag}: permissive in series: ${p.permissives.map((x) => x.text).join(' AND ')}` });
    rungs.push({
      id: id('RG'),
      comment: comment + (sentenceText.length ? ` | "${sentenceText.join(' / ')}"` : ''),
      logic: flatten(logic),
      outputs: [{ kind: 'coil', id: id('O'), variant: 'OUT', tag: p.tag } as OutputElement],
      source: { kind: 'parser', sentenceIndex: [...p.sentences][0], text: sentenceText.join(' / ') },
    });
    if (ent?.safety) decisions.push({ rule: 'safety', detail: `${p.tag} is safety-related: standard logic only` });
  }

  if (issues.some((i) => i.level === 'error')) return { ok: false, issues, decisions };

  const ir: PlcProject = {
    schemaVersion: IR_SCHEMA_VERSION,
    projectName: opts.projectName,
    machineName: opts.machineName,
    standard: 'IEC_61131_3',
    target: opts.target as Target,
    platform: { manufacturer: opts.manufacturer, model: opts.model },
    tags,
    programs: [{ name: 'MAIN', comment: 'Generated from confirmed voice instruction', task: { name: 'MainTask', type: 'CYCLIC', intervalMs: 10 }, rungs }],
    generatedAt: new Date().toISOString(),
  };
  // Schema validation is mandatory: never return an IR that does not conform.
  const checked = PlcProject.safeParse(ir);
  if (!checked.success) {
    for (const z of checked.error.issues.slice(0, 10)) {
      issues.push({ id: `B_SCHEMA_${issues.length}`, level: 'error', code: 'B_SCHEMA', message: `Generated logic failed schema validation at ${z.path.join('.')}: ${z.message}` });
    }
    return { ok: false, issues, decisions };
  }
  return { ok: true, ir: checked.data, issues, decisions };
}

function hasMomentary(c: Cond, entityOf: (t: string) => Entity | undefined): boolean {
  if (c.t === 'atom') return !c.neg && entityOf(c.tag)?.deviceType === 'Push button';
  if (c.t === 'and' || c.t === 'or') return c.items.some((i) => hasMomentary(i, entityOf));
  return false;
}

/** Logical negation of a ladder network (De Morgan), used for stop conditions. */
export function negateNode(n: LogicNode, id: (k?: string) => string): LogicNode {
  switch (n.kind) {
    case 'contact':
      return { ...n, id: id('C'), variant: n.variant === 'NO' ? 'NC' : n.variant === 'NC' ? 'NO' : n.variant };
    case 'compare': {
      const inv = { EQ: 'NE', NE: 'EQ', GT: 'LE', LE: 'GT', LT: 'GE', GE: 'LT' } as const;
      return { ...n, id: id('K'), op: inv[n.op] };
    }
    case 'series':
      return { kind: 'parallel', id: id('P'), branches: n.items.map((i) => negateNode(i, id)) };
    case 'parallel':
      return { kind: 'series', id: id('S'), items: n.branches.map((i) => negateNode(i, id)) };
  }
}

function flatten(n: LogicNode): LogicNode {
  if (n.kind === 'series') {
    const items = n.items.map(flatten).flatMap((c) => (c.kind === 'series' ? c.items : [c]));
    return items.length === 1 ? items[0] : { ...n, items };
  }
  if (n.kind === 'parallel') {
    const branches = n.branches.map(flatten).flatMap((c) => (c.kind === 'parallel' ? c.branches : [c]));
    return branches.length === 1 ? branches[0] : { ...n, branches };
  }
  return n;
}
