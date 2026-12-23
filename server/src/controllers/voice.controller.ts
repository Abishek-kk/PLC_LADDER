import type { Request, Response } from 'express';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { z } from 'zod';
import type { Services } from '../services/container';
import { validateAudioFile } from '../utils/audioValidation';
import { assertUuid, safeJoin } from '../utils/fileValidation';
import { HttpError } from '../utils/errorHandler';

const MIME_BY_EXT: Record<string, string> = { wav: 'audio/wav', mp3: 'audio/mpeg', m4a: 'audio/mp4', ogg: 'audio/ogg', webm: 'audio/webm' };

export function voiceController(s: Services) {
  async function store(req: Request, res: Response, source: 'recording' | 'upload') {
    const file = req.file;
    if (!file) throw new HttpError(400, 'NO_FILE', 'No audio file was received (form field "audio").');
    const projectId = req.body?.projectId ? assertUuid(req.body.projectId, 'project id') : null;
    try {
      if (projectId && !s.db.prepare('SELECT 1 FROM projects WHERE id = ?').get(projectId)) throw new HttpError(404, 'PROJECT_NOT_FOUND', 'Project not found');
      const originalName = path.basename(String(file.originalname || (source === 'recording' ? 'recording.webm' : 'audio'))).replace(/[^\w .()-]+/g, '_').slice(0, 200);
      const ext = validateAudioFile(file.path, originalName, file.mimetype || '');
      // FFprobe decodes the container: rejects corrupted files before anything is stored.
      const probe = await s.speech.audio.probe(file.path);
      if (!probe.hasAudio) throw new HttpError(422, 'NO_AUDIO_STREAM', 'The file does not contain an audio stream.');
      if (probe.durationSec !== null && probe.durationSec < 0.3) throw new HttpError(422, 'EMPTY_AUDIO', 'The recording is empty or too short (under 0.3 s).');
      const id = crypto.randomUUID();
      const storedName = `${id}.${ext}`;
      fs.renameSync(file.path, safeJoin(s.dirs.audio, storedName));
      s.db
        .prepare('INSERT INTO audio_files (id, project_id, source, original_name, stored_name, mime, size_bytes, duration_sec, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)')
        .run(id, projectId, source, originalName, storedName, MIME_BY_EXT[ext], file.size, probe.durationSec, new Date().toISOString());
      if (projectId) {
        s.db.prepare('UPDATE projects SET audio_file_path = ?, input_method = ?, updated_at = ? WHERE id = ?').run(id, source === 'recording' ? 'voice' : 'upload', new Date().toISOString(), projectId);
        s.projects.logActivity(projectId, `audio.${source}`, source === 'recording' ? `Voice recording stored (${probe.durationSec?.toFixed(1) ?? '?'} s)` : `Audio file "${originalName}" uploaded`);
      }
      res.status(201).json({ id, source, originalName, mime: MIME_BY_EXT[ext], sizeBytes: file.size, durationSec: probe.durationSec, codec: probe.codec, url: `/api/voice/${id}/audio` });
    } finally {
      if (fs.existsSync(file.path)) fs.rmSync(file.path, { force: true });
    }
  }

  return {
    recording: (req: Request, res: Response) => store(req, res, 'recording'),
    upload: (req: Request, res: Response) => store(req, res, 'upload'),

    async transcribe(req: Request, res: Response) {
      const body = z.object({ audioId: z.string().uuid(), projectId: z.string().uuid().nullable().optional() }).parse(req.body);
      const id = await s.speech.startTranscription(body.audioId, body.projectId ?? null);
      res.status(202).json({ id, status: 'processing' });
    },

    getTranscription(req: Request, res: Response) {
      res.json(s.speech.getTranscription(assertUuid(req.params.id, 'transcription id')));
    },

    audio(req: Request, res: Response) {
      const id = assertUuid(req.params.id, 'audio id');
      const row = s.db.prepare('SELECT stored_name, mime, original_name, size_bytes, duration_sec, source, created_at FROM audio_files WHERE id = ?').get(id) as
        | { stored_name: string; mime: string; original_name: string; size_bytes: number; duration_sec: number | null; source: string; created_at: string }
        | undefined;
      if (!row) throw new HttpError(404, 'AUDIO_NOT_FOUND', 'Audio file not found');
      if (req.query.meta !== undefined) {
        res.json({ id, originalName: row.original_name, mime: row.mime, sizeBytes: row.size_bytes, durationSec: row.duration_sec, source: row.source, createdAt: row.created_at, url: `/api/voice/${id}/audio` });
        return;
      }
      res.type(row.mime);
      res.sendFile(safeJoin(s.dirs.audio, row.stored_name), { headers: { 'Cache-Control': 'private, max-age=3600' } });
    },

    remove(req: Request, res: Response) {
      const id = assertUuid(req.params.id, 'audio id');
      const row = s.db.prepare('SELECT stored_name, project_id FROM audio_files WHERE id = ?').get(id) as { stored_name: string; project_id: string | null } | undefined;
      if (!row) throw new HttpError(404, 'AUDIO_NOT_FOUND', 'Audio file not found');
      s.db.prepare('DELETE FROM audio_files WHERE id = ?').run(id);
      if (row.project_id) s.db.prepare('UPDATE projects SET audio_file_path = NULL WHERE id = ? AND audio_file_path = ?').run(row.project_id, id);
      fs.rmSync(safeJoin(s.dirs.audio, row.stored_name), { force: true });
      res.status(204).end();
    },
  };
}
