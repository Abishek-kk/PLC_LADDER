export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

export function formatDuration(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec)) return '—';
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, '0')}`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  return d.toLocaleString(undefined, { year: 'numeric', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

export function timeAgo(iso: string): string {
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 60) return 'just now';
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
  return formatDate(iso);
}

export const STATUS_LABEL: Record<string, string> = {
  draft: 'Draft',
  transcribed: 'Transcribed',
  logic_generated: 'Logic generated',
  validated: 'Validated',
  has_errors: 'Has errors',
};

export const PLATFORM_LABEL: Record<string, string> = {
  IEC_61131_3: 'Generic IEC 61131-3',
  SIEMENS: 'Siemens',
  ROCKWELL: 'Rockwell / Allen-Bradley',
  MITSUBISHI: 'Mitsubishi',
  SCHNEIDER: 'Schneider Electric',
  OMRON: 'Omron',
};
