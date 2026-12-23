import path from 'node:path';
import { HttpError } from './errorHandler';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function assertUuid(id: unknown, what = 'id'): string {
  if (typeof id !== 'string' || !UUID_RE.test(id)) throw new HttpError(400, 'INVALID_ID', `Invalid ${what}`);
  return id.toLowerCase();
}

/** Resolve `name` inside `baseDir`, refusing anything that escapes it (path traversal protection). */
export function safeJoin(baseDir: string, name: string): string {
  if (!/^[A-Za-z0-9._-]+$/.test(name) || name.includes('..')) throw new HttpError(400, 'INVALID_FILENAME', 'Invalid file name');
  const base = path.resolve(baseDir);
  const full = path.resolve(base, name);
  if (full !== base && !full.startsWith(base + path.sep)) throw new HttpError(400, 'INVALID_FILENAME', 'Invalid file name');
  return full;
}

/** Filename for Content-Disposition: ASCII, no separators. */
export function downloadName(base: string, ext: string): string {
  const clean = base.replace(/[^A-Za-z0-9 _-]+/g, '').trim().replace(/\s+/g, '_').slice(0, 60) || 'project';
  return `${clean}.${ext}`;
}
