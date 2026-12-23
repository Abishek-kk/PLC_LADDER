import { describe, it, expect } from 'vitest';
import {
  type PlcProject,
  type Rung,
  type Tag,
  emptyProject,
  renderLadderSvg,
  generateStructuredText,
  validateProject,
  initialState,
  scan,
  runScans,
  insertParallel,
  insertSeries,
  removeLogicNode,
  renameTagEverywhere,
  irHash,
  autoAssignIecAddresses,
  getAdapter,
  safeParseIr,
} from '../src';

const tag = (name: string, dataType: Tag['dataType'], direction: Tag['direction'], extra: Partial<Tag> = {}): Tag => ({ name, dataType, direction, ...extra });

function project(tags: Tag[], rungs: Rung[]): PlcProject {
  const p = emptyProject('Unit');
  p.tags = tags;
  p.programs[0].rungs = rungs;
  return p;
}

const startStop = (): PlcProject =>
  project(
    [tag('START', 'BOOL', 'INPUT'), tag('STOP', 'BOOL', 'INPUT'), tag('MOTOR', 'BOOL', 'OUTPUT')],
    [
      {
        id: 'R1',
        logic: {
          kind: 'series', id: 'S1',
          items: [
            { kind: 'parallel', id: 'P1', branches: [{ kind: 'contact', id: 'C1', variant: 'NO', tag: 'START' }, { kind: 'contact', id: 'C2', variant: 'NO', tag: 'MOTOR' }] },
            { kind: 'contact', id: 'C3', variant: 'NC', tag: 'STOP' },
          ],
        },
        outputs: [{ kind: 'coil', id: 'O1', variant: 'OUT', tag: 'MOTOR' }],
      },
    ],
  );

describe('ladder renderer', () => {
  const full = project(
    [
      tag('A', 'BOOL', 'INPUT'), tag('B', 'BOOL', 'INPUT'), tag('Y', 'BOOL', 'OUTPUT'), tag('L', 'BOOL', 'OUTPUT'),
      tag('T1', 'TON', 'INTERNAL'), tag('C1', 'CTU', 'INTERNAL'), tag('LEVEL', 'REAL', 'INPUT'), tag('X', 'INT', 'INTERNAL'),
    ],
    [
      { id: 'R1', logic: { kind: 'contact', id: 'c1', variant: 'NO', tag: 'A' }, outputs: [{ kind: 'coil', id: 'o1', variant: 'OUT', tag: 'Y' }] },
      { id: 'R2', logic: { kind: 'contact', id: 'c2', variant: 'NC', tag: 'B' }, outputs: [{ kind: 'coil', id: 'o2', variant: 'SET', tag: 'L' }] },
      { id: 'R3', logic: { kind: 'contact', id: 'c3', variant: 'NO', tag: 'B' }, outputs: [{ kind: 'coil', id: 'o3', variant: 'RESET', tag: 'L' }] },
      { id: 'R4', logic: { kind: 'parallel', id: 'p4', branches: [{ kind: 'contact', id: 'c4', variant: 'NO', tag: 'A' }, { kind: 'contact', id: 'c5', variant: 'NO', tag: 'B' }] }, outputs: [{ kind: 'timer', id: 't1', timerType: 'TON', instance: 'T1', presetMs: 1500 }] },
      { id: 'R5', logic: { kind: 'contact', id: 'c6', variant: 'P', tag: 'A' }, outputs: [{ kind: 'counter', id: 'k1', counterType: 'CTU', instance: 'C1', preset: 3, resetTag: 'B' }] },
      { id: 'R6', logic: { kind: 'compare', id: 'q1', op: 'GT', a: { kind: 'tag', tag: 'LEVEL' }, b: { kind: 'const', value: 80 } }, outputs: [{ kind: 'math', id: 'm1', op: 'ADD', in1: { kind: 'tag', tag: 'X' }, in2: { kind: 'const', value: 1 }, out: 'X' }] },
    ],
  );
  const { svg } = renderLadderSvg(full);

  it('draws power rails and one group per rung', () => {
    expect(svg.startsWith('<svg')).toBe(true);
    expect((svg.match(/data-rung=/g) ?? []).length).toBe(6);
  });
  it.each([
    ['NO contact', 'c1'], ['NC contact', 'c2'], ['output coil', 'o1'], ['set coil', 'o2'], ['reset coil', 'o3'],
    ['parallel branch contacts', 'c4'], ['timer block', 't1'], ['counter block', 'k1'], ['comparison', 'q1'], ['arithmetic', 'm1'],
  ])('renders %s with its IR id', (_n, id) => {
    expect(svg).toContain(`data-id="${id}"`);
  });
  it('labels instructions with tags and FB types', () => {
    for (const s of ['TON', 'CTU', 'ADD', 'LEVEL', 'PT T#1S500MS', 'PV 3', '>S<', '>R<']) expect(svg).toContain(s);
  });
  it('every drawn instruction corresponds to an IR element', () => {
    const ids = [...svg.matchAll(/data-id="([^"]+)"/g)].map((m) => m[1]);
    const irIds = ['c1', 'c2', 'c3', 'c4', 'c5', 'c6', 'q1', 'o1', 'o2', 'o3', 't1', 'k1', 'm1'];
    expect(ids.sort()).toEqual(irIds.sort());
  });
  it('generates matching ST for every element', () => {
    const code = generateStructuredText(full, { omitTimestamp: true }).code;
    expect(code).toContain('Y := A;');
    expect(code).toContain('IF NOT B THEN\n    L := TRUE;');
    expect(code).toContain('T1(IN := (A OR B), PT := T#1S500MS);');
    expect(code).toContain('RT_R5_1(CLK := A);');
    expect(code).toContain('C1(CU := RT_R5_1.Q, R := B, PV := 3);');
    expect(code).toContain('IF (LEVEL > 80.0) THEN\n    X := X + 1;');
    expect(code).toContain('RT_R5_1 : R_TRIG;');
  });
});

describe('IR editing operations', () => {
  it('inserts in series and parallel, removes and normalises', () => {
    let logic = startStop().programs[0].rungs[0].logic;
    logic = insertSeries(logic, 'C3', { kind: 'contact', id: 'N1', variant: 'NO', tag: 'GUARD' });
    expect(JSON.stringify(logic)).toContain('"N1"');
    logic = insertParallel(logic, 'N1', { kind: 'contact', id: 'N2', variant: 'NO', tag: 'BYPASS' });
    expect(JSON.stringify(logic)).toMatch(/"parallel".*"N1".*"N2"/);
    logic = removeLogicNode(logic, 'N2');
    logic = removeLogicNode(logic, 'N1');
    expect(logic).toEqual(startStop().programs[0].rungs[0].logic);
  });
  it('renames a tag across the project', () => {
    const p = renameTagEverywhere(startStop(), 'MOTOR', 'PUMP');
    expect(generateStructuredText(p).code).toContain('PUMP := (START OR PUMP) AND NOT STOP;');
  });
});

describe('validator', () => {
  const codes = (p: unknown, o = {}) => validateProject(p, o).messages.map((m) => m.code);

  it('valid project', () => {
    const r = validateProject(startStop());
    expect(r.status).toBe('valid');
  });
  it('undefined tag', () => {
    const p = startStop();
    p.tags = p.tags.filter((t) => t.name !== 'STOP');
    expect(codes(p)).toContain('V010_UNDEFINED_TAG');
  });
  it('duplicate tag', () => {
    const p = startStop();
    p.tags.push(tag('START', 'BOOL', 'INPUT'));
    expect(codes(p)).toContain('V011_DUPLICATE_TAG');
  });
  it('wrong data type on contact', () => {
    const p = startStop();
    p.tags[0] = tag('START', 'INT', 'INPUT');
    expect(codes(p)).toContain('V020_CONTACT_TYPE');
  });
  it('invalid timer: zero preset rejected by schema, wrong instance type caught', () => {
    const p = startStop();
    p.tags.push(tag('T1', 'TOF', 'INTERNAL'));
    p.programs[0].rungs.push({ id: 'R2', logic: { kind: 'contact', id: 'x1', variant: 'NO', tag: 'START' }, outputs: [{ kind: 'timer', id: 'x2', timerType: 'TON', instance: 'T1', presetMs: 1000 }] });
    expect(codes(p)).toContain('V024_TIMER_TYPE');
    (p.programs[0].rungs[1].outputs[0] as { presetMs: number }).presetMs = 0;
    expect(codes(p)).toContain('V001_SCHEMA');
  });
  it('invalid counter', () => {
    const p = startStop();
    p.tags.push(tag('C1', 'CTU', 'INTERNAL'));
    p.programs[0].rungs.push({ id: 'R2', logic: { kind: 'contact', id: 'x1', variant: 'NO', tag: 'START' }, outputs: [{ kind: 'counter', id: 'x2', counterType: 'CTU', instance: 'C1', preset: 0 }] });
    expect(codes(p)).toContain('V001_SCHEMA');
  });
  it('invalid and duplicate addresses', () => {
    const p = startStop();
    p.tags[0].address = '%QX0.0';
    expect(codes(p)).toContain('V090_INVALID_ADDRESS');
    p.tags[0].address = '%IX0.0';
    p.tags[1].address = '%IX0.0';
    expect(codes(p)).toContain('V091_DUPLICATE_ADDRESS');
  });
  it('conflicting output (double coil)', () => {
    const p = startStop();
    p.programs[0].rungs.push({ id: 'R2', logic: { kind: 'contact', id: 'x1', variant: 'NO', tag: 'START' }, outputs: [{ kind: 'coil', id: 'x2', variant: 'OUT', tag: 'MOTOR' }] });
    expect(codes(p)).toContain('V051_DOUBLE_COIL');
  });
  it('missing forward/reverse interlock', () => {
    const p = project(
      [tag('FWD_PB', 'BOOL', 'INPUT'), tag('REV_PB', 'BOOL', 'INPUT'), tag('MOTOR_FORWARD', 'BOOL', 'OUTPUT'), tag('MOTOR_REVERSE', 'BOOL', 'OUTPUT')],
      [
        { id: 'R1', logic: { kind: 'contact', id: 'a', variant: 'NO', tag: 'FWD_PB' }, outputs: [{ kind: 'coil', id: 'b', variant: 'OUT', tag: 'MOTOR_FORWARD' }] },
        { id: 'R2', logic: { kind: 'contact', id: 'c', variant: 'NO', tag: 'REV_PB' }, outputs: [{ kind: 'coil', id: 'd', variant: 'OUT', tag: 'MOTOR_REVERSE' }] },
      ],
    );
    expect(codes(p)).toContain('V070_MISSING_INTERLOCK');
  });
  it('writing to an input and seal-in without stop', () => {
    const p = project([tag('A', 'BOOL', 'INPUT'), tag('Y', 'BOOL', 'OUTPUT')], [
      { id: 'R1', logic: { kind: 'contact', id: 'a', variant: 'NO', tag: 'Y' }, outputs: [{ kind: 'coil', id: 'b', variant: 'OUT', tag: 'A' }] },
      { id: 'R2', logic: { kind: 'parallel', id: 'p', branches: [{ kind: 'contact', id: 'c', variant: 'NO', tag: 'A' }, { kind: 'contact', id: 'd', variant: 'NO', tag: 'Y' }] }, outputs: [{ kind: 'coil', id: 'e', variant: 'OUT', tag: 'Y' }] },
    ]);
    const c = codes(p);
    expect(c).toContain('V050_WRITE_INPUT');
    expect(c).toContain('V071_SEAL_WITHOUT_STOP');
  });
  it('contradictory conditions', () => {
    const p = startStop();
    p.programs[0].rungs[0].logic = { kind: 'series', id: 's', items: [{ kind: 'contact', id: 'a', variant: 'NO', tag: 'START' }, { kind: 'contact', id: 'b', variant: 'NC', tag: 'START' }] };
    expect(codes(p)).toContain('V060_CONTRADICTION');
  });
  it('vendor adapters that are not implemented refuse to compile', () => {
    expect(() => getAdapter('SIEMENS').compile(startStop())).toThrow(/not implemented/);
  });
  it('diagram/code inconsistency', () => {
    const p = startStop();
    const code = generateStructuredText(p).code;
    expect(codes(p, { stCode: code })).not.toContain('V100_CODE_INCONSISTENT');
    const edited = renameTagEverywhere(p, 'MOTOR', 'PUMP');
    expect(codes(edited, { stCode: code })).toContain('V100_CODE_INCONSISTENT');
    expect(codes(edited, { stCode: code + '\n(* edit *)', stManual: true })).toContain('V100_CODE_MANUAL');
  });
});

describe('simulator (scan cycle)', () => {
  it('start/stop seal-in', () => {
    const p = startStop();
    let s = initialState(p);
    s = scan(p, s, { START: true, STOP: false });
    expect(s.values.MOTOR).toBe(true);
    s = scan(p, s, { START: false, STOP: false });
    expect(s.values.MOTOR).toBe(true); // sealed in
    s = scan(p, s, { START: false, STOP: true });
    expect(s.values.MOTOR).toBe(false);
    expect(s.rungPower.R1).toBe(false);
  });
  it('TON timing', () => {
    const p = project([tag('A', 'BOOL', 'INPUT'), tag('Y', 'BOOL', 'OUTPUT'), tag('T1', 'TON', 'INTERNAL')], [
      { id: 'R1', logic: { kind: 'contact', id: 'a', variant: 'NO', tag: 'A' }, outputs: [{ kind: 'timer', id: 't', timerType: 'TON', instance: 'T1', presetMs: 1000 }] },
      { id: 'R2', logic: { kind: 'contact', id: 'b', variant: 'NO', tag: 'T1.Q' }, outputs: [{ kind: 'coil', id: 'y', variant: 'OUT', tag: 'Y' }] },
    ]);
    let s = runScans(p, initialState(p), { A: true }, 10, 100); // ET: 0,100..900
    expect(s.values.Y).toBe(false);
    s = scan(p, s, { A: true }, 100);
    expect(s.timers.T1.Q).toBe(true);
    expect(s.values.Y).toBe(true);
    s = scan(p, s, { A: false }, 100);
    expect(s.timers.T1.ET).toBe(0);
    expect(s.values.Y).toBe(false);
  });
  it('TOF and TP timing', () => {
    const p = project([tag('A', 'BOOL', 'INPUT'), tag('T1', 'TOF', 'INTERNAL'), tag('T2', 'TP', 'INTERNAL')], [
      { id: 'R1', logic: { kind: 'contact', id: 'a', variant: 'NO', tag: 'A' }, outputs: [{ kind: 'timer', id: 't', timerType: 'TOF', instance: 'T1', presetMs: 300 }, { kind: 'timer', id: 'u', timerType: 'TP', instance: 'T2', presetMs: 300 }] },
    ]);
    let s = scan(p, initialState(p), { A: true }, 100);
    expect(s.timers.T1.Q && s.timers.T2.Q).toBe(true);
    s = runScans(p, s, { A: false }, 2, 100);
    expect(s.timers.T1.Q).toBe(true);
    s = runScans(p, s, { A: false }, 2, 100);
    expect(s.timers.T1.Q).toBe(false);
    expect(s.timers.T2.Q).toBe(false);
  });
  it('CTU counts rising edges and resets', () => {
    const p = project([tag('S', 'BOOL', 'INPUT'), tag('R', 'BOOL', 'INPUT'), tag('C1', 'CTU', 'INTERNAL')], [
      { id: 'R1', logic: { kind: 'contact', id: 'a', variant: 'NO', tag: 'S' }, outputs: [{ kind: 'counter', id: 'c', counterType: 'CTU', instance: 'C1', preset: 3, resetTag: 'R' }] },
    ]);
    let s = initialState(p);
    for (let i = 0; i < 3; i++) {
      s = scan(p, s, { S: true });
      s = scan(p, s, { S: true }); // held: no extra count
      s = scan(p, s, { S: false });
    }
    expect(s.counters.C1.CV).toBe(3);
    expect(s.counters.C1.Q).toBe(true);
    s = scan(p, s, { R: true });
    expect(s.counters.C1.CV).toBe(0);
  });
});

describe('critical consistency: diagram and code come from the same IR', () => {
  it('a change in the IR appears in both the ladder SVG and the ST, and changes the hash', () => {
    const p1 = startStop();
    const h1 = irHash(p1);
    const p2 = renameTagEverywhere(p1, 'START', 'START_PB');
    p2.programs[0].rungs[0].logic = insertSeries(p2.programs[0].rungs[0].logic, 'C3', { kind: 'contact', id: 'G1', variant: 'NO', tag: 'GUARD' });
    p2.tags.push(tag('GUARD', 'BOOL', 'INPUT'));
    expect(irHash(p2)).not.toBe(h1);
    const svg = renderLadderSvg(p2).svg;
    const code = generateStructuredText(p2).code;
    for (const out of [svg, code]) {
      expect(out).toContain('START_PB');
      expect(out).toContain('GUARD');
    }
    expect(code).toContain(`IR hash : ${irHash(p2)}`);
    expect(safeParseIr(p2).success).toBe(true);
  });
});

describe('IEC adapter', () => {
  it('auto-assigns valid, unique addresses', () => {
    const p = startStop();
    p.tags = autoAssignIecAddresses(p.tags);
    expect(p.tags.map((t) => t.address)).toEqual(['%IX0.0', '%IX0.1', '%QX0.0']);
    expect(validateProject(p).messages.filter((m) => m.code.startsWith('V09'))).toHaveLength(0);
  });
});
