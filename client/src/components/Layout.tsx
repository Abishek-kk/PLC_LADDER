import { useEffect, useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  LayoutDashboard, FilePlus2, Mic, ListChecks, Boxes, Workflow, FileCode2, ShieldCheck, Cable, FolderOpen, BookOpen, Settings, Check, Loader2, AlertCircle, X,
} from 'lucide-react';
import { useSystem } from '../store/systemStore';
import { useProject } from '../store/projectStore';
import { Button, Dot, Toasts } from './ui';
import { timeAgo } from '../lib/format';

export const NAV = [
  { to: '/', label: 'Dashboard', Icon: LayoutDashboard },
  { to: '/new', label: 'New Project', Icon: FilePlus2 },
  { to: '/voice', label: 'Voice Input', Icon: Mic },
  { to: '/analysis', label: 'Instruction Analysis', Icon: ListChecks },
  { to: '/logic', label: 'PLC Logic Builder', Icon: Boxes },
  { to: '/ladder', label: 'Ladder Editor', Icon: Workflow },
  { to: '/code', label: 'PLC Code Editor', Icon: FileCode2 },
  { to: '/validator', label: 'Logic Validator', Icon: ShieldCheck },
  { to: '/io', label: 'I/O Configuration', Icon: Cable },
  { to: '/projects', label: 'My Projects', Icon: FolderOpen },
  { to: '/docs', label: 'Documentation', Icon: BookOpen },
  { to: '/settings', label: 'Settings', Icon: Settings },
];

function SystemIndicator() {
  const { status, reachable } = useSystem();
  const [open, setOpen] = useState(false);
  const backend = reachable && !!status?.backend.available;
  const db = backend && !!status?.database.available;
  const speech = backend && !!status?.speech.available;
  const allOk = backend && db && speech;
  return (
    <div className="relative">
      <button
        className="flex items-center gap-2 rounded-md border border-line bg-white px-2.5 py-1.5 text-xs hover:bg-panel"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        data-testid="system-indicator"
      >
        <span className="flex items-center gap-1"><Dot ok={backend} /> Backend</span>
        <span className="flex items-center gap-1"><Dot ok={db} /> Database</span>
        <span className="flex items-center gap-1"><Dot ok={speech} warn={backend && !speech} /> Speech</span>
      </button>
      {open && (
        <div className="absolute right-0 z-40 mt-1 w-80 rounded-md border border-line bg-white p-3 text-xs shadow-pop">
          <div className="mb-2 font-medium">{allOk ? 'All local services available' : 'Some local services need attention'}</div>
          <ul className="space-y-1.5">
            <li className="flex justify-between"><span>Backend (127.0.0.1)</span><span>{backend ? 'Connected' : 'Not reachable'}</span></li>
            <li className="flex justify-between"><span>Database ({status?.database.engine ?? 'SQLite'})</span><span>{db ? 'Available' : 'Unavailable'}</span></li>
            <li className="flex justify-between"><span>Speech engine ({status?.speech.engine ?? 'Vosk'})</span><span>{speech ? 'Ready' : 'Not ready'}</span></li>
            <li className="flex justify-between"><span>Speech model</span><span className="truncate pl-2">{status?.speech.modelAvailable ? status.speech.modelName : 'Missing'}</span></li>
            <li className="flex justify-between"><span>Storage</span><span>{status?.storage.available ? 'Available' : backend ? 'Unavailable' : '—'}</span></li>
            <li className="flex justify-between"><span>External services</span><span>None used</span></li>
          </ul>
          {backend && !speech && status?.speech.problems.length ? (
            <div className="mt-2 rounded border border-warn/30 bg-warn/5 p-2 text-ink">{status.speech.problems[0]} See Settings for setup instructions.</div>
          ) : null}
          {!backend && <div className="mt-2 rounded border border-err/30 bg-err/5 p-2">Start the backend with <code>npm run dev</code>.</div>}
        </div>
      )}
    </div>
  );
}

function SaveState() {
  const { project, dirty, saving, saveError, lastSavedAt, save } = useProject();
  if (!project) return null;
  return (
    <div className="flex items-center gap-1.5 text-xs text-muted" data-testid="save-state">
      {saving ? (
        <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Saving…</>
      ) : saveError ? (
        <><AlertCircle className="h-3.5 w-3.5 text-err" /> <span className="text-err">Not saved</span> <button className="text-primary underline" onClick={() => void save()}>Retry</button></>
      ) : dirty ? (
        <>Unsaved changes</>
      ) : (
        <><Check className="h-3.5 w-3.5 text-ok" /> Saved {lastSavedAt ? timeAgo(lastSavedAt) : ''}</>
      )}
    </div>
  );
}

function DraftBanner() {
  const { recoveredDraft, restoreDraft, discardDraft } = useProject();
  if (!recoveredDraft) return null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-warn/30 bg-warn/5 px-6 py-2 text-sm">
      <span>Unsaved edits from an interrupted session were found (saved locally {timeAgo(recoveredDraft.savedAt)}).</span>
      <div className="flex gap-2">
        <Button size="sm" variant="primary" onClick={restoreDraft}>Restore edits</Button>
        <Button size="sm" onClick={discardDraft} icon={<X className="h-3.5 w-3.5" />}>Discard</Button>
      </div>
    </div>
  );
}

export function Layout() {
  const start = useSystem((s) => s.start);
  const { project, projectId, open } = useProject();
  const loc = useLocation();
  const wide = loc.pathname.startsWith('/ladder');

  useEffect(() => start(), [start]);
  useEffect(() => {
    if (projectId && !project) void open(projectId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="flex h-full">
      <aside className="flex w-56 shrink-0 flex-col border-r border-line bg-panel">
        <div className="flex h-14 items-center gap-2 border-b border-line px-4">
          <img src="/favicon.svg" alt="" className="h-6 w-6" />
          <div className="leading-tight">
            <div className="text-sm font-semibold">PLC VoiceLogic</div>
            <div className="text-[10.5px] text-muted">Offline voice-to-ladder</div>
          </div>
        </div>
        <nav className="flex-1 overflow-y-auto p-2" aria-label="Main">
          {NAV.map(({ to, label, Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === '/'}
              className={({ isActive }) =>
                `mb-0.5 flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-sm ${isActive ? 'bg-white font-medium text-primary shadow-card ring-1 ring-line' : 'text-ink/80 hover:bg-white hover:text-ink'}`
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-line p-3 text-[11px] leading-snug text-muted">
          Runs locally. No cloud or generative AI services. Not a safety-rated tool.
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-line bg-white px-6">
          <div className="min-w-0">
            {project ? (
              <div className="flex items-baseline gap-2 truncate">
                <span className="text-xs text-muted">Project</span>
                <span className="truncate text-sm font-medium" data-testid="current-project">{project.projectName}</span>
                {project.machineName && <span className="truncate text-xs text-muted">· {project.machineName}</span>}
              </div>
            ) : (
              <span className="text-sm text-muted">No project open</span>
            )}
          </div>
          <div className="flex items-center gap-4">
            <SaveState />
            <SystemIndicator />
          </div>
        </header>
        <DraftBanner />
        <main className={`min-h-0 flex-1 overflow-auto ${wide ? '' : 'px-6 py-5'}`}>
          <Outlet />
        </main>
      </div>
      <Toasts />
    </div>
  );
}
