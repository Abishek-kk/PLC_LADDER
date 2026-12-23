import { Router } from 'express';
import type { Services } from '../services/container';
import { instructionController } from '../controllers/instruction.controller';
import { asyncHandler as h } from '../utils/errorHandler';

export function instructionRoutes(s: Services) {
  const c = instructionController(s);
  const r = Router();
  r.post('/analyze', h(c.analyze));
  r.post('/parse', h(c.parse));
  r.post('/confirm', h(c.confirm));
  return r;
}
