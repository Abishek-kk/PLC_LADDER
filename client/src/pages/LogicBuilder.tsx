import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Download, Workflow, FileCode2 } from 'lucide-react';
import { formatTime, irHash, type LogicNode, type Operand, type OutputElement } from '@plc/core';
import { api, errorMessage } from '../api/client';
import { useProject } from '../store/projectStore';
import { RequireProject } from '../components/RequireProject';
import { Badge, Button, Card, KeyVal, PageHeader, Tabs, toast } from '../components/ui';
import { PLATFORM_LABEL, formatDate } from '../lib/format';

const OPS = { EQ: '=', NE: '<>', GT: '>', GE: '>=', LT: '<', LE: '<=' };
const opnd = (o: Operand) => (o.kind === 'tag' ? o.tag : String(o.value));

/** Boolean text of a logic tree (same structure the ladder draws). */
export function logicText(n: LogicNode | null, parent: 'series' | 'parallel' | null = null): string {
  if (!n) return 'TRUE (unconditional)';
  switch (n.kind) {
    case 'contact':
      return n.variant === 'NO' ? n.tag : n.variant === 'NC' ? `NOT ${n.tag}` : n.variant === 'P' ? `RISING(${n.tag})` : `FALLING(${n.tag})`;
    case 'compare':
      return `${opnd(n.a)} ${OPS[n.op]} ${opnd(n.b)}`;
    case 'series':
      return n.items.map((c) => logicText(c, 'series')).join(' AND ');
    case 'parallel': {
      const s = n.branches.map((c) => logicText(c, 'parallel')).join(' OR ');
      return parent ? `(${s})` : s;
    }
  }
}

function outputText(o: OutputElement): string {
  switch (o.kind) {
    case 'coil':
      return { OUT: `${o.tag} := power`, NEG: `${o.tag} := NOT power`, SET: `SET ${o.tag}`, RESET: `RESET ${o.tag}` }[o.variant];
    case 'timer':
      return `${o.timerType} ${o.instance} (PT ${formatTime(o.presetMs)})`;
    case 'counter':
      return `${o.counterType} ${o.instance} (PV ${o.preset}${o.resetTag ? `, ${o.counterType === 'CTU' ? 'R' : 'LD'} ${o.resetTag}` : ''})`;
    case 'math':
      return o.op === 'MOVE' ? `MOVE ${opnd(o.in1)} → ${o.out}` : `${o.out} := ${opnd(o.in1)} ${o.op} ${o.in2 ? opnd(o.in2) : ''}`;
  }
}

export default function LogicBuilder() {
  return (
    <RequireProject title="The PLC logic builder" needIr>
      <Inner />
    </RequireProject>
  );
}

function Inner() {
  const { ir, project, dirty, save } = useProject();
  const p = ir!;
  const [tab, setTab] = useState<'rungs' | 'tags' | 'decisions' | 'json'>('rungs');
  const prog = p.programs[0];
  const decisions = project!.analysis?.buildDecisions ?? [];
  const sentences = project!.analysis?.sentences ?? [];

  async function downloadJson() {
    try {
      if (dirty) await save();
      toast.ok(`Downloaded ${await api.download('json', { projectId: project!.id })}`);
    } catch (e) {
      toast.err(errorMessage(e));
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="PLC Logic Builder"
        description="The intermediate representation (IR): the single validated logic model from which the ladder diagram, the Structured Text, the validator and the simulator are all derived."
        actions={
          <>
            <Link to="/ladder"><Button icon={<Workflow className="h-4 w-4" />}>Ladder editor</Button></Link>
            <Link to="/code"><Button icon={<FileCode2 className="h-4 w-4" />}>Code</Button></Link>
            <Button onClick={downloadJson} icon={<Download className="h-4 w-4" />}>Download JSON</Button>
          </>
        }
      />
      <div className="mb-5 grid gap-5 md:grid-cols-2">
        <Card title="Project">
          <KeyVal rows={[
            ['Project', p.projectName],
            ['Machine', p.machineName || '—'],
            ['Standard', 'IEC 61131-3'],
            ['Target', PLATFORM_LABEL[p.target] ?? p.target],
            ['Schema version', p.schemaVersion],
            ['Logic model hash', <code key="h" className="text-xs">{irHash(p)}</code>],
          ]} />
        </Card>
        <Card title="Program structure">
          <KeyVal rows={[
            ['Program', prog.name],
            ['Task', `${prog.task.name} · ${prog.task.type}${prog.task.intervalMs ? ` · ${prog.task.intervalMs} ms` : ''}`],
            ['Rungs (networks)', String(prog.rungs.length)],
            ['Tags', `${p.tags.length} (${p.tags.filter((t) => t.direction === 'INPUT').length} inputs, ${p.tags.filter((t) => t.direction === 'OUTPUT').length} outputs, ${p.tags.filter((t) => t.direction === 'INTERNAL').length} internal)`],
            ['Execution order', 'Rungs top to bottom, once per scan'],
            ['Confirmed instruction', project!.analysis?.confirmedAt ? formatDate(project!.analysis.confirmedAt) : 'Built manually'],
          ]} />
        </Card>
      </div>

      <div className="mb-3">
        <Tabs value={tab} onChange={setTab} items={[{ id: 'rungs', label: 'Rungs' }, { id: 'tags', label: 'Variables' }, { id: 'decisions', label: 'Engine decisions' }, { id: 'json', label: 'JSON' }]} />
      </div>

      {tab === 'rungs' && (
        <Card bodyClass="">
          <table className="w-full border-collapse">
            <thead><tr><th className="th w-16">Rung</th><th className="th">Condition (power flow)</th><th className="th">Outputs</th><th className="th">Origin</th></tr></thead>
            <tbody>
              {prog.rungs.map((r, i) => (
                <tr key={r.id}>
                  <td className="td font-mono text-xs">{String(i + 1).padStart(3, '0')}</td>
                  <td className="td">
                    {r.comment && <div className="mb-1 text-xs text-muted">{r.comment}</div>}
                    <code className="text-xs">{logicText(r.logic)}</code>
                  </td>
                  <td className="td"><ul className="space-y-0.5">{r.outputs.map((o) => <li key={o.id} className="font-mono text-xs">{outputText(o)}</li>)}{!r.outputs.length && <li className="text-xs text-err">No output</li>}</ul></td>
                  <td className="td text-xs text-muted">
                    {r.source?.kind === 'parser' ? <>Sentence {(r.source.sentenceIndex ?? 0) + 1}{sentences[r.source.sentenceIndex ?? -1] ? <div className="mt-0.5 italic">“{sentences[r.source.sentenceIndex!]}”</div> : null}</> : 'Manual'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      {tab === 'tags' && (
        <Card bodyClass="">
          <table className="w-full border-collapse">
            <thead><tr><th className="th">Name</th><th className="th">Data type</th><th className="th">Direction</th><th className="th">Class</th><th className="th">Address</th><th className="th">Description</th></tr></thead>
            <tbody>
              {p.tags.map((t) => (
                <tr key={t.name}>
                  <td className="td font-mono text-xs">{t.name} {t.safetyRelated && <Badge tone="warn">safety-related</Badge>}</td>
                  <td className="td font-mono text-xs">{t.dataType}</td>
                  <td className="td text-xs">{t.direction}</td>
                  <td className="td text-xs">{t.ioKind ?? '—'}</td>
                  <td className="td font-mono text-xs">{t.address ?? '—'}</td>
                  <td className="td text-xs text-muted">{t.description ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      {tab === 'decisions' && (
        <Card bodyClass="">
          {decisions.length === 0 ? (
            <p className="p-4 text-sm text-muted">No engine decisions are recorded (the logic was built or edited manually).</p>
          ) : (
            <ul className="divide-y divide-line">
              {decisions.map((d, i) => (
                <li key={i} className="flex gap-3 px-4 py-2 text-sm">
                  <span className="w-28 shrink-0 font-mono text-xs text-muted">{d.rule}</span>
                  <span className="flex-1">{d.detail}</span>
                  <span className="text-xs text-muted">{d.sentenceIndex !== undefined ? `Sentence ${d.sentenceIndex + 1}` : ''}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
      {tab === 'json' && (
        <pre className="max-h-[65vh] overflow-auto rounded-md border border-line bg-panel p-3 font-mono text-[12px] leading-5">{JSON.stringify(p, null, 2)}</pre>
      )}
    </div>
  );
}
