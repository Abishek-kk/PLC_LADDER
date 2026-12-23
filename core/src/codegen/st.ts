/**
 * Deterministic IEC 61131-3 Structured Text generator.
 * Input: validated IR. Output: identical text for identical IR (except the date line).
 *
 * Ladder → ST semantics:
 *  - Rungs execute top to bottom; within a rung all outputs receive the same power value.
 *    With more than one output, the power is stored in a RUNG_n_PWR temporary first so
 *    an earlier output cannot change the condition seen by a later one (ladder semantics).
 *  - Edge contacts (P/N) become R_TRIG/F_TRIG instances called once per scan before use.
 */
import type { LogicNode, Operand, OutputElement, PlcProject, Rung, Tag } from '../ir/schema';
import { irHash, findTag } from '../ir/ops';

export interface StOptions {
  /** Omit the generation timestamp (used for consistency comparisons and tests). */
  omitTimestamp?: boolean;
}

export function formatTime(ms: number): string {
  let rest = ms;
  const h = Math.floor(rest / 3_600_000);
  rest -= h * 3_600_000;
  const m = Math.floor(rest / 60_000);
  rest -= m * 60_000;
  const s = Math.floor(rest / 1000);
  rest -= s * 1000;
  let out = 'T#';
  if (h) out += `${h}H`;
  if (m) out += `${m}M`;
  if (s) out += `${s}S`;
  if (rest || out === 'T#') out += `${rest}MS`;
  return out;
}

function sanitizeComment(s: string): string {
  return s.replace(/\(\*/g, '( *').replace(/\*\)/g, '* )').replace(/[\r\n]+/g, ' ');
}

interface Ctx {
  ir: PlcProject;
  edgeDecls: Array<{ name: string; type: 'R_TRIG' | 'F_TRIG' }>;
  pre: string[];
  rungNo: number;
  edgeSeq: number;
}

function operand(o: Operand, ctx: Ctx, realContext: boolean): string {
  if (o.kind === 'tag') return o.tag;
  if (realContext) return Number.isInteger(o.value) ? `${o.value}.0` : String(o.value);
  return String(o.value);
}

function isReal(o: Operand | undefined, ctx: Ctx): boolean {
  if (!o || o.kind !== 'tag') return false;
  return findTag(ctx.ir, o.tag)?.dataType === 'REAL';
}

const CMP = { EQ: '=', NE: '<>', GT: '>', GE: '>=', LT: '<', LE: '<=' } as const;

export function logicExpr(n: LogicNode | null, ctx: Ctx, parent: 'series' | 'parallel' | null = null): string {
  if (!n) return 'TRUE';
  switch (n.kind) {
    case 'contact': {
      if (n.variant === 'NO') return n.tag;
      if (n.variant === 'NC') return `NOT ${n.tag}`;
      const type = n.variant === 'P' ? 'R_TRIG' : 'F_TRIG';
      const name = `${n.variant === 'P' ? 'RT' : 'FT'}_R${ctx.rungNo}_${++ctx.edgeSeq}`;
      ctx.edgeDecls.push({ name, type });
      ctx.pre.push(`${name}(CLK := ${n.tag});`);
      return `${name}.Q`;
    }
    case 'compare': {
      const real = isReal(n.a, ctx) || isReal(n.b, ctx);
      return `(${operand(n.a, ctx, real)} ${CMP[n.op]} ${operand(n.b, ctx, real)})`;
    }
    case 'series': {
      const s = n.items.map((i) => logicExpr(i, ctx, 'series')).join(' AND ');
      return parent === 'parallel' && n.items.length > 1 ? `(${s})` : s;
    }
    case 'parallel': {
      // Always parenthesised: an OR group is a branch in the rung.
      return `(${n.branches.map((b) => logicExpr(b, ctx, 'parallel')).join(' OR ')})`;
    }
  }
}

function outputStmt(o: OutputElement, power: string, ctx: Ctx): string[] {
  switch (o.kind) {
    case 'coil':
      switch (o.variant) {
        case 'OUT':
          return [`${o.tag} := ${power};`];
        case 'NEG':
          return [`${o.tag} := NOT (${power});`];
        case 'SET':
          return [`IF ${power} THEN`, `    ${o.tag} := TRUE;`, `END_IF;`];
        case 'RESET':
          return [`IF ${power} THEN`, `    ${o.tag} := FALSE;`, `END_IF;`];
      }
      break;
    case 'timer':
      return [`${o.instance}(IN := ${power}, PT := ${formatTime(o.presetMs)});`];
    case 'counter':
      if (o.counterType === 'CTU') return [`${o.instance}(CU := ${power}, R := ${o.resetTag ?? 'FALSE'}, PV := ${o.preset});`];
      return [`${o.instance}(CD := ${power}, LD := ${o.resetTag ?? 'FALSE'}, PV := ${o.preset});`];
    case 'math': {
      const real = isReal(o.in1, ctx) || isReal(o.in2, ctx) || findTag(ctx.ir, o.out)?.dataType === 'REAL';
      const a = operand(o.in1, ctx, real);
      if (o.op === 'MOVE') return [`IF ${power} THEN`, `    ${o.out} := ${a};`, `END_IF;`];
      const b = o.in2 ? operand(o.in2, ctx, real) : '0';
      const sym = { ADD: '+', SUB: '-', MUL: '*', DIV: '/', MOD: 'MOD' }[o.op];
      const guard = (o.op === 'DIV' || o.op === 'MOD') && o.in2?.kind === 'tag' ? ` AND (${b} <> ${real ? '0.0' : '0'})` : '';
      return [`IF ${power}${guard} THEN`, `    ${o.out} := ${a} ${sym} ${b};`, `END_IF;`];
    }
  }
  return [];
}

function rungBody(r: Rung, index: number, ctx: Ctx): { lines: string[]; temp?: string } {
  ctx.rungNo = index + 1;
  ctx.edgeSeq = 0;
  ctx.pre = [];
  const expr = logicExpr(r.logic, ctx);
  const lines: string[] = [];
  lines.push(`(* Rung ${index + 1}${r.comment ? ': ' + sanitizeComment(r.comment) : ''} *)`);
  lines.push(...ctx.pre);
  if (r.outputs.length === 0) {
    lines.push(`(* rung has no output instruction *)`);
    return { lines };
  }
  let power = expr;
  let temp: string | undefined;
  if (r.outputs.length > 1) {
    temp = `RUNG_${index + 1}_PWR`;
    lines.push(`${temp} := ${expr};`);
    power = temp;
  }
  for (const o of r.outputs) lines.push(...outputStmt(o, power, ctx));
  return { lines, temp };
}

function decl(t: Tag): string {
  const parts = [`    ${t.name} : ${t.dataType};`];
  const comment = [t.address ? `${t.address}` : '', t.description ?? '', t.safetyRelated ? 'SAFETY-RELATED SIGNAL – standard logic only' : '']
    .filter(Boolean)
    .join(' | ');
  if (comment) parts.push(`(* ${sanitizeComment(comment)} *)`);
  return parts.join(' ');
}

export interface StResult {
  code: string;
  hash: string;
}

export function generateStructuredText(ir: PlcProject, opts: StOptions = {}): StResult {
  const hash = irHash(ir);
  const out: string[] = [];
  const header = [
    `(* ============================================================`,
    `   PLC VoiceLogic – generated IEC 61131-3 Structured Text`,
    `   Project : ${sanitizeComment(ir.projectName)}`,
    ir.machineName ? `   Machine : ${sanitizeComment(ir.machineName)}` : null,
    `   Target  : Generic IEC 61131-3${ir.platform?.manufacturer ? ` (project platform: ${sanitizeComment(ir.platform.manufacturer)}${ir.platform.model ? ' ' + sanitizeComment(ir.platform.model) : ''})` : ''}`,
    opts.omitTimestamp ? null : `   Generated: ${new Date().toISOString()}`,
    `   IR hash : ${hash}`,
    `   Generated from the validated intermediate representation.`,
    `   Review before use. Not a substitute for safety-rated hardware.`,
    `   ============================================================ *)`,
  ].filter((l): l is string => l !== null);
  out.push(...header, '');

  for (const program of ir.programs) {
    const ctx: Ctx = { ir, edgeDecls: [], pre: [], rungNo: 0, edgeSeq: 0 };
    const bodies = program.rungs.map((r, i) => rungBody(r, i, ctx));
    const temps = bodies.map((b) => b.temp).filter((t): t is string => !!t);

    out.push(`PROGRAM ${program.name}`);
    if (program.comment) out.push(`(* ${sanitizeComment(program.comment)} *)`);
    const inputs = ir.tags.filter((t) => t.direction === 'INPUT');
    const outputs = ir.tags.filter((t) => t.direction === 'OUTPUT');
    const internals = ir.tags.filter((t) => t.direction === 'INTERNAL');
    if (inputs.length) out.push('VAR_INPUT', ...inputs.map(decl), 'END_VAR');
    if (outputs.length) out.push('VAR_OUTPUT', ...outputs.map(decl), 'END_VAR');
    const fbs = internals.filter((t) => !['BOOL', 'INT', 'DINT', 'REAL', 'TIME', 'WORD'].includes(t.dataType));
    const mem = internals.filter((t) => ['BOOL', 'INT', 'DINT', 'REAL', 'TIME', 'WORD'].includes(t.dataType));
    if (mem.length || fbs.length || ctx.edgeDecls.length || temps.length) {
      out.push('VAR');
      if (mem.length) out.push('    (* Internal memory *)', ...mem.map(decl));
      if (fbs.length) out.push('    (* Timer / counter instances *)', ...fbs.map(decl));
      if (ctx.edgeDecls.length) out.push('    (* Edge detection *)', ...ctx.edgeDecls.map((e) => `    ${e.name} : ${e.type};`));
      if (temps.length) out.push('    (* Rung power (multiple outputs) *)', ...temps.map((t) => `    ${t} : BOOL;`));
      out.push('END_VAR');
    }
    out.push('');
    if (program.rungs.length === 0) out.push('(* no rungs *)');
    for (const b of bodies) out.push(...b.lines, '');
    out.push('END_PROGRAM', '');
  }
  // I/O mapping documentation (addresses are platform-specific; listed for reference).
  const addressed = ir.tags.filter((t) => t.address);
  if (addressed.length) {
    out.push('(* I/O mapping', ...addressed.map((t) => `   ${t.name.padEnd(24)} ${t.address}${t.hardwareModule ? `  module ${t.hardwareModule}` : ''}${t.channel !== undefined ? ` ch ${t.channel}` : ''}`), '*)', '');
  }
  return { code: out.join('\n'), hash };
}

/** Extract the IR hash written into a generated ST header. */
export function stHashFromCode(code: string): string | null {
  const m = code.match(/IR hash\s*:\s*([0-9a-f]{8})/);
  return m ? m[1] : null;
}
