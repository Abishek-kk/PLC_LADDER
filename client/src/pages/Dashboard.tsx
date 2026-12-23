import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { FilePlus2, FolderOpen, Keyboard, Mic, Upload, ArrowRight } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { DashboardStats } from '../api/types';
import { useSystem } from '../store/systemStore';
import { useProject } from '../store/projectStore';
import { Alert, Badge, Button, Card, Dot, Empty, PageHeader, Spinner, Stat } from '../components/ui';
import { PLATFORM_LABEL, STATUS_LABEL, timeAgo } from '../lib/format';

export function statusTone(s: string) {
  return s === 'validated' ? 'ok' : s === 'has_errors' ? 'err' : s === 'logic_generated' ? 'blue' : 'neutral';
}

export default function Dashboard() {
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { status, reachable } = useSystem();
  const { project, open } = useProject();
  const nav = useNavigate();

  useEffect(() => {
    api.stats().then(setStats).catch((e) => setError(errorMessage(e)));
  }, []);

  const quick = (path: string, tab?: string) => {
    if (!project) nav(`/new?then=${encodeURIComponent(path + (tab ? `?tab=${tab}` : ''))}`);
    else nav(path + (tab ? `?tab=${tab}` : ''));
  };

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Dashboard"
        description="Describe how a machine should operate by voice or text. Confirmed instructions are converted by deterministic rules into one validated logic model, from which the ladder diagram and IEC 61131-3 Structured Text are generated."
        actions={<Link to="/new"><Button variant="primary" icon={<FilePlus2 className="h-4 w-4" />}>Create new project</Button></Link>}
      />

      {error && <Alert tone="err" title="Statistics unavailable" className="mb-4">{error}</Alert>}

      <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-5" data-testid="stats">
        <Stat label="Total projects" value={stats?.totalProjects ?? '—'} />
        <Stat label="Ladder diagrams" value={stats?.ladderDiagrams ?? '—'} hint="Projects with generated logic" />
        <Stat label="PLC programs" value={stats?.plcPrograms ?? '—'} hint="Structured Text generated" />
        <Stat label="Transcriptions" value={stats?.transcriptions ?? '—'} hint="Completed, local Vosk" />
        <Stat label="Validated" value={stats?.validatedProjects ?? '—'} hint="No validation errors" />
      </div>

      <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-4">
        {[
          { label: 'Record voice', Icon: Mic, go: () => quick('/voice', 'record') },
          { label: 'Upload audio', Icon: Upload, go: () => quick('/voice', 'upload') },
          { label: 'Enter instruction', Icon: Keyboard, go: () => quick('/voice', 'text') },
          { label: 'Open existing project', Icon: FolderOpen, go: () => nav('/projects') },
        ].map(({ label, Icon, go }) => (
          <button key={label} onClick={go} className="flex items-center gap-3 rounded-lg border border-line bg-white px-4 py-3 text-left text-sm shadow-card hover:border-primary/40 hover:bg-primary-50/40">
            <Icon className="h-5 w-5 text-primary" />
            <span className="font-medium">{label}</span>
          </button>
        ))}
      </div>

      <div className="grid gap-5 lg:grid-cols-3">
        <Card title="Recent projects" className="lg:col-span-2" bodyClass="" actions={<Link to="/projects" className="text-xs text-primary hover:underline">All projects</Link>}>
          {!stats ? (
            <div className="p-4"><Spinner /></div>
          ) : stats.recentProjects.length === 0 ? (
            <div className="p-4"><Empty title="No projects yet" action={<Link to="/new"><Button variant="primary">Create the first project</Button></Link>} /></div>
          ) : (
            <table className="w-full border-collapse">
              <thead><tr><th className="th">Project</th><th className="th">Platform</th><th className="th">Status</th><th className="th">Rungs</th><th className="th">Updated</th><th className="th" /></tr></thead>
              <tbody>
                {stats.recentProjects.map((p) => (
                  <tr key={p.id} className="hover:bg-panel/60">
                    <td className="td"><div className="font-medium">{p.projectName}</div><div className="text-xs text-muted">{p.machineName}</div></td>
                    <td className="td text-xs">{PLATFORM_LABEL[p.plcPlatform] ?? p.plcPlatform}</td>
                    <td className="td"><Badge tone={statusTone(p.status)}>{STATUS_LABEL[p.status] ?? p.status}</Badge></td>
                    <td className="td tabular-nums">{p.rungCount}</td>
                    <td className="td text-xs text-muted">{timeAgo(p.updatedAt)}</td>
                    <td className="td text-right">
                      <Button size="sm" onClick={async () => { await open(p.id); nav('/ladder'); }} icon={<ArrowRight className="h-3.5 w-3.5" />}>Open</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <div className="space-y-5">
          <Card title="Local system status" actions={<Link to="/settings" className="text-xs text-primary hover:underline">Details</Link>}>
            <ul className="space-y-2 text-sm" data-testid="local-status">
              <li className="flex items-center justify-between"><span className="flex items-center gap-2"><Dot ok={reachable && !!status} /> Backend</span><span className="text-xs text-muted">{reachable && status ? `v${status.application.version}` : 'Not reachable'}</span></li>
              <li className="flex items-center justify-between"><span className="flex items-center gap-2"><Dot ok={!!status?.database.available} /> Database</span><span className="text-xs text-muted">{status?.database.engine ?? '—'}</span></li>
              <li className="flex items-center justify-between"><span className="flex items-center gap-2"><Dot ok={!!status?.speech.available} warn={!!status && !status.speech.available} /> Speech engine</span><span className="text-xs text-muted">{status?.speech.available ? 'Vosk ready' : 'Not ready'}</span></li>
              <li className="flex items-center justify-between"><span className="flex items-center gap-2"><Dot ok={!!status?.speech.modelAvailable} warn={!!status && !status.speech.modelAvailable} /> Speech model</span><span className="max-w-[150px] truncate text-xs text-muted">{status?.speech.modelAvailable ? status.speech.modelName : 'Missing'}</span></li>
              <li className="flex items-center justify-between"><span className="flex items-center gap-2"><Dot ok={!!status?.storage.available} /> Local storage</span><span className="text-xs text-muted">{status?.storage.available ? 'Available' : '—'}</span></li>
            </ul>
            <p className="mt-3 text-xs text-muted">All processing runs on this computer. No external network requests are made during normal operation.</p>
          </Card>

          <Card title="Recent activity" bodyClass="">
            {!stats ? (
              <div className="p-4"><Spinner /></div>
            ) : stats.recentActivity.length === 0 ? (
              <p className="p-4 text-sm text-muted">No activity recorded yet.</p>
            ) : (
              <ul className="max-h-80 overflow-auto">
                {stats.recentActivity.map((a) => (
                  <li key={a.id} className="border-b border-line px-4 py-2 text-sm last:border-0">
                    <div>{a.message}</div>
                    <div className="text-xs text-muted">{a.projectName ? `${a.projectName} · ` : ''}{timeAgo(a.createdAt)}</div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
