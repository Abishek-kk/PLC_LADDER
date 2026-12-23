import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Copy, FilePlus2, History, PencilLine, Search, Trash2, FolderOpen, RotateCcw } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { ProjectListItem, VersionItem } from '../api/types';
import { useProject } from '../store/projectStore';
import { Alert, Badge, Button, Card, Empty, Modal, PageHeader, Spinner, toast } from '../components/ui';
import { formatDate, PLATFORM_LABEL, STATUS_LABEL, timeAgo } from '../lib/format';
import { statusTone } from './Dashboard';

export default function Projects() {
  const nav = useNavigate();
  const { open, projectId, close, setProject } = useProject();
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const [sort, setSort] = useState('updated');
  const [items, setItems] = useState<ProjectListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<ProjectListItem | null>(null);
  const [newName, setNewName] = useState('');
  const [deleting, setDeleting] = useState<ProjectListItem | null>(null);
  const [history, setHistory] = useState<ProjectListItem | null>(null);

  async function load() {
    try {
      setItems(await api.projects.list({ q, status, sort }));
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }
  useEffect(() => {
    const t = setTimeout(load, 200);
    return () => clearTimeout(t);
  }, [q, status, sort]); // eslint-disable-line react-hooks/exhaustive-deps

  async function doOpen(id: string) {
    await open(id);
    nav('/ladder');
  }
  async function rename() {
    if (!renaming || !newName.trim()) return;
    try {
      const p = await api.projects.update(renaming.id, { projectName: newName.trim() });
      if (projectId === p.id) setProject(p);
      setRenaming(null);
      toast.ok('Project renamed');
      void load();
    } catch (e) {
      toast.err(errorMessage(e));
    }
  }
  async function duplicate(p: ProjectListItem) {
    try {
      const c = await api.projects.duplicate(p.id);
      toast.ok(`Created "${c.projectName}"`);
      void load();
    } catch (e) {
      toast.err(errorMessage(e));
    }
  }
  async function remove() {
    if (!deleting) return;
    try {
      await api.projects.remove(deleting.id);
      if (projectId === deleting.id) close();
      setDeleting(null);
      toast.ok('Project deleted');
      void load();
    } catch (e) {
      toast.err(errorMessage(e));
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="My Projects" description="All projects are stored in the local SQLite database with their version history." actions={<Link to="/new"><Button variant="primary" icon={<FilePlus2 className="h-4 w-4" />}>New project</Button></Link>} />
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative w-72">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
          <input className="input pl-8" placeholder="Search name, machine, description" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search projects" />
        </div>
        <select className="input w-44" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Filter by status">
          <option value="">All statuses</option>
          {Object.entries(STATUS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select className="input w-44" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort">
          <option value="updated">Last modified</option>
          <option value="created">Created</option>
          <option value="name">Name</option>
        </select>
      </div>
      {error && <Alert tone="err" className="mb-3">{error}</Alert>}
      {!items ? (
        <Spinner />
      ) : items.length === 0 ? (
        <Empty icon={<FolderOpen className="h-6 w-6" />} title={q || status ? 'No matching projects' : 'No projects yet'} action={<Link to="/new"><Button variant="primary">Create a project</Button></Link>} />
      ) : (
        <Card bodyClass="overflow-x-auto">
          <table className="w-full min-w-[900px] border-collapse" data-testid="projects-table">
            <thead><tr><th className="th">Project</th><th className="th">Platform</th><th className="th">Status</th><th className="th">Rungs</th><th className="th">Tags</th><th className="th">Validation</th><th className="th">Modified</th><th className="th" /></tr></thead>
            <tbody>
              {items.map((p) => (
                <tr key={p.id} className={projectId === p.id ? 'bg-primary-50/40' : 'hover:bg-panel/60'}>
                  <td className="td">
                    <button className="text-left font-medium hover:text-primary" onClick={() => void doOpen(p.id)}>{p.projectName}</button>
                    <div className="text-xs text-muted">{p.machineName || '—'}{projectId === p.id && ' · open'}</div>
                  </td>
                  <td className="td text-xs">{PLATFORM_LABEL[p.plcPlatform] ?? p.plcPlatform}</td>
                  <td className="td"><Badge tone={statusTone(p.status)}>{STATUS_LABEL[p.status] ?? p.status}</Badge></td>
                  <td className="td tabular-nums">{p.rungCount}</td>
                  <td className="td tabular-nums">{p.tagCount}</td>
                  <td className="td text-xs">{p.errors ? <span className="text-err">{p.errors} errors</span> : null}{p.errors && p.warnings ? ', ' : ''}{p.warnings ? <span className="text-warn">{p.warnings} warnings</span> : null}{!p.errors && !p.warnings ? '—' : ''}</td>
                  <td className="td text-xs text-muted" title={formatDate(p.updatedAt)}>{timeAgo(p.updatedAt)}</td>
                  <td className="td whitespace-nowrap text-right">
                    <Button size="sm" variant="primary" onClick={() => void doOpen(p.id)}>Open</Button>{' '}
                    <button className="rounded p-1 text-muted hover:bg-panel hover:text-ink" title="Rename" aria-label={`Rename ${p.projectName}`} onClick={() => { setRenaming(p); setNewName(p.projectName); }}><PencilLine className="h-4 w-4" /></button>
                    <button className="rounded p-1 text-muted hover:bg-panel hover:text-ink" title="Duplicate" aria-label={`Duplicate ${p.projectName}`} onClick={() => void duplicate(p)}><Copy className="h-4 w-4" /></button>
                    <button className="rounded p-1 text-muted hover:bg-panel hover:text-ink" title="Version history" aria-label={`History of ${p.projectName}`} onClick={() => setHistory(p)}><History className="h-4 w-4" /></button>
                    <button className="rounded p-1 text-muted hover:bg-err/10 hover:text-err" title="Delete" aria-label={`Delete ${p.projectName}`} onClick={() => setDeleting(p)}><Trash2 className="h-4 w-4" /></button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      <Modal open={!!renaming} title="Rename project" onClose={() => setRenaming(null)} footer={<><Button onClick={() => setRenaming(null)}>Cancel</Button><Button variant="primary" disabled={!newName.trim()} onClick={rename}>Rename</Button></>}>
        <label className="label" htmlFor="pnr">Project name</label>
        <input id="pnr" className="input" maxLength={120} value={newName} onChange={(e) => setNewName(e.target.value)} autoFocus onKeyDown={(e) => e.key === 'Enter' && void rename()} />
      </Modal>
      <Modal open={!!deleting} title="Delete project?" onClose={() => setDeleting(null)} footer={<><Button onClick={() => setDeleting(null)}>Cancel</Button><Button variant="danger" onClick={remove} data-testid="confirm-delete">Delete permanently</Button></>}>
        <p className="text-sm">“{deleting?.projectName}”, its version history, validation results and stored audio files will be deleted from this computer. This cannot be undone. Database backups (Settings) are not affected.</p>
      </Modal>
      <HistoryModal project={history} onClose={() => setHistory(null)} onRestored={async (id) => { if (projectId === id) await open(id); void load(); }} />
    </div>
  );
}

function HistoryModal({ project, onClose, onRestored }: { project: ProjectListItem | null; onClose: () => void; onRestored: (id: string) => void }) {
  const [versions, setVersions] = useState<VersionItem[] | null>(null);
  const [confirm, setConfirm] = useState<VersionItem | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setVersions(null);
    setConfirm(null);
    if (project) api.projects.versions(project.id).then(setVersions).catch((e) => toast.err(errorMessage(e)));
  }, [project]);
  async function restore(v: VersionItem) {
    if (!project) return;
    setBusy(true);
    try {
      await api.projects.restore(project.id, v.versionNumber);
      toast.ok(`Restored version ${v.versionNumber}`);
      setConfirm(null);
      onRestored(project.id);
      setVersions(await api.projects.versions(project.id));
    } catch (e) {
      toast.err(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal open={!!project} wide title={`Version history — ${project?.projectName ?? ''}`} onClose={onClose}>
      {!versions ? <Spinner /> : (
        <table className="w-full border-collapse">
          <thead><tr><th className="th w-16">Version</th><th className="th">Label</th><th className="th">Rungs</th><th className="th">Tags</th><th className="th">Code</th><th className="th">Saved</th><th className="th" /></tr></thead>
          <tbody>
            {versions.map((v, i) => (
              <tr key={v.versionNumber}>
                <td className="td tabular-nums">v{v.versionNumber}</td>
                <td className="td">{v.label}{i === 0 && <span className="ml-2"><Badge tone="blue">Latest</Badge></span>}</td>
                <td className="td tabular-nums">{v.rungCount}</td>
                <td className="td tabular-nums">{v.tagCount}</td>
                <td className="td text-xs">{v.hasCode ? (v.stManual ? <Badge tone="warn">Manual</Badge> : 'Generated') : '—'}</td>
                <td className="td text-xs text-muted">{formatDate(v.createdAt)}</td>
                <td className="td text-right">
                  {confirm?.versionNumber === v.versionNumber ? (
                    <span className="flex justify-end gap-1"><Button size="sm" onClick={() => setConfirm(null)}>Cancel</Button><Button size="sm" variant="primary" loading={busy} onClick={() => void restore(v)}>Confirm restore</Button></span>
                  ) : (
                    <Button size="sm" onClick={() => setConfirm(v)} icon={<RotateCcw className="h-3.5 w-3.5" />}>Restore</Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="mt-3 text-xs text-muted">Restoring creates a new version with the restored content; no history is lost.</p>
    </Modal>
  );
}
