import { Router } from 'express';
import type { Services } from '../services/container';
import { projectController } from '../controllers/project.controller';
import { asyncHandler as h } from '../utils/errorHandler';

export function projectRoutes(s: Services) {
  const c = projectController(s);
  const r = Router();
  r.post('/', h(c.create));
  r.get('/', h(c.list));
  r.get('/:id', h(c.get));
  r.put('/:id', h(c.update));
  r.delete('/:id', h(c.remove));
  r.get('/:id/versions', h(c.versions));
  r.get('/:id/versions/:version', h(c.getVersion));
  r.post('/:id/versions/:version/restore', h(c.restore));
  r.post('/:id/duplicate', h(c.duplicate));
  return r;
}
