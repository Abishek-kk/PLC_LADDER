import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Keyboard, Mic, Upload } from 'lucide-react';
import { api, ApiError, errorMessage } from '../api/client';
import type { PlatformDto } from '../api/types';
import { useProject } from '../store/projectStore';
import { Alert, Badge, Button, Card, PageHeader, toast } from '../components/ui';

const MANUFACTURERS: Record<string, string> = {
  IEC_61131_3: 'Generic',
  SIEMENS: 'Siemens',
  ROCKWELL: 'Rockwell Automation / Allen-Bradley',
  MITSUBISHI: 'Mitsubishi',
  SCHNEIDER: 'Schneider Electric',
  OMRON: 'Omron',
};

export default function NewProject() {
  const nav = useNavigate();
  const [params] = useSearchParams();
  const setProject = useProject((s) => s.setProject);
  const [platforms, setPlatforms] = useState<PlatformDto[]>([]);
  const [form, setForm] = useState({
    projectName: '',
    machineName: '',
    description: '',
    plcPlatform: 'IEC_61131_3',
    plcModel: '',
    inputMethod: (params.get('then')?.includes('upload') ? 'upload' : params.get('then')?.includes('text') ? 'text' : 'voice') as 'voice' | 'upload' | 'text',
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  useEffect(() => {
    api.plc.platforms().then(setPlatforms).catch(() => setPlatforms([]));
  }, []);

  const set = (k: keyof typeof form, v: string) => setForm((f) => ({ ...f, [k]: v }));
  const selected = platforms.find((p) => p.id === form.plcPlatform);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!form.projectName.trim()) errs.projectName = 'Project name is required.';
    if (form.projectName.length > 120) errs.projectName = 'Maximum 120 characters.';
    if (selected && selected.status !== 'implemented') errs.plcPlatform = 'This target is not implemented yet. Use Generic IEC 61131-3.';
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setBusy(true);
    setServerError(null);
    try {
      const p = await api.projects.create({
        ...form,
        plcManufacturer: MANUFACTURERS[form.plcPlatform] ?? 'Generic',
        programmingStandard: 'IEC_61131_3',
      });
      setProject(p);
      toast.ok(`Project "${p.projectName}" created`);
      const then = params.get('then');
      nav(then && then.startsWith('/') ? then : `/voice?tab=${form.inputMethod === 'voice' ? 'record' : form.inputMethod}`);
    } catch (err) {
      setServerError(err instanceof ApiError && err.details ? `${err.message}` : errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader title="New Project" description="Each project gets a unique ID and stores its instruction, logic model, generated code, validation results and version history locally." />
      <form onSubmit={submit} noValidate>
        <Card title="Project details">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="md:col-span-2">
              <label className="label" htmlFor="pn">Project name *</label>
              <input id="pn" className="input" value={form.projectName} maxLength={120} onChange={(e) => set('projectName', e.target.value)} placeholder="e.g. Conveyor Line 2 – Start/Stop" />
              {errors.projectName && <p className="mt-1 text-xs text-err">{errors.projectName}</p>}
            </div>
            <div>
              <label className="label" htmlFor="mn">Machine name</label>
              <input id="mn" className="input" value={form.machineName} maxLength={120} onChange={(e) => set('machineName', e.target.value)} placeholder="e.g. Infeed conveyor" />
            </div>
            <div>
              <label className="label" htmlFor="std">Programming standard</label>
              <input id="std" className="input" value="IEC 61131-3 (Structured Text + Ladder)" disabled />
            </div>
            <div className="md:col-span-2">
              <label className="label" htmlFor="desc">Project description</label>
              <textarea id="desc" className="input min-h-[80px]" maxLength={2000} value={form.description} onChange={(e) => set('description', e.target.value)} />
            </div>
            <div>
              <label className="label" htmlFor="plat">PLC manufacturer / target</label>
              <select id="plat" className="input" value={form.plcPlatform} onChange={(e) => set('plcPlatform', e.target.value)}>
                {(platforms.length ? platforms : [{ id: 'IEC_61131_3', name: 'Generic IEC 61131-3', status: 'implemented' } as PlatformDto]).map((p) => (
                  <option key={p.id} value={p.id} disabled={p.status !== 'implemented'}>
                    {p.name}{p.status !== 'implemented' ? ' — not implemented' : ''}
                  </option>
                ))}
              </select>
              {errors.plcPlatform && <p className="mt-1 text-xs text-err">{errors.plcPlatform}</p>}
              <p className="help">Vendor adapters (Siemens, Rockwell, Mitsubishi, Schneider, Omron) are prepared in the architecture but not implemented, so they cannot be selected.</p>
            </div>
            <div>
              <label className="label" htmlFor="model">PLC model</label>
              <input id="model" className="input" value={form.plcModel} maxLength={60} onChange={(e) => set('plcModel', e.target.value)} placeholder="Optional, informational only" />
            </div>
            <div className="md:col-span-2">
              <span className="label">Input method</span>
              <div className="grid gap-2 sm:grid-cols-3">
                {([
                  ['voice', 'Record voice', Mic],
                  ['upload', 'Upload audio', Upload],
                  ['text', 'Type instruction', Keyboard],
                ] as const).map(([id, label, Icon]) => (
                  <label key={id} className={`flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm ${form.inputMethod === id ? 'border-primary bg-primary-50' : 'border-line hover:bg-panel'}`}>
                    <input type="radio" name="im" className="sr-only" checked={form.inputMethod === id} onChange={() => set('inputMethod', id)} />
                    <Icon className="h-4 w-4 text-primary" /> {label}
                  </label>
                ))}
              </div>
            </div>
          </div>
          {selected && (
            <div className="mt-4 rounded-md border border-line bg-panel p-3 text-xs text-muted">
              <div className="mb-1 flex items-center gap-2 text-ink"><span className="font-medium">{selected.name}</span> <Badge tone={selected.status === 'implemented' ? 'ok' : 'neutral'}>{selected.status}</Badge></div>
              <div>Addressing: {selected.addressing.description} (e.g. {selected.addressing.example})</div>
              <div>Export: {selected.exportFormat}</div>
            </div>
          )}
          {serverError && <Alert tone="err" className="mt-4" title="Project not created">{serverError}</Alert>}
          <div className="mt-5 flex justify-end gap-2">
            <Button onClick={() => nav(-1)}>Cancel</Button>
            <Button variant="primary" type="submit" loading={busy}>Create project</Button>
          </div>
        </Card>
      </form>
    </div>
  );
}
