import { useEffect, useMemo, useState } from 'react';
import type { CompareOp, LogicNode, Operand, OutputElement, PlcProject, Tag, DataType } from '@plc/core';
import { newId } from '@plc/core';
import { Button, Modal } from './ui';
import { boolRefs, ioKindFor, nameError, numRefs, uniqueName, writableBool, writableNum } from '../lib/irEdit';

export type AddKind =
  | 'NO' | 'NC' | 'P' | 'N' | 'CMP'
  | 'OUT' | 'NEG' | 'SET' | 'RESET'
  | 'TON' | 'TOF' | 'TP' | 'CTU' | 'CTD'
  | 'ADD' | 'SUB' | 'MUL' | 'DIV' | 'MOD' | 'MOVE';

export const LOGIC_KINDS: AddKind[] = ['NO', 'NC', 'P', 'N', 'CMP'];
export const KIND_LABEL: Record<AddKind, string> = {
  NO: 'Normally open contact', NC: 'Normally closed contact', P: 'Rising edge contact (P)', N: 'Falling edge contact (N)', CMP: 'Comparison',
  OUT: 'Output coil', NEG: 'Negated coil', SET: 'Set (latch) coil', RESET: 'Reset (unlatch) coil',
  TON: 'On-delay timer (TON)', TOF: 'Off-delay timer (TOF)', TP: 'Pulse timer (TP)', CTU: 'Count-up counter (CTU)', CTD: 'Count-down counter (CTD)',
  ADD: 'Add (ADD)', SUB: 'Subtract (SUB)', MUL: 'Multiply (MUL)', DIV: 'Divide (DIV)', MOD: 'Modulo (MOD)', MOVE: 'Move (MOVE)',
};

export interface DialogResult {
  logic?: LogicNode;
  output?: OutputElement;
  newTags: Tag[];
}

type RefState = { mode: 'existing' | 'new'; ref: string; name: string; direction: Tag['direction']; dataType: DataType };

function RefPicker({ label, options, value, onChange, allowNew, newDirections, numeric, idp }: {
  label: string; options: string[]; value: RefState; onChange: (v: RefState) => void; allowNew: boolean; newDirections: Tag['direction'][]; numeric?: boolean; idp: string;
}) {
  return (
    <div>
      <label className="label" htmlFor={idp}>{label}</label>
      <select
        id={idp}
        className="input font-mono text-xs"
        value={value.mode === 'new' ? '__new' : value.ref}
        onChange={(e) => (e.target.value === '__new' ? onChange({ ...value, mode: 'new' }) : onChange({ ...value, mode: 'existing', ref: e.target.value }))}
      >
        {!options.length && value.mode === 'existing' && <option value="">— no matching tags —</option>}
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
        {allowNew && <option value="__new">+ New tag…</option>}
      </select>
      {value.mode === 'new' && (
        <div className="mt-2 grid grid-cols-[1fr_auto] gap-2 rounded-md border border-line bg-panel p-2">
          <input className="input h-8 py-1 font-mono text-xs uppercase" placeholder="TAG_NAME" value={value.name} maxLength={64} onChange={(e) => onChange({ ...value, name: e.target.value.toUpperCase() })} aria-label="New tag name" autoFocus />
          <div className="flex gap-2">
            {numeric && (
              <select className="input h-8 w-24 py-1 text-xs" value={value.dataType} onChange={(e) => onChange({ ...value, dataType: e.target.value as DataType })} aria-label="Data type">
                {['INT', 'DINT', 'REAL'].map((t) => <option key={t}>{t}</option>)}
              </select>
            )}
            <select className="input h-8 w-28 py-1 text-xs" value={value.direction} onChange={(e) => onChange({ ...value, direction: e.target.value as Tag['direction'] })} aria-label="Direction">
              {newDirections.map((d) => <option key={d} value={d}>{d === 'INPUT' ? 'Input' : d === 'OUTPUT' ? 'Output' : 'Internal'}</option>)}
            </select>
          </div>
        </div>
      )}
    </div>
  );
}

const initRef = (options: string[], direction: Tag['direction'], dataType: DataType = 'BOOL'): RefState => ({
  mode: options.length ? 'existing' : 'new', ref: options[0] ?? '', name: '', direction, dataType,
});

function OperandPicker({ label, ir, value, onChange, idp }: { label: string; ir: PlcProject; value: { kind: 'tag' | 'const'; c: string; r: RefState }; onChange: (v: { kind: 'tag' | 'const'; c: string; r: RefState }) => void; idp: string }) {
  return (
    <div className="rounded-md border border-line p-2">
      <div className="mb-1 flex items-center justify-between">
        <span className="text-xs font-medium">{label}</span>
        <div className="flex gap-2 text-xs">
          <label className="flex items-center gap-1"><input type="radio" checked={value.kind === 'tag'} onChange={() => onChange({ ...value, kind: 'tag' })} /> Tag</label>
          <label className="flex items-center gap-1"><input type="radio" checked={value.kind === 'const'} onChange={() => onChange({ ...value, kind: 'const' })} /> Constant</label>
        </div>
      </div>
      {value.kind === 'const' ? (
        <input className="input h-8 py-1 font-mono text-xs" type="number" step="any" value={value.c} onChange={(e) => onChange({ ...value, c: e.target.value })} aria-label={`${label} constant`} />
      ) : (
        <RefPicker label="" idp={idp} options={numRefs(ir)} value={value.r} onChange={(r) => onChange({ ...value, r })} allowNew newDirections={['INPUT', 'INTERNAL']} numeric />
      )}
    </div>
  );
}

export function ElementDialog({ open, kind, ir, title, onCancel, onConfirm }: { open: boolean; kind: AddKind | null; ir: PlcProject; title?: string; onCancel: () => void; onConfirm: (r: DialogResult) => void }) {
  const bools = useMemo(() => boolRefs(ir), [ir]);
  const wBools = useMemo(() => writableBool(ir), [ir]);
  const wNums = useMemo(() => writableNum(ir), [ir]);

  const [ref, setRef] = useState<RefState>(initRef([], 'INPUT'));
  const [presetS, setPresetS] = useState('5');
  const [instance, setInstance] = useState('');
  const [preset, setPreset] = useState('10');
  const [resetRef, setResetRef] = useState<RefState>(initRef([], 'INPUT'));
  const [useReset, setUseReset] = useState(true);
  const [op, setOp] = useState<CompareOp>('GT');
  const emptyOp = () => ({ kind: 'tag' as 'tag' | 'const', c: '0', r: initRef(numRefs(ir), 'INPUT', 'INT') });
  const [a, setA] = useState(emptyOp());
  const [b, setB] = useState({ kind: 'const' as 'tag' | 'const', c: '0', r: initRef(numRefs(ir), 'INPUT', 'INT') });
  const [out, setOut] = useState<RefState>(initRef([], 'INTERNAL', 'INT'));
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !kind) return;
    setError(null);
    if (LOGIC_KINDS.includes(kind) && kind !== 'CMP') setRef(initRef(bools, 'INPUT'));
    if (['OUT', 'NEG', 'SET', 'RESET'].includes(kind)) setRef(initRef(wBools, 'OUTPUT'));
    if (['TON', 'TOF', 'TP'].includes(kind)) { setInstance(uniqueName(ir, 'T_')); setPresetS('5'); }
    if (['CTU', 'CTD'].includes(kind)) { setInstance(uniqueName(ir, 'C_')); setPreset('10'); setUseReset(true); setResetRef(initRef(ir.tags.filter((t) => t.dataType === 'BOOL').map((t) => t.name), 'INPUT')); }
    if (kind === 'CMP') { setOp('GT'); setA(emptyOp()); setB({ kind: 'const', c: '0', r: initRef(numRefs(ir), 'INPUT', 'INT') }); }
    if (['ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'MOVE'].includes(kind)) { setA(emptyOp()); setB({ kind: 'const', c: '1', r: initRef(numRefs(ir), 'INPUT', 'INT') }); setOut(initRef(wNums, 'INTERNAL', 'INT')); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, kind]);

  if (!kind) return null;

  const newTags: Tag[] = [];
  /** Resolve a picker to a tag reference, collecting new tags; returns an error message or the reference. */
  function resolve(r: RefState, fallbackType: DataType): { ref?: string; err?: string } {
    if (r.mode === 'existing') return r.ref ? { ref: r.ref } : { err: 'Select a tag.' };
    const name = r.name.trim().toUpperCase();
    const pending = newTags.some((t) => t.name === name);
    const err = pending ? null : nameError(ir, name);
    if (err) return { err: `${name || 'New tag'}: ${err}` };
    if (!pending) {
      const dataType = fallbackType === 'BOOL' ? 'BOOL' : r.dataType;
      newTags.push({ name, dataType, direction: r.direction, ioKind: ioKindFor({ dataType, direction: r.direction }) });
    }
    return { ref: name };
  }
  function operand(v: { kind: 'tag' | 'const'; c: string; r: RefState }): { op?: Operand; err?: string } {
    if (v.kind === 'const') {
      const n = Number(v.c);
      if (v.c.trim() === '' || !Number.isFinite(n)) return { err: 'Enter a numeric constant.' };
      return { op: { kind: 'const', value: n } };
    }
    const r = resolve(v.r, 'INT');
    return r.err ? { err: r.err } : { op: { kind: 'tag', tag: r.ref! } };
  }

  function submit() {
    newTags.length = 0;
    const k = kind!;
    try {
      if (['NO', 'NC', 'P', 'N'].includes(k)) {
        const r = resolve(ref, 'BOOL');
        if (r.err) throw new Error(r.err);
        return onConfirm({ logic: { kind: 'contact', id: newId('C'), variant: k as 'NO', tag: r.ref! }, newTags: [...newTags] });
      }
      if (k === 'CMP') {
        const x = operand(a), y = operand(b);
        if (x.err || y.err) throw new Error(x.err ?? y.err);
        if (x.op!.kind === 'const' && y.op!.kind === 'const') throw new Error('At least one operand must be a tag.');
        return onConfirm({ logic: { kind: 'compare', id: newId('Q'), op, a: x.op!, b: y.op! }, newTags: [...newTags] });
      }
      if (['OUT', 'NEG', 'SET', 'RESET'].includes(k)) {
        const r = resolve(ref, 'BOOL');
        if (r.err) throw new Error(r.err);
        if (r.ref!.includes('.')) throw new Error('A coil must write a BOOL tag, not a function block member.');
        return onConfirm({ output: { kind: 'coil', id: newId('O'), variant: k as 'OUT', tag: r.ref! }, newTags: [...newTags] });
      }
      if (['TON', 'TOF', 'TP'].includes(k)) {
        const err = nameError(ir, instance.trim().toUpperCase());
        if (err) throw new Error(`Instance: ${err}`);
        const ms = Math.round(Number(presetS) * 1000);
        if (!Number.isFinite(ms) || ms <= 0) throw new Error('Preset must be greater than 0 seconds.');
        if (ms > 2_147_483_647) throw new Error('Preset is too large.');
        const inst = instance.trim().toUpperCase();
        newTags.push({ name: inst, dataType: k as DataType, direction: 'INTERNAL', ioKind: 'MEMORY' });
        return onConfirm({ output: { kind: 'timer', id: newId('O'), timerType: k as 'TON', instance: inst, presetMs: ms }, newTags: [...newTags] });
      }
      if (['CTU', 'CTD'].includes(k)) {
        const inst = instance.trim().toUpperCase();
        const err = nameError(ir, inst);
        if (err) throw new Error(`Instance: ${err}`);
        const pv = Number(preset);
        if (!Number.isInteger(pv) || pv < 1 || pv > 32767) throw new Error('Preset must be a whole number from 1 to 32767.');
        newTags.push({ name: inst, dataType: k as DataType, direction: 'INTERNAL', ioKind: 'MEMORY' });
        let resetTag: string | undefined;
        if (useReset) {
          const r = resolve(resetRef, 'BOOL');
          if (r.err) throw new Error(r.err);
          resetTag = r.ref;
        }
        return onConfirm({ output: { kind: 'counter', id: newId('O'), counterType: k as 'CTU', instance: inst, preset: pv, resetTag }, newTags: [...newTags] });
      }
      // math
      const x = operand(a);
      if (x.err) throw new Error(x.err);
      let y: Operand | undefined;
      if (k !== 'MOVE') {
        const r = operand(b);
        if (r.err) throw new Error(r.err);
        y = r.op;
        if ((k === 'DIV' || k === 'MOD') && y!.kind === 'const' && y!.value === 0) throw new Error('Division by a constant zero is not allowed.');
      }
      const o = resolve(out, 'INT');
      if (o.err) throw new Error(o.err);
      if (o.ref!.includes('.')) throw new Error('The result must be written to a numeric tag.');
      return onConfirm({ output: { kind: 'math', id: newId('O'), op: k as 'ADD', in1: x.op!, in2: y, out: o.ref! }, newTags: [...newTags] });
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const isContact = ['NO', 'NC', 'P', 'N'].includes(kind);
  const isCoil = ['OUT', 'NEG', 'SET', 'RESET'].includes(kind);
  const isTimer = ['TON', 'TOF', 'TP'].includes(kind);
  const isCounter = ['CTU', 'CTD'].includes(kind);
  const isMath = ['ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'MOVE'].includes(kind);

  return (
    <Modal open={open} title={title ?? `Add ${KIND_LABEL[kind]}`} onClose={onCancel} footer={<><Button onClick={onCancel}>Cancel</Button><Button variant="primary" onClick={submit} data-testid="element-dialog-ok">Add</Button></>}>
      <div className="space-y-3">
        {isContact && (
          <>
            <RefPicker label="Tag" idp="dlg-tag" options={bools} value={ref} onChange={setRef} allowNew newDirections={['INPUT', 'INTERNAL']} />
            <p className="help">{kind === 'NO' ? 'Conducts while the signal is TRUE.' : kind === 'NC' ? 'Conducts while the signal is FALSE.' : kind === 'P' ? 'Conducts for one scan when the signal changes FALSE → TRUE (R_TRIG).' : 'Conducts for one scan when the signal changes TRUE → FALSE (F_TRIG).'}</p>
          </>
        )}
        {isCoil && (
          <>
            <RefPicker label="Tag (written)" idp="dlg-coil" options={wBools} value={ref} onChange={setRef} allowNew newDirections={['OUTPUT', 'INTERNAL']} />
            <p className="help">{kind === 'OUT' ? 'TRUE while the rung is energised.' : kind === 'NEG' ? 'TRUE while the rung is NOT energised.' : kind === 'SET' ? 'Latched TRUE when the rung is energised; stays TRUE until reset.' : 'Forced FALSE when the rung is energised.'} Input tags cannot be written.</p>
          </>
        )}
        {isTimer && (
          <div className="grid grid-cols-2 gap-3">
            <div><label className="label" htmlFor="dlg-inst">Instance name</label><input id="dlg-inst" className="input font-mono text-xs uppercase" value={instance} onChange={(e) => setInstance(e.target.value.toUpperCase())} /></div>
            <div><label className="label" htmlFor="dlg-pt">Preset (seconds)</label><input id="dlg-pt" className="input" type="number" min="0.001" step="0.1" value={presetS} onChange={(e) => setPresetS(e.target.value)} /></div>
            <p className="help col-span-2">{kind === 'TON' ? 'Q becomes TRUE after IN has been TRUE for the preset time.' : kind === 'TOF' ? 'Q stays TRUE for the preset time after IN becomes FALSE.' : 'Q is TRUE for exactly the preset time after a rising edge on IN.'} Use {instance || 'INSTANCE'}.Q as a contact in other rungs.</p>
          </div>
        )}
        {isCounter && (
          <div className="grid grid-cols-2 gap-3">
            <div><label className="label" htmlFor="dlg-cinst">Instance name</label><input id="dlg-cinst" className="input font-mono text-xs uppercase" value={instance} onChange={(e) => setInstance(e.target.value.toUpperCase())} /></div>
            <div><label className="label" htmlFor="dlg-pv">Preset</label><input id="dlg-pv" className="input" type="number" min="1" max="32767" step="1" value={preset} onChange={(e) => setPreset(e.target.value)} /></div>
            <div className="col-span-2">
              <label className="mb-1 flex items-center gap-2 text-xs font-medium"><input type="checkbox" checked={useReset} onChange={(e) => setUseReset(e.target.checked)} /> {kind === 'CTU' ? 'Reset input (R)' : 'Load input (LD)'}</label>
              {useReset && <RefPicker label="" idp="dlg-rst" options={ir.tags.filter((t) => t.dataType === 'BOOL').map((t) => t.name)} value={resetRef} onChange={setResetRef} allowNew newDirections={['INPUT', 'INTERNAL']} />}
            </div>
            <p className="help col-span-2">{kind === 'CTU' ? 'Counts rising edges of the rung; Q is TRUE when the count reaches the preset.' : 'Counts down on rising edges; Q is TRUE when the count reaches 0. LD loads the preset.'}</p>
          </div>
        )}
        {kind === 'CMP' && (
          <>
            <OperandPicker label="Operand A" ir={ir} value={a} onChange={setA} idp="dlg-a" />
            <div>
              <label className="label" htmlFor="dlg-op">Comparison</label>
              <select id="dlg-op" className="input" value={op} onChange={(e) => setOp(e.target.value as CompareOp)}>
                {(['EQ', 'NE', 'GT', 'GE', 'LT', 'LE'] as const).map((o) => <option key={o} value={o}>{o} ({{ EQ: '=', NE: '<>', GT: '>', GE: '>=', LT: '<', LE: '<=' }[o]})</option>)}
              </select>
            </div>
            <OperandPicker label="Operand B" ir={ir} value={b} onChange={setB} idp="dlg-b" />
          </>
        )}
        {isMath && (
          <>
            <OperandPicker label={kind === 'MOVE' ? 'Source' : 'Input 1'} ir={ir} value={a} onChange={setA} idp="dlg-in1" />
            {kind !== 'MOVE' && <OperandPicker label="Input 2" ir={ir} value={b} onChange={setB} idp="dlg-in2" />}
            <RefPicker label="Result (written)" idp="dlg-out" options={wNums} value={out} onChange={setOut} allowNew newDirections={['INTERNAL', 'OUTPUT']} numeric />
            <p className="help">Executed every scan while the rung is energised.{kind === 'DIV' || kind === 'MOD' ? ' A division by zero is guarded in the generated code and leaves the result unchanged.' : ''}</p>
          </>
        )}
        {error && <div className="rounded-md border border-err/30 bg-err/5 px-3 py-2 text-sm text-err" role="alert">{error}</div>}
      </div>
    </Modal>
  );
}
