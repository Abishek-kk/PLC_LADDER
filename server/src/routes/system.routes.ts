import { Router } from 'express';
import type { Services } from '../services/container';
import { systemController } from '../controllers/system.controller';
import { projectController } from '../controllers/project.controller';
import { asyncHandler as h } from '../utils/errorHandler';

export function systemRoutes(s: Services) {
  const c = systemController(s);
  const p = projectController(s);
  const r = Router();
  r.get('/health', h(c.health));
  r.get('/system/status', h(c.status));
  r.post('/system/backup', h(c.backup));
  r.get('/system/backups', h(c.listBackups));
  r.get('/speech/status', h(c.speechStatus));
  r.post('/speech/verify', h(c.speechVerify));
  r.get('/dashboard/stats', h(p.stats));
  return r;
}
