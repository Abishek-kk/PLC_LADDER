/**
 * Industrial logic validator (static analysis of the IR).
 *
 * Static validation finds structural and logical defects. It does not prove
 * that a machine is safe or behaves correctly in every physical condition.
 */
import { PlcProject, type LogicNode, type Tag, type ContactNode } from '../ir/schema';
import { allRungs, baseTag, findTag, logicTagRefs, outputReadRefs, outputWriteRef, walkLogic, irHash } from '../ir/ops';
import { getAdapter } from '../adapters';
import { stHashFromCode } from '../codegen/st';

export type Severity = 'error' | 'warning' | 'info';

export interface ValidationMessage {
  id: string;
  code: string;
  severity: Severity;
  description: string;
  rung?: number;
  rungId?: string;
  tag?: string;
  recommendation: string;
}

export interface ValidationResult {
  status: 'valid' | 'warning' | 'error';
  messages: ValidationMessage[];
  counts: Record<Severity, number>;
  irHash?: string;
}

export interface ValidationOptions {
  /** Current ST code and whether it was manually modified (for diagram/code consistency). */
  stCode?: string;
  stManual?: boolean;
  /** Design rule: motors should reference an overload/fault signal. */
  requireFaultHandling?: boolean;
}

const FB_MEMBERS: Record<string, Record<string, 'BOOL' | 'TIME' | 'INT'>> = {
  TON: { Q: 'BOOL', IN: 'BOOL', ET: 'TIME', PT: 'TIME' },
  TOF: { Q: 'BOOL', IN: 'BOOL', ET: 'TIME', PT: 'TIME' },
  TP: { Q: 'BOOL', IN: 'BOOL', ET: 'TIME', PT: 'TIME' },
  CTU: { Q: 'BOOL', CU: 'BOOL', R: 'BOOL', CV: 'INT', PV: 'INT' },
  CTD: { Q: 'BOOL', CD: 'BOOL', LD: 'BOOL', CV: 'INT', PV: 'INT' },
  CTUD: { QU: 'BOOL', QD: 'BOOL', CV: 'INT', PV: 'INT' },
  R_TRIG: { Q: 'BOOL', CLK: 'BOOL' },
  F_TRIG: { Q: 'BOOL', CLK: 'BOOL' },
};
const NUMERIC = new Set(['INT', 'DINT', 'REAL', 'WORD', 'TIME']);

/** Resolve the data type of a reference such as "MOTOR" or "T_PUMP.Q". */
function refType(ir: PlcProject, ref: string): { type: string | null; error?: string } {
  const tag = findTag(ir, ref);
  if (!tag) return { type: null };
  const dot = ref.indexOf('.');
  if (dot < 0) return { type: tag.dataType };
  const member = ref.slice(dot + 1).toUpperCase();
  const members = FB_MEMBERS[tag.dataType];
  if (!members) return { type: null, error: `${tag.name} is ${tag.dataType} and has no member "${member}".` };
  if (!members[member]) return { type: null, error: `${tag.dataType} has no member "${member}" (valid: ${Object.keys(members).join(', ')}).` };
  return { type: members[member] };
}

export function validateProject(input: unknown, opts: ValidationOptions = {}): ValidationResult {
  const messages: ValidationMessage[] = [];
  let seq = 0;
  const add = (m: Omit<ValidationMessage, 'id'>) => messages.push({ id: `V${String(++seq).padStart(3, '0')}`, ...m });

  const parsed = PlcProject.safeParse(input);
  if (!parsed.success) {
    for (const iss of parsed.error.issues.slice(0, 50)) {
      add({ code: 'V001_SCHEMA', severity: 'error', description: `Invalid structure at ${iss.path.join('.') || '(root)'}: ${iss.message}`, recommendation: 'Correct the element in the editor; the IR must conform to the schema before code can be generated.' });
    }
    return finish(messages);
  }
  const ir = parsed.data;
  const adapter = getAdapter(ir.target);

  // ------------------------------------------------------------ tags
  const seen = new Map<string, Tag>();
  for (const t of ir.tags) {
    const k = t.name.toUpperCase();
    if (seen.has(k)) add({ code: 'V011_DUPLICATE_TAG', severity: 'error', description: `Tag ${t.name} is declared more than once.`, tag: t.name, recommendation: 'Remove or rename the duplicate in I/O Configuration.' });
    seen.set(k, t);
    const addrErr = adapter.validateAddress(t);
    if (addrErr) add({ code: 'V090_INVALID_ADDRESS', severity: 'error', description: addrErr, tag: t.name, recommendation: `Use ${adapter.addressing.example} style addresses for ${adapter.name}.` });
    if (t.direction !== 'INTERNAL' && ['TON', 'TOF', 'TP', 'CTU', 'CTD', 'CTUD', 'R_TRIG', 'F_TRIG'].includes(t.dataType))
      add({ code: 'V024_FB_DIRECTION', severity: 'error', description: `Function block instance ${t.name} must be INTERNAL, not ${t.direction}.`, tag: t.name, recommendation: 'Set direction to INTERNAL.' });
  }
  const addrMap = new Map<string, string>();
  for (const t of ir.tags) {
    if (!t.address) continue;
    const a = t.address.toUpperCase();
    const other = addrMap.get(a);
    if (other) add({ code: 'V091_DUPLICATE_ADDRESS', severity: 'error', description: `Address ${t.address} is assigned to both ${other} and ${t.name}.`, tag: t.name, recommendation: 'Give each physical I/O point a unique address.' });
    else addrMap.set(a, t.name);
  }

  // ------------------------------------------------------------ rungs
  const ids = new Set<string>();
  const coilWriters = new Map<string, Array<{ rung: number; variant: string }>>();
  const fbUse = new Map<string, number[]>();
  const readTags = new Set<string>();
  const writtenTags = new Set<string>();

  for (const { rung, index } of allRungs(ir)) {
    const rn = index + 1;
    const at = { rung: rn, rungId: rung.id };
    const checkId = (id: string) => {
      if (ids.has(id)) add({ ...at, code: 'V005_DUPLICATE_ID', severity: 'error', description: `Element id ${id} is used more than once.`, recommendation: 'Delete and re-add the element.' });
      ids.add(id);
    };
    checkId(rung.id);
    walkLogic(rung.logic, (n) => checkId(n.id));
    rung.outputs.forEach((o) => checkId(o.id));

    if (rung.outputs.length === 0)
      add({ ...at, code: 'V030_EMPTY_RUNG', severity: 'error', description: `Rung ${rn} has no output instruction.`, recommendation: 'Add a coil, timer, counter or math box, or delete the rung.' });
    if (rung.logic === null && rung.outputs.length > 0)
      add({ ...at, code: 'V031_UNCONDITIONAL', severity: 'warning', description: `Rung ${rn} has no conditions and is always energised.`, recommendation: 'Add the contacts that should control this rung, if this is not intended.' });

    // References in conditions.
    walkLogic(rung.logic, (n) => {
      if (n.kind === 'contact') {
        readTags.add(baseTag(n.tag).toUpperCase());
        const rt = refType(ir, n.tag);
        if (rt.error) add({ ...at, code: 'V021_INVALID_MEMBER', severity: 'error', description: rt.error, tag: n.tag, recommendation: 'Use a valid member such as .Q.' });
        else if (rt.type === null) add({ ...at, code: 'V010_UNDEFINED_TAG', severity: 'error', description: `Contact references undefined tag ${n.tag}.`, tag: n.tag, recommendation: 'Declare the tag in I/O Configuration or correct the name.' });
        else if (rt.type !== 'BOOL') add({ ...at, code: 'V020_CONTACT_TYPE', severity: 'error', description: `Contact on ${n.tag} requires BOOL, but it is ${rt.type}.`, tag: n.tag, recommendation: n.tag.includes('.') ? 'Use the .Q member.' : 'Use a comparison box for numeric values.' });
      }
      if (n.kind === 'compare') {
        for (const op of [n.a, n.b]) {
          if (op.kind !== 'tag') continue;
          readTags.add(baseTag(op.tag).toUpperCase());
          const rt = refType(ir, op.tag);
          if (rt.error) add({ ...at, code: 'V021_INVALID_MEMBER', severity: 'error', description: rt.error, tag: op.tag, recommendation: 'Use a numeric member such as .ET or .CV.' });
          else if (rt.type === null) add({ ...at, code: 'V010_UNDEFINED_TAG', severity: 'error', description: `Comparison references undefined tag ${op.tag}.`, tag: op.tag, recommendation: 'Declare the tag or correct the name.' });
          else if (!NUMERIC.has(rt.type)) add({ ...at, code: 'V022_COMPARE_TYPE', severity: 'error', description: `Comparison operand ${op.tag} is ${rt.type}; a numeric type is required.`, tag: op.tag, recommendation: 'Compare INT, DINT, REAL or TIME values.' });
        }
        const ta = n.a.kind === 'tag' ? refType(ir, n.a.tag).type : 'CONST';
        const tb = n.b.kind === 'tag' ? refType(ir, n.b.tag).type : 'CONST';
        if (ta && tb && ta !== 'CONST' && tb !== 'CONST' && ta !== tb && NUMERIC.has(ta) && NUMERIC.has(tb))
          add({ ...at, code: 'V022_COMPARE_MIXED', severity: 'warning', description: `Comparison mixes ${ta} and ${tb}.`, recommendation: 'Convert one operand so both have the same type (IEC requires explicit conversion).' });
      }
    });

    // Contradictions inside a single series path.
    detectContradictions(rung.logic, (msg, tag, sev) => add({ ...at, code: sev === 'error' ? 'V060_CONTRADICTION' : 'V061_TAUTOLOGY', severity: sev, description: msg, tag, recommendation: sev === 'error' ? 'Remove one of the contradicting contacts; this path can never conduct.' : 'This branch is always TRUE; check whether it is intended.' }));

    for (const o of rung.outputs) {
      outputReadRefs(o).forEach((r) => readTags.add(baseTag(r).toUpperCase()));
      const w = outputWriteRef(o);
      writtenTags.add(w.toUpperCase());
      const tag = findTag(ir, w);
      if (!tag) {
        add({ ...at, code: 'V010_UNDEFINED_TAG', severity: 'error', description: `${o.kind} writes undefined tag ${w}.`, tag: w, recommendation: 'Declare the tag in I/O Configuration.' });
        continue;
      }
      if (tag.direction === 'INPUT' && o.kind !== 'timer' && o.kind !== 'counter')
        add({ ...at, code: 'V050_WRITE_INPUT', severity: 'error', description: `Rung ${rn} writes to input ${w}. Physical inputs are read-only.`, tag: w, recommendation: 'Write to an output or internal tag instead.' });
      switch (o.kind) {
        case 'coil': {
          if (tag.dataType !== 'BOOL') add({ ...at, code: 'V023_COIL_TYPE', severity: 'error', description: `Coil on ${w} requires BOOL, but it is ${tag.dataType}.`, tag: w, recommendation: 'Use a BOOL output or internal relay.' });
          const list = coilWriters.get(tag.name) ?? [];
          list.push({ rung: rn, variant: o.variant });
          coilWriters.set(tag.name, list);
          break;
        }
        case 'timer': {
          if (tag.dataType !== o.timerType) add({ ...at, code: 'V024_TIMER_TYPE', severity: 'error', description: `Timer box ${o.timerType} uses instance ${w} declared as ${tag.dataType}.`, tag: w, recommendation: `Declare ${w} as ${o.timerType}.` });
          if (o.presetMs < ir.programs[0].task.intervalMs! && ir.programs[0].task.intervalMs)
            add({ ...at, code: 'V040_TIMER_PRESET', severity: 'warning', description: `Timer ${w} preset ${o.presetMs} ms is shorter than the task interval (${ir.programs[0].task.intervalMs} ms).`, tag: w, recommendation: 'Increase the preset or shorten the task cycle.' });
          if (o.presetMs > 86_400_000) add({ ...at, code: 'V040_TIMER_PRESET', severity: 'warning', description: `Timer ${w} preset exceeds 24 hours.`, tag: w, recommendation: 'Check the time unit (seconds vs minutes).' });
          fbUse.set(tag.name, [...(fbUse.get(tag.name) ?? []), rn]);
          break;
        }
        case 'counter': {
          if (tag.dataType !== o.counterType) add({ ...at, code: 'V025_COUNTER_TYPE', severity: 'error', description: `Counter box ${o.counterType} uses instance ${w} declared as ${tag.dataType}.`, tag: w, recommendation: `Declare ${w} as ${o.counterType}.` });
          if (o.resetTag) {
            const rt = refType(ir, o.resetTag);
            if (rt.type === null && !rt.error) add({ ...at, code: 'V010_UNDEFINED_TAG', severity: 'error', description: `Counter ${w} reset input ${o.resetTag} is undefined.`, tag: o.resetTag, recommendation: 'Declare the tag or choose another reset input.' });
            else if (rt.type !== 'BOOL') add({ ...at, code: 'V025_COUNTER_RESET_TYPE', severity: 'error', description: `Counter ${w} reset input must be BOOL.`, tag: o.resetTag, recommendation: 'Use a BOOL signal.' });
          } else if (o.counterType === 'CTU') {
            add({ ...at, code: 'V041_COUNTER_NO_RESET', severity: 'warning', description: `Counter ${w} has no reset input; once done it stays done.`, tag: w, recommendation: 'Connect a reset input.' });
          }
          fbUse.set(tag.name, [...(fbUse.get(tag.name) ?? []), rn]);
          break;
        }
        case 'math': {
          if (!NUMERIC.has(tag.dataType)) add({ ...at, code: 'V026_MATH_TYPE', severity: 'error', description: `${o.op} writes to ${w} of type ${tag.dataType}; a numeric type is required.`, tag: w, recommendation: 'Use an INT, DINT or REAL destination.' });
          for (const op of [o.in1, o.in2]) {
            if (!op || op.kind !== 'tag') continue;
            const rt = refType(ir, op.tag);
            if (rt.type === null) add({ ...at, code: 'V010_UNDEFINED_TAG', severity: 'error', description: `${o.op} input ${op.tag} is undefined.`, tag: op.tag, recommendation: 'Declare the tag.' });
            else if (!NUMERIC.has(rt.type)) add({ ...at, code: 'V026_MATH_TYPE', severity: 'error', description: `${o.op} input ${op.tag} is ${rt.type}; numeric required.`, tag: op.tag, recommendation: 'Use a numeric operand.' });
          }
          if (o.op !== 'MOVE' && !o.in2) add({ ...at, code: 'V026_MATH_OPERAND', severity: 'error', description: `${o.op} needs two inputs.`, recommendation: 'Set the second operand.' });
          if ((o.op === 'DIV' || o.op === 'MOD') && o.in2?.kind === 'const' && o.in2.value === 0) add({ ...at, code: 'V026_DIV_ZERO', severity: 'error', description: `${o.op} by constant zero.`, recommendation: 'Use a non-zero divisor.' });
          break;
        }
      }
      if (!adapter.supportedInstructions.includes(instrId(o)) && adapter.status === 'implemented')
        add({ ...at, code: 'V092_PLATFORM_INSTRUCTION', severity: 'error', description: `${instrId(o)} is not supported by ${adapter.name}.`, recommendation: 'Replace it with a supported instruction.' });
    }
    // Seal-in without any stop path.
    for (const o of rung.outputs) {
      if (o.kind !== 'coil' || o.variant !== 'OUT') continue;
      const selfRef = logicTagRefs(rung.logic).includes(o.tag);
      let hasNc = false;
      walkLogic(rung.logic, (n) => {
        if (n.kind === 'contact' && n.variant === 'NC') hasNc = true;
        if (n.kind === 'compare') hasNc = true;
      });
      if (selfRef && !hasNc)
        add({ ...at, code: 'V071_SEAL_WITHOUT_STOP', severity: 'error', description: `${o.tag} seals itself in but rung ${rn} has no stop condition, so it can never turn off.`, tag: o.tag, recommendation: 'Add a normally-closed stop contact in series.' });
    }
  }

  // ------------------------------------------------------------ cross-rung
  for (const [tag, writers] of coilWriters) {
    const outs = writers.filter((w) => w.variant === 'OUT' || w.variant === 'NEG');
    const sets = writers.filter((w) => w.variant === 'SET');
    const resets = writers.filter((w) => w.variant === 'RESET');
    if (outs.length > 1)
      add({ code: 'V051_DOUBLE_COIL', severity: 'error', description: `${tag} is driven by output coils in rungs ${outs.map((o) => o.rung).join(', ')}. Only the last rung takes effect each scan.`, tag, rung: outs[1].rung, recommendation: 'Combine the conditions into one rung with parallel branches.' });
    if (outs.length && (sets.length || resets.length))
      add({ code: 'V052_MIXED_COILS', severity: 'warning', description: `${tag} is written by both an output coil and SET/RESET coils.`, tag, rung: outs[0].rung, recommendation: 'Use either a single output coil or a SET/RESET pair.' });
    if (sets.length && !resets.length) add({ code: 'V053_SET_WITHOUT_RESET', severity: 'warning', description: `${tag} is latched (SET) but never reset.`, tag, rung: sets[0].rung, recommendation: 'Add a RESET coil with the reset condition.' });
    if (resets.length && !sets.length) add({ code: 'V054_RESET_WITHOUT_SET', severity: 'warning', description: `${tag} is reset but never set.`, tag, rung: resets[0].rung, recommendation: 'Add a SET coil or remove the RESET.' });
  }
  for (const [tag, rungs] of fbUse) {
    if (rungs.length > 1) add({ code: 'V055_FB_REUSED', severity: 'error', description: `Function block instance ${tag} is called in rungs ${rungs.join(', ')}.`, tag, rung: rungs[1], recommendation: 'Each timer/counter instance must be called exactly once per scan.' });
  }
  const inputs = ir.tags.filter((t) => t.direction === 'INPUT');
  const outputs = ir.tags.filter((t) => t.direction === 'OUTPUT');
  if (allRungs(ir).length > 0) {
    if (inputs.length === 0) add({ code: 'V082_NO_INPUTS', severity: 'warning', description: 'The project has no input tags.', recommendation: 'Declare the machine inputs in I/O Configuration.' });
    if (outputs.length === 0) add({ code: 'V082_NO_OUTPUTS', severity: 'warning', description: 'The project has no output tags.', recommendation: 'Declare the machine outputs in I/O Configuration.' });
  }
  for (const t of inputs) if (!readTags.has(t.name.toUpperCase())) add({ code: 'V080_UNUSED_INPUT', severity: 'info', description: `Input ${t.name} is declared but not used.`, tag: t.name, recommendation: 'Use it in the logic or remove it.' });
  for (const t of outputs) if (!writtenTags.has(t.name.toUpperCase())) add({ code: 'V081_UNDRIVEN_OUTPUT', severity: 'warning', description: `Output ${t.name} is never written.`, tag: t.name, recommendation: 'Add a rung that drives it or remove it.' });
  for (const t of ir.tags.filter((x) => FB_MEMBERS[x.dataType] && x.dataType !== 'R_TRIG' && x.dataType !== 'F_TRIG'))
    if (!fbUse.has(t.name)) add({ code: 'V083_FB_NOT_CALLED', severity: 'warning', description: `${t.dataType} instance ${t.name} is declared but never called.`, tag: t.name, recommendation: 'Add its box to a rung or delete the tag.' });

  // Forward/reverse interlock.
  const fwdRe = /(.*?)_?(FORWARD|FWD)(.*)/;
  for (const o of outputs) {
    const m = o.name.match(fwdRe);
    if (!m) continue;
    const rev = outputs.find((x) => x.name === `${m[1]}${m[1] ? '_' : ''}${m[2] === 'FWD' ? 'REV' : 'REVERSE'}${m[3]}` || x.name === o.name.replace(/FORWARD/, 'REVERSE').replace(/FWD/, 'REV'));
    if (!rev) continue;
    const interlocked = (a: string, b: string) =>
      allRungs(ir).some(({ rung }) => rung.outputs.some((x) => x.kind === 'coil' && x.tag === a) && hasContact(rung.logic, b, 'NC'));
    if (!interlocked(o.name, rev.name) || !interlocked(rev.name, o.name))
      add({ code: 'V070_MISSING_INTERLOCK', severity: 'warning', description: `${o.name} and ${rev.name} are not mutually interlocked; both could energise together.`, tag: o.name, recommendation: `Add NC ${rev.name} in the ${o.name} rung and NC ${o.name} in the ${rev.name} rung (plus hardware interlock on the contactors).` });
  }
  // Safety signals.
  for (const t of ir.tags.filter((x) => x.safetyRelated)) {
    add({ code: 'V095_SAFETY_SIGNAL', severity: 'info', description: `${t.name} is a safety-related signal handled by standard logic.`, tag: t.name, recommendation: 'Implement the safety function with certified safety hardware; this program is not safety-rated.' });
  }
  // Fault-handling design rule.
  if (opts.requireFaultHandling) {
    for (const o of outputs.filter((x) => /motor|pump|compressor|fan|conveyor/i.test(x.deviceType ?? x.name))) {
      const rungsFor = allRungs(ir).filter(({ rung }) => rung.outputs.some((x) => x.kind === 'coil' && x.tag === o.name));
      const hasFault = rungsFor.some(({ rung }) => logicTagRefs(rung.logic).some((r) => /OVERLOAD|FAULT|TRIP|ESTOP|EMERGENCY/i.test(r)));
      if (!hasFault) add({ code: 'V096_MISSING_FAULT_HANDLING', severity: 'warning', description: `${o.name} has no overload/fault condition in its rung.`, tag: o.name, recommendation: 'Add an overload or fault contact so the drive stops on a fault.' });
    }
  }
  // Diagram / code consistency.
  if (opts.stCode !== undefined) {
    const h = irHash(ir);
    const codeHash = stHashFromCode(opts.stCode);
    if (opts.stManual) add({ code: 'V100_CODE_MANUAL', severity: 'warning', description: 'The Structured Text has been manually modified and is no longer generated from the diagram.', recommendation: 'Regenerate the code from the validated logic, or keep the manual version knowingly.' });
    else if (codeHash !== h) add({ code: 'V100_CODE_INCONSISTENT', severity: 'error', description: `Structured Text (IR hash ${codeHash ?? 'missing'}) does not match the current logic (IR hash ${h}).`, recommendation: 'Regenerate the code.' });
  }
  const res = finish(messages);
  res.irHash = irHash(ir);
  return res;
}

function instrId(o: { kind: string } & Record<string, unknown>): string {
  if (o.kind === 'coil') return ({ OUT: 'COIL', NEG: 'NCOIL', SET: 'SET', RESET: 'RESET' } as Record<string, string>)[o.variant as string];
  if (o.kind === 'timer') return o.timerType as string;
  if (o.kind === 'counter') return o.counterType as string;
  return o.op as string;
}

function hasContact(n: LogicNode | null, tag: string, variant: ContactNode['variant']): boolean {
  let found = false;
  walkLogic(n, (x) => {
    if (x.kind === 'contact' && x.tag === tag && x.variant === variant) found = true;
  });
  return found;
}

/** Series containing X and NOT X never conducts; parallel containing X and NOT X always conducts. */
function detectContradictions(n: LogicNode | null, report: (msg: string, tag: string, sev: Severity) => void) {
  walkLogic(n, (node) => {
    if (node.kind === 'series') {
      const contacts = node.items.filter((i): i is ContactNode => i.kind === 'contact' && (i.variant === 'NO' || i.variant === 'NC'));
      for (const c of contacts) {
        if (c.variant === 'NO' && contacts.some((d) => d.tag === c.tag && d.variant === 'NC')) report(`Series path contains both ${c.tag} and NOT ${c.tag}; it can never conduct.`, c.tag, 'error');
      }
    }
    if (node.kind === 'parallel') {
      const contacts = node.branches.filter((i): i is ContactNode => i.kind === 'contact' && (i.variant === 'NO' || i.variant === 'NC'));
      for (const c of contacts) {
        if (c.variant === 'NO' && contacts.some((d) => d.tag === c.tag && d.variant === 'NC')) report(`Parallel branch contains both ${c.tag} and NOT ${c.tag}; it always conducts.`, c.tag, 'warning');
      }
    }
  });
}

function finish(messages: ValidationMessage[]): ValidationResult {
  const counts = { error: 0, warning: 0, info: 0 } as Record<Severity, number>;
  messages.forEach((m) => counts[m.severity]++);
  return { status: counts.error ? 'error' : counts.warning ? 'warning' : 'valid', messages, counts };
}
