import { Router } from 'express';
import multer from 'multer';
import type { Services } from '../services/container';
import { voiceController } from '../controllers/voice.controller';
import { asyncHandler as h } from '../utils/errorHandler';

export function voiceRoutes(s: Services) {
  const c = voiceController(s);
  // Files land in a restricted temp folder under random names; they are validated, then moved.
  const upload = multer({ dest: s.dirs.uploadsTmp, limits: { fileSize: s.config.maxUploadBytes, files: 1, fields: 5 } });
  const r = Router();
  r.post('/recordings', upload.single('audio'), h(c.recording));
  r.post('/upload', upload.single('audio'), h(c.upload));
  r.post('/transcribe', h(c.transcribe));
  r.get('/transcription/:id', h(c.getTranscription));
  r.get('/:id/audio', h(c.audio));
  r.delete('/:id', h(c.remove));
  return r;
}
