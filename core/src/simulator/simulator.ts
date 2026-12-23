/**
 * Scan-cycle simulator for supported IR instructions.
 *
 * One call to `scan` = one PLC scan:
 *   1. Copy the input image (values set by the user) into memory.
 *   2. Execute rungs top to bottom. Each rung's power is evaluated from current memory
 *      (outputs written by earlier rungs in the same scan are visible to later rungs),
 *      then delivered to all of its outputs.
 *   3. Advance simulated time by `dtMs` (timers integrate per scan).
 *
 * This is an offline software model. It is not connected to any physical PLC or I/O.
 */
import type { LogicNode, Operand, OutputElement, PlcProject } from '../ir/schema';
import { allRungs, baseTag, findTag } from '../ir/ops';

export interface TimerState { IN: boolean; Q: boolean; ET: number; PT: number }
export interface CounterState { CV: number; Q: boolean; PV: number; prevIn: boolean }

export interface SimState {
  time: number;
  scans: number;
  values: Record<string, boolean | number>;
  timers: Record<string, TimerState>;
  counters: Record<string, CounterState>;
  edgeMemory: Record<string, boolean>;
  rungPower: Record<string, boolean>;
  /** Per element: does it conduct, and is power present at its right side. */
  elements: Record<string, { conducts: boolean; powered: boolean }>;
  faults: string[];
}

export function initialState(ir: PlcProject): SimState {
  const values: Record<string, boolean | number> = {};
  const timers: Record<string, TimerState> = {};
  const counters: Record<string, CounterState> = {};
  for (const t of ir.tags) {
    if (t.dataType === 'BOOL') values[t.name] = typeof t.initialValue === 'boolean' ? t.initialValue : false;
    else if (['INT', 'DINT', 'REAL', 'WORD', 'TIME'].includes(t.dataType)) values[t.name] = typeof t.initialValue === 'number' ? t.initialValue : 0;
    else if (['TON', 'TOF', 'TP'].includes(t.dataType)) timers[t.name] = { IN: false, Q: false, ET: 0, PT: 0 };
    else if (['CTU', 'CTD'].includes(t.dataType)) counters[t.name] = { CV: 0, Q: false, PV: 0, prevIn: false };
  }
  return { time: 0, scans: 0, values, timers, counters, edgeMemory: {}, rungPower: {}, elements: {}, faults: [] };
}

function read(ref: string, s: SimState): boolean | number {
  const dot = ref.indexOf('.');
  if (dot < 0) return s.values[ref] ?? false;
  const base = ref.slice(0, dot);
  const member = ref.slice(dot + 1).toUpperCase();
  const t = s.timers[base];
  if (t) return member === 'Q' ? t.Q : member === 'ET' ? t.ET : member === 'IN' ? t.IN : member === 'PT' ? t.PT : false;
  const c = s.counters[base];
  if (c) return member === 'Q' ? c.Q : member === 'CV' ? c.CV : member === 'PV' ? c.PV : false;
  return false;
}

const num = (o: Operand, s: SimState): number => (o.kind === 'const' ? o.value : Number(read(o.tag, s)));

function evalNode(n: LogicNode, powerIn: boolean, s: SimState): boolean {
  switch (n.kind) {
    case 'contact': {
      const v = Boolean(read(n.tag, s));
      let conducts: boolean;
      if (n.variant === 'NO') conducts = v;
      else if (n.variant === 'NC') conducts = !v;
      else {
        // Edge contacts: each instance keeps its own previous value (like an R_TRIG/F_TRIG instance).
        const prev = s.edgeMemory[n.id] ?? false;
        conducts = n.variant === 'P' ? v && !prev : !v && prev;
        s.edgeMemory[n.id] = v;
      }
      const out = powerIn && conducts;
      s.elements[n.id] = { conducts, powered: out };
      return out;
    }
    case 'compare': {
      const a = num(n.a, s);
      const b = num(n.b, s);
      const r = { EQ: a === b, NE: a !== b, GT: a > b, GE: a >= b, LT: a < b, LE: a <= b }[n.op];
      s.elements[n.id] = { conducts: r, powered: powerIn && r };
      return powerIn && r;
    }
    case 'series': {
      let p = powerIn;
      for (const i of n.items) p = evalNode(i, p, s);
      s.elements[n.id] = { conducts: p, powered: p };
      return p;
    }
    case 'parallel': {
      let out = false;
      for (const b of n.branches) out = evalNode(b, powerIn, s) || out;
      s.elements[n.id] = { conducts: out, powered: out };
      return out;
    }
  }
}

function execOutput(o: OutputElement, power: boolean, s: SimState, dt: number, ir: PlcProject) {
  switch (o.kind) {
    case 'coil': {
      if (o.variant === 'OUT') s.values[o.tag] = power;
      else if (o.variant === 'NEG') s.values[o.tag] = !power;
      else if (o.variant === 'SET' && power) s.values[o.tag] = true;
      else if (o.variant === 'RESET' && power) s.values[o.tag] = false;
      s.elements[o.id] = { conducts: Boolean(s.values[o.tag]), powered: power };
      break;
    }
    case 'timer': {
      const t = (s.timers[o.instance] ??= { IN: false, Q: false, ET: 0, PT: o.presetMs });
      const prevIn = t.IN;
      t.PT = o.presetMs;
      if (o.timerType === 'TON') {
        if (power) {
          t.ET = prevIn ? Math.min(t.PT, t.ET + dt) : 0;
          t.Q = t.ET >= t.PT;
        } else {
          t.ET = 0;
          t.Q = false;
        }
      } else if (o.timerType === 'TOF') {
        if (power) {
          t.Q = true;
          t.ET = 0;
        } else if (t.Q) {
          t.ET = prevIn ? 0 : Math.min(t.PT, t.ET + dt);
          if (t.ET >= t.PT) t.Q = false;
        }
      } else {
        // TP: pulse of PT on rising edge; not retriggerable while running.
        if (!t.Q && power && !prevIn && t.ET === 0) {
          t.Q = true;
          t.ET = 0;
        } else if (t.Q) {
          t.ET = Math.min(t.PT, t.ET + dt);
          if (t.ET >= t.PT) t.Q = false;
        } else if (!power) {
          t.ET = 0;
        }
      }
      t.IN = power;
      s.elements[o.id] = { conducts: t.Q, powered: power };
      break;
    }
    case 'counter': {
      const c = (s.counters[o.instance] ??= { CV: 0, Q: false, PV: o.preset, prevIn: false });
      c.PV = o.preset;
      const rst = o.resetTag ? Boolean(read(o.resetTag, s)) : false;
      if (o.counterType === 'CTU') {
        if (rst) c.CV = 0;
        else if (power && !c.prevIn && c.CV < 32767) c.CV++;
        c.Q = c.CV >= c.PV;
      } else {
        if (rst) c.CV = c.PV;
        else if (power && !c.prevIn && c.CV > -32768) c.CV--;
        c.Q = c.CV <= 0;
      }
      c.prevIn = power;
      s.elements[o.id] = { conducts: c.Q, powered: power };
      break;
    }
    case 'math': {
      if (power) {
        const a = num(o.in1, s);
        const b = o.in2 ? num(o.in2, s) : 0;
        let r: number | null;
        switch (o.op) {
          case 'ADD': r = a + b; break;
          case 'SUB': r = a - b; break;
          case 'MUL': r = a * b; break;
          case 'DIV': r = b === 0 ? null : a / b; break;
          case 'MOD': r = b === 0 ? null : a % b; break;
          case 'MOVE': r = a; break;
        }
        if (r === null) {
          if (!s.faults.includes(`${o.op} by zero in ${o.out}`)) s.faults.push(`${o.op} by zero in ${o.out}`);
        } else {
          const type = findTag(ir, o.out)?.dataType;
          s.values[o.out] = type === 'REAL' ? r : Math.trunc(r);
        }
      }
      s.elements[o.id] = { conducts: power, powered: power };
      break;
    }
  }
}

/** Execute one scan. Returns a new state; the input state is not mutated. */
export function scan(ir: PlcProject, prev: SimState, inputs: Record<string, boolean | number>, dtMs = 100): SimState {
  const s: SimState = JSON.parse(JSON.stringify(prev));
  s.elements = {};
  s.rungPower = {};
  for (const t of ir.tags) {
    if (t.direction === 'INPUT' && inputs[t.name] !== undefined) s.values[t.name] = inputs[t.name];
  }
  for (const { rung } of allRungs(ir)) {
    const power = rung.logic ? evalNode(rung.logic, true, s) : true;
    s.rungPower[rung.id] = power;
    for (const o of rung.outputs) execOutput(o, power, s, dtMs, ir);
  }
  s.time += dtMs;
  s.scans += 1;
  return s;
}

/** Run several scans with constant inputs (used by the API and tests). */
export function runScans(ir: PlcProject, state: SimState, inputs: Record<string, boolean | number>, count: number, dtMs = 100): SimState {
  let s = state;
  for (let i = 0; i < count; i++) s = scan(ir, s, inputs, dtMs);
  return s;
}

export function outputSnapshot(ir: PlcProject, s: SimState): Record<string, boolean | number> {
  const out: Record<string, boolean | number> = {};
  for (const t of ir.tags) if (t.direction === 'OUTPUT') out[t.name] = s.values[baseTag(t.name)] ?? false;
  return out;
}
