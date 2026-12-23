import { Router } from 'express';
import type { Services } from '../services/container';
import { exportController } from '../controllers/export.controller';
import { asyncHandler as h } from '../utils/errorHandler';

export function exportRoutes(s: Services) {
  const c = exportController(s);
  const r = Router();
  r.post('/st', h(c.st));
  r.post('/svg', h(c.svg));
  r.post('/png', h(c.png));
  r.post('/pdf', h(c.pdf));
  r.post('/report', h(c.report));
  r.post('/json', h(c.json));
  r.post('/csv', h(c.csv));
  return r;
}
