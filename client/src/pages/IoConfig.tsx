import { useMemo, useState } from 'react';
import { Plus, Trash2, Wand2, PencilLine, ShieldAlert } from 'lucide-react';
import { autoAssignIecAddresses, getAdapter, renameTagEverywhere, logicTagRefs, outputReadRefs, outputWriteRef, baseTag, type DataType, type PlcProject, type Tag } from '@plc/core';
import { useProject } from '../store/projectStore';
import { RequireProject } from '../components/RequireProject';
import { Alert, Badge, Button, Card, Modal, PageHeader, toast } from '../components/ui';
import { ioKindFor, nameError } from '../lib/irEdit';

type ClassFilter = 'ALL' | 'DI' | 'DO' | 'AI' | 'AO' | 'MEMORY' | 'FB';
const FB: DataType[] = ['TON', 'TOF', 'TP', 'CTU', 'CTD', 'CTUD', 'R_TRIG', 'F_TRIG'];
const CLASS_LABEL: Record<ClassFilter, string> = { ALL: 'All', DI: 'Digital inputs', DO: 'Digital outputs', AI: 'Analog inputs', AO: 'Analog outputs', MEMORY: 'Internal', FB: 'Timers / counters' };

const DEVICE_TYPES: Record<string, string[]> = {
  DI: ['push button', 'limit switch', 'proximity sensor', 'photoelectric sensor', 'selector switch', 'guard switch', 'emergency stop', 'pressure switch', 'level switch', 'feedback contact'],
  DO: ['motor', 'contactor', 'solenoid valve', 'indicator lamp', 'buzzer', 'relay', 'pump', 'fan', 'heater'],
  AI: ['temperature', 'pressure', 'level', 'flow', 'voltage', 'current'],
  AO: ['speed reference', 'valve position', 'temperature setpoint', 'pressure setpoint'],
};

function classOf(t: Tag): ClassFilter {
  if (FB.includes(t.dataType)) return 'FB';
  return t.ioKind ?? ioKindFor(t) ?? 'MEMORY';
}

function usage(ir: PlcProject, name: string): number[] {
  const rungs: number[] = [];
  ir.programs[0].rungs.forEach((r, i) => {
    const refs = [...logicTagRefs(r.logic), ...r.outputs.flatMap((o) => [...outputReadRefs(o), outputWriteRef(o), ...(o.kind === 'timer' || o.kind === 'counter' ? [o.instance] : [])])];
    if (refs.some((x) => baseTag(x) === name)) rungs.push(i + 1);
  });
  return rungs;
}

export default function IoConfig() {
  return (
    <RequireProject title="I/O configuration" needIr>
      <Inner />
    </RequireProject>
  );
}

function Inner() {
  const { ir, setIr } = useProject();
  const p = ir!;
  const [filter, setFilter] = useState<ClassFilter>('ALL');
  const [renaming, setRenaming] = useState<Tag | null>(null);
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<Tag | null>(null);
  const adapter = getAdapter(p.target);

  const dupAddr = useMemo(() => {
    const m = new Map<string, number>();
    for (const t of p.tags) if (t.address) m.set(t.address.toUpperCase(), (m.get(t.address.toUpperCase()) ?? 0) + 1);
    return m;
  }, [p.tags]);

  const rows = p.tags.filter((t) => filter === 'ALL' || classOf(t) === filter);
  const update = (name: string, patch: Partial<Tag>) => setIr({ ...p, tags: p.tags.map((t) => (t.name === name ? { ...t, ...patch } : t)) });

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const t of p.tags) c[classOf(t)] = (c[classOf(t)] ?? 0) + 1;
    return c;
  }, [p.tags]);

  return (
    <div className="mx-auto max-w-[1300px]">
      <PageHeader
        title="I/O Configuration"
        description={`Tag table of the logic model. Addresses are validated with the ${adapter.name} adapter (${adapter.addressing.description}); no vendor address format is assumed.`}
        actions={
          <>
            <Button onClick={() => { setIr({ ...p, tags: autoAssignIecAddresses(p.tags) }); toast.ok('IEC addresses assigned to tags without an address'); }} disabled={p.target !== 'IEC_61131_3'} icon={<Wand2 className="h-4 w-4" />}>Auto-assign IEC addresses</Button>
            <Button variant="primary" onClick={() => setAdding(true)} icon={<Plus className="h-4 w-4" />}>Add tag</Button>
          </>
        }
      />
      <div className="mb-3 flex flex-wrap gap-1.5">
        {(Object.keys(CLASS_LABEL) as ClassFilter[]).map((f) => (
          <button key={f} onClick={() => setFilter(f)} className={`rounded-md border px-2.5 py-1 text-xs ${filter === f ? 'border-primary bg-primary-50 text-primary' : 'border-line hover:bg-panel'}`}>
            {CLASS_LABEL[f]} <span className="text-muted">{f === 'ALL' ? p.tags.length : counts[f] ?? 0}</span>
          </button>
        ))}
      </div>
      <Card bodyClass="overflow-x-auto">
        <table className="w-full min-w-[1100px] border-collapse" data-testid="io-table">
          <thead>
            <tr>
              <th className="th">Tag name</th><th className="th">Class</th><th className="th">Data type</th><th className="th">Direction</th><th className="th">Device type</th>
              <th className="th w-32">Address</th><th className="th w-28">Module</th><th className="th w-20">Channel</th><th className="th">Description</th><th className="th">Used in</th><th className="th" />
            </tr>
          </thead>
          <tbody>
            {rows.map((t) => {
              const fb = FB.includes(t.dataType);
              const addrErr = t.address ? adapter.validateAddress(t) : null;
              const dup = t.address && (dupAddr.get(t.address.toUpperCase()) ?? 0) > 1;
              const cls = classOf(t);
              const used = usage(p, t.name);
              return (
                <tr key={t.name}>
                  <td className="td">
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono text-xs">{t.name}</span>
                      {t.safetyRelated && <span title="Safety-related signal"><ShieldAlert className="h-3.5 w-3.5 text-warn" /></span>}
                    </div>
                  </td>
                  <td className="td"><Badge tone={cls === 'DI' || cls === 'AI' ? 'blue' : cls === 'DO' || cls === 'AO' ? 'ok' : 'neutral'}>{cls === 'FB' ? 'FB' : cls}</Badge></td>
                  <td className="td">
                    {fb ? <span className="font-mono text-xs">{t.dataType}</span> : (
                      <select className="rounded border border-line px-1 py-0.5 font-mono text-xs" value={t.dataType} onChange={(e) => { const dataType = e.target.value as DataType; update(t.name, { dataType, ioKind: ioKindFor({ dataType, direction: t.direction }) }); }}>
                        {['BOOL', 'INT', 'DINT', 'REAL', 'WORD'].map((d) => <option key={d}>{d}</option>)}
                      </select>
                    )}
                  </td>
                  <td className="td">
                    {fb ? <span className="text-xs text-muted">INTERNAL</span> : (
                      <select className="rounded border border-line px-1 py-0.5 text-xs" value={t.direction} onChange={(e) => { const direction = e.target.value as Tag['direction']; update(t.name, { direction, ioKind: ioKindFor({ dataType: t.dataType, direction }), address: undefined }); }}>
                        <option>INPUT</option><option>OUTPUT</option><option>INTERNAL</option>
                      </select>
                    )}
                  </td>
                  <td className="td">
                    {fb ? '—' : (
                      <input list={`dt-${cls}`} className="w-36 rounded border border-line px-1.5 py-0.5 text-xs" defaultValue={t.deviceType ?? ''} maxLength={40} onBlur={(e) => e.target.value.trim() !== (t.deviceType ?? '') && update(t.name, { deviceType: e.target.value.trim() || undefined })} />
                    )}
                  </td>
                  <td className="td">
                    {fb ? '—' : (
                      <>
                        <input key={t.address ?? ''} className={`w-28 rounded border px-1.5 py-0.5 font-mono text-xs ${addrErr || dup ? 'border-err' : 'border-line'}`} defaultValue={t.address ?? ''} maxLength={32} placeholder="—" onBlur={(e) => e.target.value.trim() !== (t.address ?? '') && update(t.name, { address: e.target.value.trim() || undefined })} aria-label={`Address of ${t.name}`} />
                        {addrErr && <div className="mt-0.5 text-[11px] text-err">{addrErr}</div>}
                        {dup && <div className="mt-0.5 text-[11px] text-err">Duplicate address</div>}
                      </>
                    )}
                  </td>
                  <td className="td">{fb ? '—' : <input className="w-24 rounded border border-line px-1.5 py-0.5 text-xs" defaultValue={t.hardwareModule ?? ''} maxLength={40} onBlur={(e) => e.target.value.trim() !== (t.hardwareModule ?? '') && update(t.name, { hardwareModule: e.target.value.trim() || undefined })} />}</td>
                  <td className="td">{fb ? '—' : <input type="number" min={0} max={4095} className="w-16 rounded border border-line px-1.5 py-0.5 text-xs" defaultValue={t.channel ?? ''} onBlur={(e) => { const v = e.target.value === '' ? undefined : Math.max(0, Math.min(4095, Math.trunc(Number(e.target.value)))); if (v !== t.channel) update(t.name, { channel: Number.isFinite(v as number) ? v : undefined }); }} />}</td>
                  <td className="td"><input className="w-full min-w-[160px] rounded border border-line px-1.5 py-0.5 text-xs" defaultValue={t.description ?? ''} maxLength={200} onBlur={(e) => e.target.value.trim() !== (t.description ?? '') && update(t.name, { description: e.target.value.trim() || undefined })} /></td>
                  <td className="td text-xs text-muted">{used.length ? used.map((n) => String(n).padStart(3, '0')).join(', ') : <span className="text-warn">unused</span>}</td>
                  <td className="td whitespace-nowrap text-right">
                    <button className="rounded p-1 text-muted hover:bg-panel hover:text-ink" title="Rename everywhere" onClick={() => setRenaming(t)} aria-label={`Rename ${t.name}`}><PencilLine className="h-4 w-4" /></button>
                    <button className="rounded p-1 text-muted hover:bg-err/10 hover:text-err" title="Delete" onClick={() => setDeleting(t)} aria-label={`Delete ${t.name}`}><Trash2 className="h-4 w-4" /></button>
                  </td>
                </tr>
              );
            })}
            {rows.length === 0 && <tr><td className="td text-muted" colSpan={11}>No tags in this class.</td></tr>}
          </tbody>
        </table>
        {Object.entries(DEVICE_TYPES).map(([k, list]) => (
          <datalist key={k} id={`dt-${k}`}>{list.map((d) => <option key={d} value={d} />)}</datalist>
        ))}
      </Card>
      <p className="mt-3 text-xs text-muted">Signals marked <ShieldAlert className="inline h-3 w-3 text-warn" /> interface with safety functions. They are handled as ordinary PLC signals here; safety functions must be implemented in safety-rated hardware or a safety PLC.</p>

      <RenameModal tag={renaming} ir={p} onClose={() => setRenaming(null)} onRename={(from, to) => { setIr(renameTagEverywhere(p, from, to)); setRenaming(null); toast.ok(`Renamed ${from} to ${to} in all rungs`); }} />
      <AddTagModal open={adding} ir={p} onClose={() => setAdding(false)} onAdd={(t) => { setIr({ ...p, tags: [...p.tags, t] }); setAdding(false); }} />
      <Modal open={!!deleting} title={`Delete ${deleting?.name}?`} onClose={() => setDeleting(null)} footer={<><Button onClick={() => setDeleting(null)}>Cancel</Button><Button variant="danger" disabled={!!deleting && usage(p, deleting.name).length > 0} onClick={() => { setIr({ ...p, tags: p.tags.filter((t) => t.name !== deleting!.name) }); setDeleting(null); }}>Delete tag</Button></>}>
        {deleting && usage(p, deleting.name).length > 0 ? (
          <Alert tone="warn">This tag is used in rung(s) {usage(p, deleting.name).join(', ')}. Remove those instructions in the Ladder Editor first, so no instruction references an undefined tag.</Alert>
        ) : (
          <p className="text-sm">The tag is not used by any instruction and will be removed from the tag table.</p>
        )}
      </Modal>
    </div>
  );
}

function RenameModal({ tag, ir, onClose, onRename }: { tag: Tag | null; ir: PlcProject; onClose: () => void; onRename: (from: string, to: string) => void }) {
  const [name, setName] = useState('');
  const open = !!tag;
  const [lastTag, setLastTag] = useState<string | null>(null);
  if (tag && lastTag !== tag.name) { setLastTag(tag.name); setName(tag.name); }
  const err = tag && name !== tag.name ? nameError(ir, name) : null;
  return (
    <Modal open={open} title={`Rename ${tag?.name}`} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!!err || name === tag?.name} onClick={() => onRename(tag!.name, name)}>Rename everywhere</Button></>}>
      <label className="label" htmlFor="rn">New name</label>
      <input id="rn" className="input font-mono uppercase" value={name} maxLength={64} onChange={(e) => setName(e.target.value.toUpperCase())} autoFocus />
      {err && <p className="mt-1 text-xs text-err">{err}</p>}
      <p className="help">All contacts, coils, operands and function block references are updated, so the diagram and the code stay consistent.</p>
    </Modal>
  );
}

function AddTagModal({ open, ir, onClose, onAdd }: { open: boolean; ir: PlcProject; onClose: () => void; onAdd: (t: Tag) => void }) {
  const [name, setName] = useState('');
  const [dataType, setDataType] = useState<DataType>('BOOL');
  const [direction, setDirection] = useState<Tag['direction']>('INPUT');
  const [deviceType, setDeviceType] = useState('');
  const [description, setDescription] = useState('');
  const [safety, setSafety] = useState(false);
  const err = name ? nameError(ir, name) : null;
  const submit = () => {
    if (!name || err) return;
    onAdd({ name, dataType, direction, ioKind: ioKindFor({ dataType, direction }), deviceType: deviceType.trim() || undefined, description: description.trim() || undefined, safetyRelated: safety || undefined });
    setName(''); setDescription(''); setDeviceType(''); setSafety(false);
  };
  return (
    <Modal open={open} title="Add tag" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!name || !!err} onClick={submit}>Add tag</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <div className="col-span-2">
          <label className="label" htmlFor="tn">Tag name</label>
          <input id="tn" className="input font-mono uppercase" value={name} maxLength={64} onChange={(e) => setName(e.target.value.toUpperCase())} autoFocus />
          {err && <p className="mt-1 text-xs text-err">{err}</p>}
        </div>
        <div>
          <label className="label" htmlFor="tt">Data type</label>
          <select id="tt" className="input" value={dataType} onChange={(e) => setDataType(e.target.value as DataType)}>{['BOOL', 'INT', 'DINT', 'REAL', 'WORD'].map((d) => <option key={d}>{d}</option>)}</select>
        </div>
        <div>
          <label className="label" htmlFor="td">Direction</label>
          <select id="td" className="input" value={direction} onChange={(e) => setDirection(e.target.value as Tag['direction'])}><option>INPUT</option><option>OUTPUT</option><option>INTERNAL</option></select>
        </div>
        <div className="col-span-2">
          <label className="label" htmlFor="tdev">Device type</label>
          <input id="tdev" className="input" list={`dt-${ioKindFor({ dataType, direction })}`} value={deviceType} maxLength={40} onChange={(e) => setDeviceType(e.target.value)} />
        </div>
        <div className="col-span-2">
          <label className="label" htmlFor="tdesc">Description</label>
          <input id="tdesc" className="input" value={description} maxLength={200} onChange={(e) => setDescription(e.target.value)} />
        </div>
        <label className="col-span-2 flex items-center gap-2 text-sm"><input type="checkbox" checked={safety} onChange={(e) => setSafety(e.target.checked)} /> Safety-related signal (informational; not a safety rating)</label>
      </div>
    </Modal>
  );
}
