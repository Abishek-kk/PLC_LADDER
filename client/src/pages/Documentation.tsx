import { useEffect, useMemo, useState } from 'react';
import type { InstructionDef } from '@plc/core';
import { api, errorMessage } from '../api/client';
import type { PlatformDto } from '../api/types';
import { Alert, Badge, Card, PageHeader, Spinner, Tabs } from '../components/ui';

type Tab = 'workflow' | 'grammar' | 'instructions' | 'keywords' | 'platforms' | 'safety';
type Docs = Awaited<ReturnType<typeof api.plc.instructions>>;

export default function Documentation() {
  const [tab, setTab] = useState<Tab>('workflow');
  const [docs, setDocs] = useState<Docs | null>(null);
  const [platforms, setPlatforms] = useState<PlatformDto[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.plc.instructions().then(setDocs).catch((e) => setError(errorMessage(e)));
    api.plc.platforms().then(setPlatforms).catch(() => setPlatforms([]));
  }, []);

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader title="Documentation" description="How the application interprets instructions, which PLC instructions are supported, and its limitations." />
      <div className="mb-4">
        <Tabs<Tab> value={tab} onChange={setTab} items={[
          { id: 'workflow', label: 'Workflow' }, { id: 'grammar', label: 'Instruction grammar' }, { id: 'instructions', label: 'Supported instructions' },
          { id: 'keywords', label: 'Keywords' }, { id: 'platforms', label: 'PLC platforms' }, { id: 'safety', label: 'Safety and limitations' },
        ]} />
      </div>
      {error && <Alert tone="err" className="mb-4">{error}</Alert>}
      {tab === 'workflow' && <Workflow />}
      {tab === 'grammar' && (docs ? <Grammar docs={docs} /> : <Spinner />)}
      {tab === 'instructions' && (docs ? <Instructions list={docs.instructions} /> : <Spinner />)}
      {tab === 'keywords' && (docs ? <Keywords docs={docs} /> : <Spinner />)}
      {tab === 'platforms' && (platforms ? <Platforms list={platforms} /> : <Spinner />)}
      {tab === 'safety' && <Safety />}
    </div>
  );
}

function Workflow() {
  const steps = [
    ['Voice input', 'Record in the browser (MediaRecorder) or upload WAV, MP3, M4A, OGG or WebM. Audio is stored in local application storage only.'],
    ['Offline speech-to-text', 'The backend validates the file, converts it with FFmpeg to 16 kHz mono PCM and runs the local Vosk model. Word confidences are returned; low-confidence words are highlighted and must be reviewed.'],
    ['Review', 'You correct the transcription. Nothing is interpreted until you continue.'],
    ['Rule-based parsing', 'Normalisation (number words, synonyms, units), sentence and clause splitting, keyword dictionaries and grammar patterns identify devices, conditions, actions, timers and counters. Every decision is logged.'],
    ['Clarification', 'Ambiguous, incomplete or unsupported statements produce errors; interpretations that involve an assumption must be confirmed explicitly. Executable logic is not generated while errors remain.'],
    ['Logic engine', 'Deterministic rules (seal-in, direct coil, TON/TOF/TP, CTU, set/reset, interlocks) build one intermediate representation (IR), validated with a Zod schema.'],
    ['Outputs', 'The ladder diagram, Structured Text, validator, simulator and all exports are generated from that IR. The IR hash in the code header proves which model produced it.'],
    ['Edit, validate, simulate', 'Edit the diagram (the code is regenerated), configure I/O, run static validation and the scan-cycle simulator, then export SVG, PNG, PDF, .st, JSON, CSV or the engineering report.'],
  ];
  return (
    <Card>
      <ol className="space-y-3">
        {steps.map(([t, d], i) => (
          <li key={t} className="flex gap-3">
            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary-50 text-xs font-semibold text-primary">{i + 1}</span>
            <div><div className="text-sm font-medium">{t}</div><div className="text-sm text-muted">{d}</div></div>
          </li>
        ))}
      </ol>
    </Card>
  );
}

function Grammar({ docs }: { docs: Docs }) {
  return (
    <div className="space-y-5">
      <Card title="Supported sentence patterns" bodyClass="">
        <table className="w-full border-collapse">
          <thead><tr><th className="th w-2/5">Pattern</th><th className="th">Example</th></tr></thead>
          <tbody>{docs.grammar.map((g) => <tr key={g.pattern}><td className="td font-mono text-xs">{g.pattern}</td><td className="td text-sm">{g.example}</td></tr>)}</tbody>
        </table>
      </Card>
      <Card title="Tips for reliable interpretation">
        <ul className="list-disc space-y-1 pl-5 text-sm">
          <li>State one rule per sentence and name the device each time (“the conveyor motor”, not “it”, when several devices exist).</li>
          <li>Give times with units (“5 seconds”, “500 milliseconds”) and counts with a noun (“after 10 products”).</li>
          <li>Describe stop conditions explicitly. The engine adds a seal-in only when start and stop conditions are both given.</li>
          <li>Say “only when” or “while” for permissives and interlocks, “unless” for blocking conditions.</li>
          <li>Unrecognised device names are reported instead of guessed. Rename tags on the analysis page if needed.</li>
        </ul>
      </Card>
      <Card title="Not supported (reported as unsupported)" bodyClass="">
        <table className="w-full border-collapse">
          <thead><tr><th className="th w-1/3">Feature</th><th className="th">Explanation</th></tr></thead>
          <tbody>{docs.keywords.unsupported.map((u) => <tr key={u.feature}><td className="td text-sm">{u.feature}</td><td className="td text-sm text-muted">{u.explanation}</td></tr>)}</tbody>
        </table>
      </Card>
    </div>
  );
}

function Instructions({ list }: { list: InstructionDef[] }) {
  const groups = useMemo(() => {
    const m = new Map<string, InstructionDef[]>();
    for (const d of list) m.set(d.category, [...(m.get(d.category) ?? []), d]);
    return [...m.entries()];
  }, [list]);
  const impl = list.filter((d) => d.status === 'implemented').length;
  return (
    <div className="space-y-5">
      <Alert>{impl} instructions are implemented end to end (IR, ladder, Structured Text, validation, simulation). {list.length - impl} are planned and are not offered in the editor or produced by the parser.</Alert>
      {groups.map(([cat, defs]) => (
        <Card key={cat} title={cat} bodyClass="">
          <table className="w-full border-collapse">
            <thead><tr><th className="th w-48">Instruction</th><th className="th w-40">IEC 61131-3</th><th className="th">Description</th><th className="th w-28">Status</th></tr></thead>
            <tbody>
              {defs.map((d) => (
                <tr key={d.id}>
                  <td className="td text-sm font-medium">{d.name}</td>
                  <td className="td font-mono text-xs">{d.iec}</td>
                  <td className="td text-sm text-muted">{d.description}</td>
                  <td className="td"><Badge tone={d.status === 'implemented' ? 'ok' : 'neutral'}>{d.status === 'implemented' ? 'Implemented' : 'Planned'}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      ))}
    </div>
  );
}

function Keywords({ docs }: { docs: Docs }) {
  const k = docs.keywords;
  const chips = (items: string[]) => <div className="flex flex-wrap gap-1.5">{items.map((i) => <span key={i} className="rounded border border-line bg-panel px-1.5 py-0.5 font-mono text-xs">{i}</span>)}</div>;
  return (
    <div className="grid gap-5 md:grid-cols-2">
      <Card title={`Input devices (${k.inputs.length})`}>{chips(k.inputs.map((i) => i.phrase))}</Card>
      <Card title={`Output devices (${k.outputs.length})`}>{chips(k.outputs.map((i) => i.phrase))}</Card>
      <Card title="Switch-on verbs">{chips(k.onVerbs)}</Card>
      <Card title="Switch-off verbs">{chips(k.offVerbs)}</Card>
      <Card title="Condition markers" className="md:col-span-2">{chips(k.conditionMarkers)}</Card>
    </div>
  );
}

function Platforms({ list }: { list: PlatformDto[] }) {
  return (
    <div className="space-y-4">
      <Alert tone="warn">Only the generic IEC 61131-3 adapter is implemented. Vendor adapters define their interface but do not produce output, and no vendor project files are generated.</Alert>
      {list.map((p) => (
        <Card key={p.id} title={<span className="flex items-center gap-2">{p.name} <Badge tone={p.status === 'implemented' ? 'ok' : 'neutral'}>{p.status === 'implemented' ? 'Implemented' : 'Not implemented'}</Badge></span>}>
          <dl className="grid grid-cols-[150px_1fr] gap-y-1.5 text-sm">
            <dt className="text-muted">Vendor</dt><dd>{p.vendor}</dd>
            <dt className="text-muted">Addressing</dt><dd>{p.addressing.description} <code className="text-xs">{p.addressing.example}</code></dd>
            <dt className="text-muted">Timer semantics</dt><dd>{p.timerSemantics}</dd>
            <dt className="text-muted">Counter semantics</dt><dd>{p.counterSemantics}</dd>
            <dt className="text-muted">Export format</dt><dd>{p.exportFormat}</dd>
            <dt className="text-muted">Instructions</dt><dd className="font-mono text-xs">{p.supportedInstructions.length ? p.supportedInstructions.join(', ') : '—'}</dd>
            <dt className="text-muted">Limitations</dt><dd><ul className="list-disc pl-5">{p.limitations.map((l) => <li key={l}>{l}</li>)}</ul></dd>
          </dl>
        </Card>
      ))}
    </div>
  );
}

function Safety() {
  return (
    <Card>
      <ul className="list-disc space-y-2 pl-5 text-sm">
        <li><b>Not a safety tool.</b> The application is not safety-certified. Emergency stops, guard monitoring and other safety functions must be implemented with safety-rated hardware or a safety PLC and validated by qualified personnel.</li>
        <li>Signals such as emergency stops and guard switches are marked as <i>safety-related</i> and kept visible in the I/O list, validator and report. They are still treated as ordinary PLC signals in the generated logic.</li>
        <li>Static validation finds structural and logical problems. It does not prove that the machine behaves correctly in every physical condition.</li>
        <li>The simulator is an offline software model of scan-cycle execution. It is not connected to a PLC or physical I/O and does not model I/O delays, wiring or hardware faults.</li>
        <li>Generated Structured Text targets generic IEC 61131-3. It has not been verified on a specific vendor toolchain; review and test it there before use.</li>
        <li>Speech recognition can mishear words. The application highlights low-confidence words and never generates logic before you confirm the text.</li>
        <li>The application does not execute user-provided PLC code.</li>
      </ul>
    </Card>
  );
}
