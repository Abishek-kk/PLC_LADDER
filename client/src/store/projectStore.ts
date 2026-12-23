/**
 * Current project + working copy of the IR.
 *
 * Every edit goes through setIr(): it records undo history, writes a local draft
 * (recovery after an interrupted session) and schedules an autosave to the backend.
 * The backend regenerates code and validation from the saved IR.
 */
import { create } from 'zustand';
import type { PlcProject } from '@plc/core';
import { irHash } from '@plc/core';
import { api, errorMessage } from '../api/client';
import type { ProjectDto } from '../api/types';

const CURRENT_KEY = 'plcvl.currentProject';
const draftKey = (id: string) => `plcvl.draft.${id}`;
const AUTOSAVE_MS = 1200;
const HISTORY_LIMIT = 100;

interface Draft {
  ir: PlcProject;
  savedAt: string;
  baseHash: string | null;
}

interface ProjectState {
  projectId: string | null;
  project: ProjectDto | null;
  ir: PlcProject | null;
  past: PlcProject[];
  future: PlcProject[];
  dirty: boolean;
  saving: boolean;
  saveError: string | null;
  lastSavedAt: string | null;
  loading: boolean;
  loadError: string | null;
  recoveredDraft: Draft | null;

  open(id: string): Promise<void>;
  close(): void;
  refresh(): Promise<void>;
  setProject(p: ProjectDto): void;
  setIr(ir: PlcProject, opts?: { history?: boolean }): void;
  undo(): void;
  redo(): void;
  save(versionLabel?: string): Promise<boolean>;
  restoreDraft(): void;
  discardDraft(): void;
}

let timer: ReturnType<typeof setTimeout> | null = null;

function writeDraft(id: string, ir: PlcProject, baseHash: string | null) {
  try {
    localStorage.setItem(draftKey(id), JSON.stringify({ ir, savedAt: new Date().toISOString(), baseHash } satisfies Draft));
  } catch {
    /* storage full or disabled: autosave still protects the work */
  }
}
function clearDraft(id: string) {
  try {
    localStorage.removeItem(draftKey(id));
  } catch {
    /* ignore */
  }
}

export const useProject = create<ProjectState>((set, get) => ({
  projectId: typeof localStorage !== 'undefined' ? localStorage.getItem(CURRENT_KEY) : null,
  project: null,
  ir: null,
  past: [],
  future: [],
  dirty: false,
  saving: false,
  saveError: null,
  lastSavedAt: null,
  loading: false,
  loadError: null,
  recoveredDraft: null,

  async open(id) {
    if (get().dirty && get().projectId && get().projectId !== id) await get().save();
    set({ loading: true, loadError: null, projectId: id });
    try {
      const p = await api.projects.get(id);
      localStorage.setItem(CURRENT_KEY, id);
      let recovered: Draft | null = null;
      try {
        const raw = localStorage.getItem(draftKey(id));
        if (raw) {
          const d = JSON.parse(raw) as Draft;
          // Offer recovery only if the draft differs from what the server has.
          if (d.ir && (!p.ir || irHash(d.ir) !== irHash(p.ir))) recovered = d;
          else clearDraft(id);
        }
      } catch {
        clearDraft(id);
      }
      set({ project: p, ir: p.ir, past: [], future: [], dirty: false, loading: false, saveError: null, recoveredDraft: recovered, lastSavedAt: p.updatedAt });
    } catch (e) {
      if (localStorage.getItem(CURRENT_KEY) === id) localStorage.removeItem(CURRENT_KEY);
      set({ loading: false, loadError: errorMessage(e), project: null, ir: null, projectId: null });
    }
  },

  close() {
    localStorage.removeItem(CURRENT_KEY);
    set({ projectId: null, project: null, ir: null, past: [], future: [], dirty: false, recoveredDraft: null });
  },

  async refresh() {
    const id = get().projectId;
    if (!id) return;
    const p = await api.projects.get(id);
    set((s) => ({ project: p, ir: s.dirty ? s.ir : p.ir }));
  },

  setProject(p) {
    if (timer) clearTimeout(timer);
    clearDraft(p.id);
    localStorage.setItem(CURRENT_KEY, p.id);
    set({ project: p, projectId: p.id, ir: p.ir, past: [], future: [], dirty: false, saveError: null, recoveredDraft: null, lastSavedAt: p.updatedAt });
  },

  setIr(ir, opts = {}) {
    const s = get();
    if (!s.projectId) return;
    const history = opts.history !== false && s.ir;
    set({
      ir,
      past: history ? [...s.past, s.ir!].slice(-HISTORY_LIMIT) : s.past,
      future: history ? [] : s.future,
      dirty: true,
    });
    writeDraft(s.projectId, ir, s.project?.irHash ?? null);
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void get().save(), AUTOSAVE_MS);
  },

  undo() {
    const s = get();
    if (!s.past.length || !s.ir) return;
    const prev = s.past[s.past.length - 1];
    set({ past: s.past.slice(0, -1), future: [s.ir, ...s.future] });
    get().setIr(prev, { history: false });
  },

  redo() {
    const s = get();
    if (!s.future.length || !s.ir) return;
    const next = s.future[0];
    set({ future: s.future.slice(1), past: [...s.past, s.ir] });
    get().setIr(next, { history: false });
  },

  async save(versionLabel) {
    const s = get();
    if (!s.projectId || !s.project) return false;
    if (!s.dirty && !versionLabel) return true;
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    const sent = s.ir;
    set({ saving: true, saveError: null });
    try {
      const body: Record<string, unknown> = {};
      if (s.dirty) body.ir = sent;
      if (versionLabel) body.versionLabel = versionLabel;
      const p = await api.projects.update(s.projectId, body);
      const stillSame = get().ir === sent;
      set({ project: p, saving: false, lastSavedAt: p.updatedAt, ...(stillSame ? { ir: p.ir, dirty: false } : {}) });
      if (stillSame) clearDraft(s.projectId);
      else timer = setTimeout(() => void get().save(), AUTOSAVE_MS);
      return true;
    } catch (e) {
      set({ saving: false, saveError: errorMessage(e) });
      return false;
    }
  },

  restoreDraft() {
    const d = get().recoveredDraft;
    if (!d) return;
    set({ recoveredDraft: null });
    get().setIr(d.ir);
  },

  discardDraft() {
    const id = get().projectId;
    if (id) clearDraft(id);
    set({ recoveredDraft: null });
  },
}));

// Save pending edits before the page is closed.
if (typeof window !== 'undefined') {
  window.addEventListener('beforeunload', (e) => {
    const s = useProject.getState();
    if (s.dirty) {
      void s.save();
      e.preventDefault();
    }
  });
}
