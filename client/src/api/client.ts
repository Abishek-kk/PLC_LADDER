/** Typed client for the local backend (same origin; Vite proxies /api in development). */
import type { PlcProject, ValidationResult, InstructionDef, Issue, Decision } from '@plc/core';
import type {
  AnalysisSummary,
  AudioDto,
  DashboardStats,
  PlatformDto,
  ProjectDto,
  ProjectListItem,
  SpeechStatus,
  SystemStatus,
  TranscriptionDto,
  VersionItem,
} from './types';

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
    public body?: unknown,
  ) {
    super(message);
  }
}

async function request<T>(method: string, url: string, body?: unknown, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, {
      method,
      headers: body instanceof FormData || body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body instanceof FormData ? body : body === undefined ? undefined : JSON.stringify(body),
      ...init,
    });
  } catch {
    throw new ApiError(0, 'BACKEND_UNREACHABLE', 'The local backend is not reachable. Start it with "npm run dev" or "npm start".');
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let json: unknown = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    /* non-JSON */
  }
  if (!res.ok) {
    const err = (json as { error?: { code?: string; message?: string; details?: unknown } } | null)?.error;
    throw new ApiError(res.status, err?.code ?? 'HTTP_' + res.status, err?.message ?? `Request failed (${res.status})`, err?.details, json);
  }
  return json as T;
}

const get = <T>(url: string) => request<T>('GET', url);
const post = <T>(url: string, body?: unknown) => request<T>('POST', url, body ?? {});
const put = <T>(url: string, body: unknown) => request<T>('PUT', url, body);
const del = <T>(url: string) => request<T>('DELETE', url);

export type ExportKind = 'st' | 'svg' | 'png' | 'pdf' | 'report' | 'json' | 'csv';

export const api = {
  health: () => get<{ status: string; version: string }>('/api/health'),
  systemStatus: () => get<SystemStatus>('/api/system/status'),
  speechStatus: (refresh = false) => get<SpeechStatus>(`/api/speech/status${refresh ? '?refresh' : ''}`),
  speechVerify: () => post<SpeechStatus>('/api/speech/verify'),
  backup: () => post<{ name: string; sizeBytes: number; location: string }>('/api/system/backup'),
  backups: () => get<Array<{ name: string; sizeBytes: number }>>('/api/system/backups'),
  stats: () => get<DashboardStats>('/api/dashboard/stats'),

  projects: {
    list: (q: { q?: string; status?: string; platform?: string; sort?: string } = {}) => {
      const p = new URLSearchParams(Object.entries(q).filter(([, v]) => v) as Array<[string, string]>);
      return get<ProjectListItem[]>(`/api/projects${p.toString() ? '?' + p : ''}`);
    },
    create: (body: Record<string, unknown>) => post<ProjectDto>('/api/projects', body),
    get: (id: string) => get<ProjectDto>(`/api/projects/${id}`),
    update: (id: string, body: Record<string, unknown>) => put<ProjectDto>(`/api/projects/${id}`, body),
    remove: (id: string) => del<void>(`/api/projects/${id}`),
    duplicate: (id: string, projectName?: string) => post<ProjectDto>(`/api/projects/${id}/duplicate`, { projectName }),
    versions: (id: string) => get<VersionItem[]>(`/api/projects/${id}/versions`),
    version: (id: string, v: number) => get<ProjectDto>(`/api/projects/${id}/versions/${v}`),
    restore: (id: string, v: number) => post<ProjectDto>(`/api/projects/${id}/versions/${v}/restore`),
  },

  voice: {
    upload(file: Blob, filename: string, source: 'recording' | 'upload', projectId?: string) {
      const fd = new FormData();
      fd.append('audio', file, filename);
      if (projectId) fd.append('projectId', projectId);
      return request<AudioDto>('POST', source === 'recording' ? '/api/voice/recordings' : '/api/voice/upload', fd);
    },
    transcribe: (audioId: string, projectId?: string) => post<{ id: string; status: string }>('/api/voice/transcribe', { audioId, projectId }),
    transcription: (id: string) => get<TranscriptionDto>(`/api/voice/transcription/${id}`),
    audioMeta: (id: string) => get<AudioDto & { createdAt: string }>(`/api/voice/${id}/audio?meta`),
    remove: (id: string) => del<void>(`/api/voice/${id}`),
  },

  instructions: {
    analyze: (text: string) => post<AnalysisSummary>('/api/instructions/analyze', { text }),
    confirm: (body: { projectId: string; text: string; normalized: string; tagOverrides: Record<string, string>; acceptedAssumptions: string[] }) =>
      post<{ project: ProjectDto; issues: Issue[]; decisions: Decision[] }>('/api/instructions/confirm', body),
  },

  plc: {
    platforms: () => get<PlatformDto[]>('/api/plc/platforms'),
    instructions: () =>
      get<{
        instructions: InstructionDef[];
        summary: Record<string, { implemented: number; planned: number }>;
        keywords: { inputs: Array<{ phrase: string; deviceType: string }>; outputs: Array<{ phrase: string; deviceType: string }>; onVerbs: string[]; offVerbs: string[]; conditionMarkers: string[]; unsupported: Array<{ feature: string; explanation: string }> };
        grammar: Array<{ pattern: string; example: string }>;
      }>('/api/plc/instructions'),
    validate: (ir: PlcProject, opts: { stCode?: string; stManual?: boolean; requireFaultHandling?: boolean } = {}) => post<ValidationResult>('/api/plc/validate', { ir, ...opts }),
    compile: (ir: PlcProject, target?: string) => post<{ adapter: string; files: Array<{ filename: string; mime: string; content: string }> }>('/api/plc/compile', { ir, target }),
  },

  /** POST an export request and save the returned file. */
  async download(kind: ExportKind, body: { projectId?: string; ir?: PlcProject }): Promise<string> {
    let res: Response;
    try {
      res = await fetch(`/api/export/${kind}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    } catch {
      throw new ApiError(0, 'BACKEND_UNREACHABLE', 'The local backend is not reachable.');
    }
    if (!res.ok) {
      const json = await res.json().catch(() => null);
      throw new ApiError(res.status, json?.error?.code ?? 'EXPORT_FAILED', json?.error?.message ?? 'Export failed');
    }
    const blob = await res.blob();
    const cd = res.headers.get('Content-Disposition') ?? '';
    const name = cd.match(/filename="([^"]+)"/)?.[1] ?? `export.${kind}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    return name;
  },
};

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return 'Unexpected error';
}
