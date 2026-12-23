import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Undo2, Redo2, Plus, Trash2, Search, Play, Pause, StepForward, RotateCcw, FlaskConical, Save, ArrowUp, ArrowDown, ArrowLeft, ArrowRight, GitBranch, Download, PencilRuler, AlertTriangle,
} from 'lucide-react';
import {
  emptyProject, validateProject, initialState, scan, newId, updateRung, removeLogicNode, insertSeries, insertParallel, moveInSeries, replaceLogicNode, getAdapter, INSTRUCTION_REGISTRY, baseTag,
  type PlcProject, type SimState, type Rung, type LogicNode, type OutputElement, type Tag, type CompareOp,
} from '@plc/core';
import { api, errorMessage } from '../api/client';
import { useProject } from '../store/projectStore';
import { RequireProject } from '../components/RequireProject';
import { LadderCanvas } from '../components/LadderCanvas';
import { ElementDialog, KIND_LABEL, LOGIC_KINDS, type AddKind, type DialogResult } from '../components/ElementDialog';
import { ValidationTable, StatusBadge } from '../components/Messages';
import { Alert, Badge, Button, Empty, Modal, toast } from '../components/ui';
import { addTags, branchOf, inSeries, locate, msToText, pruneUnusedInstances, boolRefs, writableBool, numRefs, writableNum } from '../lib/irEdit';

type Sel = { kind: 'element'; id: string } | { kind: 'rung'; rungId: string } | null;

const LIBRARY: Array<{ group: string; items: AddKind[] }> = [
  { group: 'Contacts', items: ['NO', 'NC', 'P', 'N'] },
  { group: 'Coils', items: ['OUT', 'NEG', 'SET', 'RESET'] },
  { group: 'Timers', items: ['TON', 'TOF', 'TP'] },
  { group: 'Counters', items: ['CTU', 'CTD'] },
  { group: 'Comparisons', items: ['CMP'] },
  { group: 'Math / data', items: ['ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'MOVE'] },
];
const SYMBOL: Partial<Record<AddKind, string>> = { NO: '─┤ ├─', NC: '─┤/├─', P: '─┤P├─', N: '─┤N├─', OUT: '─( )─', NEG: '─(/)─', SET: '─(S)─', RESET: '─(R)─' };

export default function LadderEditor() {
  return (
    <div className="h-full">
      <RequireProject title="The ladder editor">
        <EditorGate />
      </RequireProject>
    </div>
  );
}

function EditorGate() {
  const { ir, project, setIr } = useProject();
  if (!ir)
    return (
      <div className="p-6">
        <Empty
          icon={<PencilRuler className="h-6 w-6" />}
          title="No PLC logic in this project yet"
          action={
            <div className="flex gap-2">
              <Link to="/analysis"><Button variant="primary">Generate from an instruction</Button></Link>
              <Button onClick={() => setIr({ ...emptyProject(project!.projectName), machineName: project!.machineName || undefined })}>Start an empty program</Button>
            </div>
          }
        >
          Generate logic from a confirmed instruction, or build rungs manually from the instruction library.
        </Empty>
      </div>
    );
  return <Editor ir={ir} />;
}

function Editor({ ir }: { ir: PlcProject }) {
  const { setIr, undo, redo, past, future, save, saving, project } = useProject();
  const [sel, setSel] = useState<Sel>(null);
  const [dialog, setDialog] = useState<{ kind: AddKind; place: Placement } | null>(null);
  const [query, setQuery] = useState('');
  const [simOn, setSimOn] = useState(false);
  const [versionOpen, setVersionOpen] = useState(false);
  const [bottom, setBottom] = useState<'validation' | 'build'>('validation');
  const rungs = ir.programs[0].rungs;

  const validation = useMemo(() => validateProject(ir), [ir]);
  const highlight = useMemo(() => {
    const q = query.trim().toUpperCase();
    if (!q) return undefined;
    return ir.tags.filter((t) => t.name.includes(q)).flatMap((t) => [t.name, `${t.name}.Q`, `${t.name}.CV`, `${t.name}.ET`]);
  }, [query, ir.tags]);

  const located = sel?.kind === 'element' ? locate(ir, sel.id) : null;
  const selRungId = sel?.kind === 'rung' ? sel.rungId : located?.rung.id ?? null;

  // Drop a stale selection after undo/redo or deletion.
  useEffect(() => {
    if (sel?.kind === 'element' && !located) setSel(null);
    if (sel?.kind === 'rung' && !rungs.some((r) => r.id === sel.rungId)) setSel(null);
  }, [ir]); // eslint-disable-line react-hooks/exhaustive-deps

  const commit = useCallback((next: PlcProject) => setIr(next), [setIr]);

  /* ---------- editing operations ---------- */
  type Placement = { mode: 'series-after'; rungId: string; targetId: string } | { mode: 'append'; rungId: string } | { mode: 'parallel'; rungId: string; targetId: string | null } | { mode: 'new-rung' } | { mode: 'output'; rungId: string };

  function placementFor(kind: AddKind): Placement {
    const logic = LOGIC_KINDS.includes(kind);
    const rungId = selRungId ?? rungs[rungs.length - 1]?.id ?? null;
    if (!rungId) return { mode: 'new-rung' };
    if (!logic) return { mode: 'output', rungId };
    if (located?.where === 'logic') return { mode: 'series-after', rungId, targetId: located.node.id };
    return { mode: 'append', rungId };
  }

  function apply(res: DialogResult, place: Placement) {
    let next = addTags(ir, res.newTags);
    if (place.mode === 'new-rung') {
      const r: Rung = { id: newId('R'), logic: res.logic ?? null, outputs: res.output ? [res.output] : [], source: { kind: 'manual' } };
      next = { ...next, programs: next.programs.map((p, i) => (i === 0 ? { ...p, rungs: [...p.rungs, r] } : p)) };
      commit(next);
      setSel({ kind: 'element', id: (res.logic ?? res.output)!.id });
      return;
    }
    next = updateRung(next, 0, place.rungId, (r) => {
      if (res.output) return { ...r, outputs: [...r.outputs, res.output] };
      const node = res.logic!;
      if (place.mode === 'series-after') return { ...r, logic: insertSeries(r.logic, place.targetId, node, 'after') };
      if (place.mode === 'parallel') return { ...r, logic: insertParallel(r.logic, place.targetId, node) };
      return { ...r, logic: insertSeries(r.logic, null, node) };
    });
    commit(next);
    setSel({ kind: 'element', id: (res.logic ?? res.output)!.id });
  }

  function addRung(afterId?: string | null) {
    const r: Rung = { id: newId('R'), logic: null, outputs: [], comment: 'New rung', source: { kind: 'manual' } };
    const list = [...rungs];
    const idx = afterId ? list.findIndex((x) => x.id === afterId) + 1 : list.length;
    list.splice(idx, 0, r);
    commit({ ...ir, programs: ir.programs.map((p, i) => (i === 0 ? { ...p, rungs: list } : p)) });
    setSel({ kind: 'rung', rungId: r.id });
  }

  function deleteRung(id: string) {
    const next = { ...ir, programs: ir.programs.map((p, i) => (i === 0 ? { ...p, rungs: p.rungs.filter((r) => r.id !== id) } : p)) };
    commit(pruneUnusedInstances(next));
    setSel(null);
  }

  function moveRung(id: string, dir: -1 | 1) {
    const list = [...rungs];
    const i = list.findIndex((r) => r.id === id);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= list.length) return;
    [list[i], list[j]] = [list[j], list[i]];
    commit({ ...ir, programs: ir.programs.map((p, k) => (k === 0 ? { ...p, rungs: list } : p)) });
  }

  function removeSelected() {
    if (simOn) return;
    if (sel?.kind === 'rung') return deleteRung(sel.rungId);
    if (!located) return;
    const next = updateRung(ir, 0, located.rung.id, (r) =>
      located.where === 'output' ? { ...r, outputs: r.outputs.filter((o) => o.id !== located.output.id) } : { ...r, logic: removeLogicNode(r.logic, located.node.id) },
    );
    commit(pruneUnusedInstances(next));
    setSel({ kind: 'rung', rungId: located.rung.id });
  }

  function deleteBranch() {
    if (!located || located.where !== 'logic') return;
    const b = branchOf(located.rung.logic, located.node.id);
    if (!b) return;
    commit(updateRung(ir, 0, located.rung.id, (r) => ({ ...r, logic: removeLogicNode(r.logic, b) })));
    setSel({ kind: 'rung', rungId: located.rung.id });
  }

  function updateLogic(node: LogicNode) {
    if (!located) return;
    commit(updateRung(ir, 0, located.rung.id, (r) => ({ ...r, logic: replaceLogicNode(r.logic, node.id, node) })));
  }
  function updateOutput(o: OutputElement, extraTags: Tag[] = []) {
    if (!located) return;
    commit(pruneUnusedInstances(updateRung(addTags(ir, extraTags), 0, located.rung.id, (r) => ({ ...r, outputs: r.outputs.map((x) => (x.id === o.id ? o : x)) }))));
  }

  /* ---------- keyboard shortcuts ---------- */
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
      if (document.querySelector('[role="dialog"]')) return;
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === 'z' && !e.shiftKey) { e.preventDefault(); if (!simOn) undo(); }
      else if (mod && (e.key.toLowerCase() === 'y' || (e.key.toLowerCase() === 'z' && e.shiftKey))) { e.preventDefault(); if (!simOn) redo(); }
      else if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); void save(); }
      else if (e.key === 'Delete' || e.key === 'Backspace') { if (sel) { e.preventDefault(); removeSelected(); } }
      else if (e.key === 'Escape') setSel(null);
    };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  });

  /* ---------- simulation ---------- */
  const [sim, setSim] = useState<SimState | null>(null);
  const [inputs, setInputs] = useState<Record<string, boolean | number>>({});
  const [running, setRunning] = useState(false);
  const [dt, setDt] = useState(100);
  const simRef = useRef<SimState | null>(null);
  const inputsRef = useRef(inputs);
  inputsRef.current = inputs;
  simRef.current = sim;

  const startSim = () => {
    const s0 = initialState(ir);
    const ins: Record<string, boolean | number> = {};
    for (const t of ir.tags) if (t.direction === 'INPUT') ins[t.name] = t.dataType === 'BOOL' ? false : 0;
    setInputs(ins);
    setSim(scan(ir, s0, ins, 0));
    setSimOn(true);
    setSel(null);
  };
  const stopSim = () => { setRunning(false); setSimOn(false); setSim(null); };
  const step = (ms = dt) => { if (simRef.current) setSim(scan(ir, simRef.current, inputsRef.current, ms)); };
  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => step(100), 100);
    return () => clearInterval(id);
  }, [running]); // eslint-disable-line react-hooks/exhaustive-deps
  const setInput = (name: string, v: boolean | number) => {
    const next = { ...inputsRef.current, [name]: v };
    setInputs(next);
    inputsRef.current = next;
    if (!running && simRef.current) setSim(scan(ir, simRef.current, next, 0));
  };
  // If the logic changes while simulating (e.g. undo), restart the model.
  useEffect(() => { if (simOn) startSim(); }, [ir]); // eslint-disable-line react-hooks/exhaustive-deps

  const openAdd = (kind: AddKind) => {
    if (simOn) return toast.info('Stop the simulation to edit the diagram.');
    setDialog({ kind, place: placementFor(kind) });
  };

  const saveVersion = async (label: string) => {
    const ok = await save(label || 'Saved from ladder editor');
    if (ok) toast.ok('Version saved');
    setVersionOpen(false);
  };

  const exportAs = async (kind: 'svg' | 'png' | 'pdf') => {
    try {
      if (useProject.getState().dirty) await save();
      const name = await api.download(kind, { projectId: project!.id });
      toast.ok(`Downloaded ${name}`);
    } catch (e) {
      toast.err(errorMessage(e));
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* toolbar */}
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-white px-4 py-2">
        <Button size="sm" onClick={undo} disabled={!past.length || simOn} title="Undo (Ctrl+Z)" icon={<Undo2 className="h-3.5 w-3.5" />}>Undo</Button>
        <Button size="sm" onClick={redo} disabled={!future.length || simOn} title="Redo (Ctrl+Y)" icon={<Redo2 className="h-3.5 w-3.5" />}>Redo</Button>
        <span className="mx-1 h-5 w-px bg-line" />
        <Button size="sm" onClick={() => addRung(selRungId)} disabled={simOn} icon={<Plus className="h-3.5 w-3.5" />} data-testid="add-rung">Add rung</Button>
        <Button size="sm" variant="danger" onClick={removeSelected} disabled={!sel || simOn} title="Delete (Del)" icon={<Trash2 className="h-3.5 w-3.5" />}>Delete</Button>
        <span className="mx-1 h-5 w-px bg-line" />
        <div className="relative">
          <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
          <input className="input h-7 w-44 py-0 pl-7 text-xs" placeholder="Search tags" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search tags" />
        </div>
        {highlight && <span className="text-xs text-muted">{ir.tags.filter((t) => t.name.includes(query.trim().toUpperCase())).length} match(es)</span>}
        <div className="ml-auto flex items-center gap-2">
          {simOn ? (
            <Button size="sm" variant="primary" onClick={stopSim} icon={<FlaskConical className="h-3.5 w-3.5" />} data-testid="sim-toggle">Exit simulation</Button>
          ) : (
            <Button size="sm" onClick={startSim} disabled={!rungs.length} icon={<FlaskConical className="h-3.5 w-3.5" />} data-testid="sim-toggle">Simulate</Button>
          )}
          <Button size="sm" onClick={() => exportAs('svg')} icon={<Download className="h-3.5 w-3.5" />}>SVG</Button>
          <Button size="sm" onClick={() => exportAs('png')} icon={<Download className="h-3.5 w-3.5" />}>PNG</Button>
          <Button size="sm" onClick={() => exportAs('pdf')} icon={<Download className="h-3.5 w-3.5" />}>PDF</Button>
          <Button size="sm" variant="primary" loading={saving} onClick={() => setVersionOpen(true)} icon={<Save className="h-3.5 w-3.5" />}>Save version</Button>
        </div>
      </div>

      <div className="flex min-h-0 flex-1">
        {/* library */}
        <aside className="w-52 shrink-0 overflow-y-auto border-r border-line bg-panel p-2" aria-label="Instruction library">
          <div className="mb-2 px-1 text-xs font-semibold uppercase tracking-wide text-muted">Instruction library</div>
          {LIBRARY.map((g) => (
            <div key={g.group} className="mb-3">
              <div className="mb-1 px-1 text-[11px] font-medium text-muted">{g.group}</div>
              {g.items.map((k) => (
                <button
                  key={k}
                  onClick={() => openAdd(k)}
                  disabled={simOn}
                  className="mb-0.5 flex w-full items-center gap-2 rounded px-2 py-1 text-left text-xs hover:bg-white disabled:opacity-40"
                  title={KIND_LABEL[k]}
                  data-testid={`lib-${k}`}
                >
                  <span className="w-12 shrink-0 font-mono text-[10.5px] text-primary">{SYMBOL[k] ?? k}</span>
                  <span className="truncate">{KIND_LABEL[k].replace(/ \(.*\)$/, '')}</span>
                </button>
              ))}
            </div>
          ))}
          <div className="mb-1 px-1 text-[11px] font-medium text-muted">Function blocks (planned)</div>
          {INSTRUCTION_REGISTRY.filter((d) => d.status === 'planned').slice(0, 8).map((d) => (
            <div key={d.id} className="flex items-center justify-between px-2 py-0.5 text-[11px] text-muted" title={d.description}>
              <span className="truncate">{d.name}</span><Badge>planned</Badge>
            </div>
          ))}
          <p className="mt-3 px-1 text-[11px] leading-snug text-muted">Logic elements are inserted after the selected contact, or appended to the selected rung. Outputs are added at the right rail of the selected rung.</p>
        </aside>

        {/* canvas */}
        <section className="flex min-w-0 flex-1 flex-col">
          {simOn && (
            <div className="border-b border-warn/30 bg-warn/5 px-4 py-1.5 text-xs">
              <AlertTriangle className="mr-1 inline h-3.5 w-3.5 text-warn" />
              Offline simulation of the logic model only. Not connected to any PLC or physical I/O; real controller timing, I/O delays and safety functions are not represented.
            </div>
          )}
          <div className="min-h-0 flex-1">
            {rungs.length === 0 ? (
              <div className="p-6"><Empty title="The program has no rungs" action={<Button variant="primary" onClick={() => addRung()} icon={<Plus className="h-4 w-4" />}>Add rung</Button>}>Add a rung, then add contacts and an output from the instruction library.</Empty></div>
            ) : (
              <LadderCanvas
                ir={ir}
                sim={sim}
                interactive={!simOn}
                selectedId={sel?.kind === 'element' ? sel.id : sel?.kind === 'rung' ? sel.rungId : null}
                highlightTags={highlight}
                onSelectElement={(id) => !simOn && setSel({ kind: 'element', id })}
                onSelectRung={(rungId) => !simOn && setSel({ kind: 'rung', rungId })}
                onBackground={() => setSel(null)}
              />
            )}
          </div>
          {/* bottom panel */}
          <div className="h-48 shrink-0 border-t border-line bg-white">
            <div className="flex items-center gap-3 border-b border-line px-3 py-1.5 text-xs">
              <button className={bottom === 'validation' ? 'font-semibold text-ink' : 'text-muted'} onClick={() => setBottom('validation')}>
                Validation ({validation.counts.error} errors, {validation.counts.warning} warnings)
              </button>
              <button className={bottom === 'build' ? 'font-semibold text-ink' : 'text-muted'} onClick={() => setBottom('build')}>Build status</button>
              <span className="ml-auto"><StatusBadge status={validation.status} /></span>
            </div>
            <div className="h-[calc(100%-29px)] overflow-auto">
              {bottom === 'validation' ? (
                <ValidationTable compact messages={validation.messages} onRung={(rungId) => setSel({ kind: 'rung', rungId })} />
              ) : (
                <BuildStatus />
              )}
            </div>
          </div>
        </section>

        {/* properties / simulation */}
        <aside className="w-80 shrink-0 overflow-y-auto border-l border-line bg-white" aria-label={simOn ? 'Simulation' : 'Properties'}>
          {simOn && sim ? (
            <SimPanel ir={ir} sim={sim} inputs={inputs} setInput={setInput} running={running} setRunning={setRunning} step={step} dt={dt} setDt={setDt} reset={startSim} />
          ) : (
            <Properties
              ir={ir}
              sel={sel}
              located={located}
              rungs={rungs}
              onRungComment={(id, comment) => commit(updateRung(ir, 0, id, (r) => ({ ...r, comment: comment || undefined })))}
              onMoveRung={moveRung}
              onDeleteRung={deleteRung}
              onAddRungBelow={(id) => addRung(id)}
              onUpdateLogic={updateLogic}
              onUpdateOutput={updateOutput}
              onRemove={removeSelected}
              onMove={(dir) => located?.where === 'logic' && commit(updateRung(ir, 0, located.rung.id, (r) => ({ ...r, logic: moveInSeries(r.logic, located.node.id, dir) })))}
              onAddParallel={(kind) => located && setDialog({ kind, place: { mode: 'parallel', rungId: located.rung.id, targetId: located.where === 'logic' ? located.node.id : null } })}
              onAddBranchAroundRung={(rungId, kind) => setDialog({ kind, place: { mode: 'parallel', rungId, targetId: null } })}
              onDeleteBranch={deleteBranch}
              onUpdateTag={(name, patch) => commit({ ...ir, tags: ir.tags.map((t) => (t.name === name ? { ...t, ...patch } : t)) })}
            />
          )}
        </aside>
      </div>

      <ElementDialog
        open={!!dialog}
        kind={dialog?.kind ?? null}
        ir={ir}
        title={dialog?.place.mode === 'parallel' ? `Add parallel branch: ${KIND_LABEL[dialog.kind]}` : undefined}
        onCancel={() => setDialog(null)}
        onConfirm={(res) => { apply(res, dialog!.place); setDialog(null); }}
      />
      <VersionModal open={versionOpen} onClose={() => setVersionOpen(false)} onSave={saveVersion} />
    </div>
  );
}

function VersionModal({ open, onClose, onSave }: { open: boolean; onClose: () => void; onSave: (label: string) => void }) {
  const [label, setLabel] = useState('');
  useEffect(() => { if (open) setLabel(''); }, [open]);
  return (
    <Modal open={open} title="Save project version" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" onClick={() => onSave(label.trim())}>Save version</Button></>}>
      <label className="label" htmlFor="vlabel">Version label</label>
      <input id="vlabel" className="input" maxLength={120} value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Added guard interlock" autoFocus onKeyDown={(e) => e.key === 'Enter' && onSave(label.trim())} />
      <p className="help">Edits are autosaved continuously. A version is a named snapshot you can restore from My Projects.</p>
    </Modal>
  );
}

function BuildStatus() {
  const { project, dirty, saving, saveError } = useProject();
  if (!project) return null;
  return (
    <div className="space-y-1.5 p-3 text-xs">
      <div>Logic model: {dirty ? <span className="text-warn">edited, autosave pending</span> : saving ? 'saving…' : <span className="text-ok">saved</span>}</div>
      {saveError && <div className="text-err">Last save failed: {saveError}</div>}
      <div>Structured Text: {project.stManual ? <span className="text-warn">manually modified (not regenerated from the diagram)</span> : project.stCode ? <>regenerated from the saved logic model · IR hash <code>{project.irHash}</code></> : 'not generated'}</div>
      <div>Server validation: <StatusBadge status={project.validation?.status} /> {project.validation && `${project.validation.counts.error} errors, ${project.validation.counts.warning} warnings`}</div>
      <div className="text-muted">The diagram and the code are both generated from the same validated logic model (IR). <Link to="/code" className="text-primary hover:underline">Open the code</Link></div>
    </div>
  );
}

/* ------------------------------------------------------------------------- */

function TagSelect({ value, options, onChange, label }: { value: string; options: string[]; onChange: (v: string) => void; label: string }) {
  const opts = options.includes(value) ? options : [value, ...options];
  return (
    <div>
      <label className="label">{label}</label>
      <select className="input h-8 py-1 font-mono text-xs" value={value} onChange={(e) => onChange(e.target.value)}>
        {opts.map((o) => <option key={o}>{o}</option>)}
      </select>
    </div>
  );
}

function OperandEdit({ label, value, options, onChange }: { label: string; value: { kind: 'tag'; tag: string } | { kind: 'const'; value: number }; options: string[]; onChange: (v: { kind: 'tag'; tag: string } | { kind: 'const'; value: number }) => void }) {
  const [txt, setTxt] = useState(value.kind === 'const' ? String(value.value) : '');
  useEffect(() => { if (value.kind === 'const') setTxt(String(value.value)); }, [value]);
  return (
    <div className="rounded-md border border-line p-2">
      <div className="mb-1 flex items-center justify-between text-xs">
        <span className="font-medium">{label}</span>
        <select className="rounded border border-line px-1 text-xs" value={value.kind} onChange={(e) => onChange(e.target.value === 'const' ? { kind: 'const', value: 0 } : { kind: 'tag', tag: options[0] ?? '' })}>
          <option value="tag" disabled={!options.length}>Tag</option>
          <option value="const">Constant</option>
        </select>
      </div>
      {value.kind === 'tag' ? (
        <select className="input h-8 py-1 font-mono text-xs" value={value.tag} onChange={(e) => onChange({ kind: 'tag', tag: e.target.value })}>
          {(options.includes(value.tag) ? options : [value.tag, ...options]).map((o) => <option key={o}>{o}</option>)}
        </select>
      ) : (
        <input className="input h-8 py-1 font-mono text-xs" type="number" step="any" value={txt} onChange={(e) => setTxt(e.target.value)} onBlur={() => { const n = Number(txt); if (txt.trim() !== '' && Number.isFinite(n)) onChange({ kind: 'const', value: n }); else setTxt(String(value.value)); }} />
      )}
    </div>
  );
}

function TagDetails({ ir, refName, onUpdateTag }: { ir: PlcProject; refName: string; onUpdateTag: (name: string, patch: Partial<Tag>) => void }) {
  const tag = ir.tags.find((t) => t.name === baseTag(refName));
  const [addr, setAddr] = useState(tag?.address ?? '');
  const [desc, setDesc] = useState(tag?.description ?? '');
  useEffect(() => { setAddr(tag?.address ?? ''); setDesc(tag?.description ?? ''); }, [tag?.name, tag?.address, tag?.description]);
  if (!tag) return <Alert tone="err" className="mt-3">Tag {refName} is not defined in the tag table.</Alert>;
  const fb = ['TON', 'TOF', 'TP', 'CTU', 'CTD', 'CTUD', 'R_TRIG', 'F_TRIG'].includes(tag.dataType);
  const addrErr = addr.trim() ? getAdapter(ir.target).validateAddress({ ...tag, address: addr.trim() }) : null;
  return (
    <div className="mt-4 rounded-md border border-line bg-panel p-3">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs font-semibold">Tag details</span>
        <Link to="/io" className="text-[11px] text-primary hover:underline">I/O configuration</Link>
      </div>
      <dl className="grid grid-cols-[80px_1fr] gap-y-1 text-xs">
        <dt className="text-muted">Name</dt><dd className="font-mono">{tag.name}</dd>
        <dt className="text-muted">Data type</dt><dd className="font-mono">{tag.dataType}</dd>
        <dt className="text-muted">Direction</dt><dd>{tag.direction}{tag.ioKind ? ` · ${tag.ioKind}` : ''}</dd>
        {tag.safetyRelated && <><dt className="text-muted">Safety</dt><dd><Badge tone="warn">Safety-related signal</Badge></dd></>}
      </dl>
      {!fb && (
        <div className="mt-2 space-y-2">
          <div>
            <label className="label">Address</label>
            <input className="input h-8 py-1 font-mono text-xs" value={addr} maxLength={32} placeholder={tag.direction === 'INPUT' ? '%IX0.0' : tag.direction === 'OUTPUT' ? '%QX0.0' : '%MX0.0'} onChange={(e) => setAddr(e.target.value)} onBlur={() => { if (!addrErr && addr.trim() !== (tag.address ?? '')) onUpdateTag(tag.name, { address: addr.trim() || undefined }); }} />
            {addrErr && <div className="mt-1 text-[11px] text-err">{addrErr}</div>}
          </div>
          <div>
            <label className="label">Description</label>
            <input className="input h-8 py-1 text-xs" value={desc} maxLength={200} onChange={(e) => setDesc(e.target.value)} onBlur={() => desc.trim() !== (tag.description ?? '') && onUpdateTag(tag.name, { description: desc.trim() || undefined })} />
          </div>
        </div>
      )}
    </div>
  );
}

function Properties(p: {
  ir: PlcProject; sel: Sel; located: ReturnType<typeof locate>; rungs: Rung[];
  onRungComment: (id: string, c: string) => void; onMoveRung: (id: string, d: -1 | 1) => void; onDeleteRung: (id: string) => void; onAddRungBelow: (id: string) => void;
  onUpdateLogic: (n: LogicNode) => void; onUpdateOutput: (o: OutputElement, t?: Tag[]) => void; onRemove: () => void; onMove: (d: -1 | 1) => void;
  onAddParallel: (k: AddKind) => void; onAddBranchAroundRung: (rungId: string, k: AddKind) => void; onDeleteBranch: () => void; onUpdateTag: (name: string, patch: Partial<Tag>) => void;
}) {
  const { ir, sel, located, rungs } = p;
  const [comment, setComment] = useState('');
  const rung = sel?.kind === 'rung' ? rungs.find((r) => r.id === sel.rungId) : located?.rung;
  useEffect(() => setComment(rung?.comment ?? ''), [rung?.id, rung?.comment]);
  const [branchKind, setBranchKind] = useState<AddKind>('NO');

  if (!sel || !rung)
    return (
      <div className="p-4 text-sm text-muted">
        <div className="mb-2 font-medium text-ink">Properties</div>
        Select an instruction or a rung number in the diagram to edit it. Use the instruction library on the left to add elements.
        <div className="mt-4 text-xs">
          <div className="mb-1 font-medium text-ink">Shortcuts</div>
          <div>Ctrl+Z / Ctrl+Y — undo / redo</div>
          <div>Delete — remove selection</div>
          <div>Ctrl+S — save now</div>
          <div>Ctrl+wheel — zoom · Alt+drag or middle-drag — pan</div>
          <div>Esc — clear selection</div>
        </div>
      </div>
    );
  const rungIndex = rungs.findIndex((r) => r.id === rung.id);

  const rungSection = (
    <div className="border-b border-line p-4">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-sm font-semibold">Rung {String(rungIndex + 1).padStart(3, '0')}</span>
        <Badge>{rung.source?.kind === 'parser' ? `From sentence ${(rung.source.sentenceIndex ?? 0) + 1}` : 'Manual'}</Badge>
      </div>
      <label className="label" htmlFor="rc">Comment</label>
      <textarea id="rc" className="input min-h-[56px] text-xs" maxLength={500} value={comment} onChange={(e) => setComment(e.target.value)} onBlur={() => comment !== (rung.comment ?? '') && p.onRungComment(rung.id, comment.trim())} />
      {sel.kind === 'rung' && (
        <>
          <div className="mt-3 flex flex-wrap gap-1.5">
            <Button size="sm" onClick={() => p.onMoveRung(rung.id, -1)} disabled={rungIndex === 0} icon={<ArrowUp className="h-3.5 w-3.5" />}>Up</Button>
            <Button size="sm" onClick={() => p.onMoveRung(rung.id, 1)} disabled={rungIndex === rungs.length - 1} icon={<ArrowDown className="h-3.5 w-3.5" />}>Down</Button>
            <Button size="sm" onClick={() => p.onAddRungBelow(rung.id)} icon={<Plus className="h-3.5 w-3.5" />}>Rung below</Button>
            <Button size="sm" variant="danger" onClick={() => p.onDeleteRung(rung.id)} icon={<Trash2 className="h-3.5 w-3.5" />} data-testid="delete-rung">Delete rung</Button>
          </div>
          <p className="help">Rungs execute top to bottom in every scan. Reordering changes behaviour when a later rung reads a value written by an earlier one.</p>
          {rung.logic && (
            <div className="mt-3 flex items-end gap-2">
              <div className="flex-1">
                <label className="label">Parallel branch around whole condition</label>
                <select className="input h-8 py-1 text-xs" value={branchKind} onChange={(e) => setBranchKind(e.target.value as AddKind)}>
                  {LOGIC_KINDS.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
                </select>
              </div>
              <Button size="sm" onClick={() => p.onAddBranchAroundRung(rung.id, branchKind)} icon={<GitBranch className="h-3.5 w-3.5" />}>Add</Button>
            </div>
          )}
        </>
      )}
    </div>
  );

  if (sel.kind === 'rung' || !located) return rungSection;

  if (located.where === 'logic') {
    const n = located.node;
    const pos = inSeries(rung.logic, n.id);
    const branch = branchOf(rung.logic, n.id);
    return (
      <>
        {rungSection}
        <div className="p-4">
          <div className="mb-3 text-sm font-semibold">{n.kind === 'contact' ? 'Contact' : n.kind === 'compare' ? 'Comparison' : n.kind}</div>
          {n.kind === 'contact' && (
            <div className="space-y-3">
              <div>
                <label className="label">Type</label>
                <select className="input h-8 py-1 text-xs" value={n.variant} onChange={(e) => p.onUpdateLogic({ ...n, variant: e.target.value as 'NO' })}>
                  <option value="NO">Normally open (NO)</option>
                  <option value="NC">Normally closed (NC)</option>
                  <option value="P">Rising edge (P)</option>
                  <option value="N">Falling edge (N)</option>
                </select>
              </div>
              <TagSelect label="Tag" value={n.tag} options={boolRefs(ir)} onChange={(v) => p.onUpdateLogic({ ...n, tag: v })} />
              <TagDetails ir={ir} refName={n.tag} onUpdateTag={p.onUpdateTag} />
            </div>
          )}
          {n.kind === 'compare' && (
            <div className="space-y-2">
              <OperandEdit label="A" value={n.a} options={numRefs(ir)} onChange={(a) => p.onUpdateLogic({ ...n, a })} />
              <select className="input h-8 py-1 text-xs" value={n.op} onChange={(e) => p.onUpdateLogic({ ...n, op: e.target.value as CompareOp })}>
                {(['EQ', 'NE', 'GT', 'GE', 'LT', 'LE'] as const).map((o) => <option key={o} value={o}>{o}</option>)}
              </select>
              <OperandEdit label="B" value={n.b} options={numRefs(ir)} onChange={(b) => p.onUpdateLogic({ ...n, b })} />
            </div>
          )}
          <div className="mt-4 flex flex-wrap gap-1.5">
            <Button size="sm" onClick={() => p.onMove(-1)} disabled={!pos || pos.index === 0} icon={<ArrowLeft className="h-3.5 w-3.5" />}>Left</Button>
            <Button size="sm" onClick={() => p.onMove(1)} disabled={!pos || pos.index === pos.length - 1} icon={<ArrowRight className="h-3.5 w-3.5" />}>Right</Button>
            <Button size="sm" variant="danger" onClick={p.onRemove} icon={<Trash2 className="h-3.5 w-3.5" />} data-testid="remove-element">Remove</Button>
          </div>
          <div className="mt-3 flex items-end gap-2">
            <div className="flex-1">
              <label className="label">Add parallel branch (OR) around this element</label>
              <select className="input h-8 py-1 text-xs" value={branchKind} onChange={(e) => setBranchKind(e.target.value as AddKind)}>
                {LOGIC_KINDS.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
              </select>
            </div>
            <Button size="sm" onClick={() => p.onAddParallel(branchKind)} icon={<GitBranch className="h-3.5 w-3.5" />} data-testid="add-branch">Add</Button>
          </div>
          {branch && <Button size="sm" variant="danger" className="mt-3" onClick={p.onDeleteBranch} icon={<GitBranch className="h-3.5 w-3.5" />}>Delete this branch</Button>}
        </div>
      </>
    );
  }

  const o = located.output;
  return (
    <>
      {rungSection}
      <div className="space-y-3 p-4">
        <div className="text-sm font-semibold">{o.kind === 'coil' ? 'Coil' : o.kind === 'timer' ? `Timer (${o.timerType})` : o.kind === 'counter' ? `Counter (${o.counterType})` : `Math (${o.op})`}</div>
        {o.kind === 'coil' && (
          <>
            <div>
              <label className="label">Type</label>
              <select className="input h-8 py-1 text-xs" value={o.variant} onChange={(e) => p.onUpdateOutput({ ...o, variant: e.target.value as 'OUT' })}>
                <option value="OUT">Output coil</option><option value="NEG">Negated coil</option><option value="SET">Set (latch)</option><option value="RESET">Reset (unlatch)</option>
              </select>
            </div>
            <TagSelect label="Tag" value={o.tag} options={writableBool(ir)} onChange={(v) => p.onUpdateOutput({ ...o, tag: v })} />
            <TagDetails ir={ir} refName={o.tag} onUpdateTag={p.onUpdateTag} />
          </>
        )}
        {o.kind === 'timer' && <TimerEdit o={o} onChange={p.onUpdateOutput} />}
        {o.kind === 'counter' && <CounterEdit o={o} ir={ir} onChange={p.onUpdateOutput} />}
        {o.kind === 'math' && (
          <>
            <OperandEdit label={o.op === 'MOVE' ? 'Source' : 'Input 1'} value={o.in1} options={numRefs(ir)} onChange={(in1) => p.onUpdateOutput({ ...o, in1 })} />
            {o.op !== 'MOVE' && o.in2 && <OperandEdit label="Input 2" value={o.in2} options={numRefs(ir)} onChange={(in2) => p.onUpdateOutput({ ...o, in2 })} />}
            <TagSelect label="Result" value={o.out} options={writableNum(ir)} onChange={(v) => p.onUpdateOutput({ ...o, out: v })} />
          </>
        )}
        <Button size="sm" variant="danger" onClick={p.onRemove} icon={<Trash2 className="h-3.5 w-3.5" />} data-testid="remove-element">Remove</Button>
      </div>
    </>
  );
}

function TimerEdit({ o, onChange }: { o: Extract<OutputElement, { kind: 'timer' }>; onChange: (o: OutputElement) => void }) {
  const [s, setS] = useState(String(o.presetMs / 1000));
  useEffect(() => setS(String(o.presetMs / 1000)), [o.presetMs]);
  const ms = Math.round(Number(s) * 1000);
  const bad = !Number.isFinite(ms) || ms <= 0;
  return (
    <>
      <div className="text-xs">Instance: <span className="font-mono">{o.instance}</span></div>
      <div>
        <label className="label">Preset (seconds)</label>
        <input className="input h-8 py-1 text-xs" type="number" min="0.001" step="0.1" value={s} onChange={(e) => setS(e.target.value)} onBlur={() => !bad && ms !== o.presetMs && onChange({ ...o, presetMs: ms })} />
        {bad ? <div className="mt-1 text-[11px] text-err">Preset must be greater than 0.</div> : <p className="help">= {msToText(ms)} (T#{ms}MS)</p>}
      </div>
      <p className="help">Status bits: {o.instance}.Q (done), {o.instance}.ET (elapsed time). Use them as contacts or operands in other rungs.</p>
    </>
  );
}

function CounterEdit({ o, ir, onChange }: { o: Extract<OutputElement, { kind: 'counter' }>; ir: PlcProject; onChange: (o: OutputElement) => void }) {
  const [v, setV] = useState(String(o.preset));
  useEffect(() => setV(String(o.preset)), [o.preset]);
  const n = Number(v);
  const bad = !Number.isInteger(n) || n < 1 || n > 32767;
  const bools = ir.tags.filter((t) => t.dataType === 'BOOL').map((t) => t.name);
  return (
    <>
      <div className="text-xs">Instance: <span className="font-mono">{o.instance}</span></div>
      <div>
        <label className="label">Preset</label>
        <input className="input h-8 py-1 text-xs" type="number" min="1" max="32767" value={v} onChange={(e) => setV(e.target.value)} onBlur={() => !bad && n !== o.preset && onChange({ ...o, preset: n })} />
        {bad && <div className="mt-1 text-[11px] text-err">Whole number from 1 to 32767.</div>}
      </div>
      <div>
        <label className="label">{o.counterType === 'CTU' ? 'Reset input (R)' : 'Load input (LD)'}</label>
        <select className="input h-8 py-1 font-mono text-xs" value={o.resetTag ?? ''} onChange={(e) => onChange({ ...o, resetTag: e.target.value || undefined })}>
          <option value="">— none —</option>
          {bools.map((b) => <option key={b}>{b}</option>)}
        </select>
      </div>
      <p className="help">Status: {o.instance}.Q (done), {o.instance}.CV (current value).</p>
    </>
  );
}

/* ------------------------------------------------------------------------- */

function SimPanel({ ir, sim, inputs, setInput, running, setRunning, step, dt, setDt, reset }: {
  ir: PlcProject; sim: SimState; inputs: Record<string, boolean | number>; setInput: (n: string, v: boolean | number) => void; running: boolean; setRunning: (b: boolean) => void; step: (ms?: number) => void; dt: number; setDt: (n: number) => void; reset: () => void;
}) {
  const ins = ir.tags.filter((t) => t.direction === 'INPUT');
  const outs = ir.tags.filter((t) => t.direction !== 'INPUT' && ['BOOL', 'INT', 'DINT', 'REAL', 'WORD'].includes(t.dataType));
  const rungs = ir.programs[0].rungs;
  return (
    <div className="space-y-4 p-4 text-sm" data-testid="sim-panel">
      <div>
        <div className="mb-2 flex items-center justify-between">
          <span className="font-semibold">Simulation</span>
          <span className="font-mono text-xs text-muted">t = {(sim.time / 1000).toFixed(1)} s · scan {sim.scans}</span>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {running ? <Button size="sm" onClick={() => setRunning(false)} icon={<Pause className="h-3.5 w-3.5" />}>Pause</Button> : <Button size="sm" variant="primary" onClick={() => setRunning(true)} icon={<Play className="h-3.5 w-3.5" />} data-testid="sim-run">Run</Button>}
          <Button size="sm" onClick={() => step()} disabled={running} icon={<StepForward className="h-3.5 w-3.5" />} data-testid="sim-step">Step</Button>
          <select className="rounded border border-line px-1 text-xs" value={dt} onChange={(e) => setDt(Number(e.target.value))} aria-label="Step time">
            {[10, 100, 500, 1000].map((v) => <option key={v} value={v}>{v} ms / step</option>)}
          </select>
          <Button size="sm" onClick={reset} icon={<RotateCcw className="h-3.5 w-3.5" />}>Reset</Button>
        </div>
        <p className="help">Each step executes one complete scan: read inputs → evaluate rungs top to bottom → write outputs. Run executes a scan every 100 ms of simulated time.</p>
      </div>
      {sim.faults.length > 0 && <Alert tone="err" title="Runtime faults">{sim.faults.join(' ')}</Alert>}

      <div>
        <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Inputs</div>
        {ins.length === 0 && <p className="text-xs text-muted">No input tags.</p>}
        <ul className="space-y-1">
          {ins.map((t) => (
            <li key={t.name} className="flex items-center justify-between gap-2">
              <span className="truncate font-mono text-xs" title={t.name}>{t.name}</span>
              {t.dataType === 'BOOL' ? (
                <span className="flex shrink-0 items-center gap-1">
                  <button
                    className="rounded border border-line px-1.5 py-0.5 text-[11px] hover:bg-panel active:bg-primary-50"
                    onPointerDown={() => setInput(t.name, true)}
                    onPointerUp={() => setInput(t.name, false)}
                    onPointerLeave={(e) => e.buttons && setInput(t.name, false)}
                    title="Momentary: TRUE while held"
                  >Press</button>
                  <button
                    role="switch"
                    aria-checked={!!inputs[t.name]}
                    data-testid={`sim-in-${t.name}`}
                    onClick={() => setInput(t.name, !inputs[t.name])}
                    className={`w-12 rounded px-1.5 py-0.5 text-[11px] font-semibold ${inputs[t.name] ? 'bg-ok text-white' : 'bg-panel text-muted ring-1 ring-line'}`}
                  >{inputs[t.name] ? 'ON' : 'OFF'}</button>
                </span>
              ) : (
                <input className="input h-7 w-24 py-0 text-right font-mono text-xs" type="number" step="any" value={String(inputs[t.name] ?? 0)} onChange={(e) => setInput(t.name, Number(e.target.value) || 0)} />
              )}
            </li>
          ))}
        </ul>
      </div>

      <div>
        <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Outputs and internal values</div>
        <ul className="space-y-1">
          {outs.map((t) => {
            const v = sim.values[t.name];
            return (
              <li key={t.name} className="flex items-center justify-between text-xs" data-testid={`sim-out-${t.name}`}>
                <span className="truncate font-mono">{t.name}</span>
                {typeof v === 'boolean' ? <Badge tone={v ? 'ok' : 'neutral'}>{v ? 'ON' : 'OFF'}</Badge> : <span className="font-mono">{String(v ?? 0)}</span>}
              </li>
            );
          })}
        </ul>
      </div>

      {Object.keys(sim.timers).length > 0 && (
        <div>
          <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Timers</div>
          {Object.entries(sim.timers).map(([n, t]) => (
            <div key={n} className="mb-1.5 text-xs">
              <div className="flex justify-between"><span className="font-mono">{n}</span><span>IN {t.IN ? '1' : '0'} · Q <b className={t.Q ? 'text-ok' : ''}>{t.Q ? '1' : '0'}</b></span></div>
              <div className="mt-0.5 h-1.5 overflow-hidden rounded bg-panel"><div className="h-full bg-primary" style={{ width: `${t.PT ? Math.min(100, (t.ET / t.PT) * 100) : 0}%` }} /></div>
              <div className="text-right font-mono text-[10.5px] text-muted">ET {(t.ET / 1000).toFixed(1)} s / PT {(t.PT / 1000).toFixed(1)} s</div>
            </div>
          ))}
        </div>
      )}
      {Object.keys(sim.counters).length > 0 && (
        <div>
          <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Counters</div>
          {Object.entries(sim.counters).map(([n, c]) => (
            <div key={n} className="flex justify-between text-xs"><span className="font-mono">{n}</span><span>CV {c.CV} / PV {c.PV} · Q <b className={c.Q ? 'text-ok' : ''}>{c.Q ? '1' : '0'}</b></span></div>
          ))}
        </div>
      )}
      <div>
        <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Rung status</div>
        <div className="flex flex-wrap gap-1">
          {rungs.map((r, i) => (
            <span key={r.id} className={`rounded px-1.5 py-0.5 font-mono text-[11px] ${sim.rungPower[r.id] ? 'bg-ok/15 text-ok' : 'bg-panel text-muted'}`} title={sim.rungPower[r.id] ? 'Energised' : 'De-energised'}>
              {String(i + 1).padStart(3, '0')}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
