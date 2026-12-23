import { Router } from 'express';
import { ladderController } from '../controllers/ladder.controller';
import { asyncHandler as h } from '../utils/errorHandler';

export function ladderRoutes() {
  const c = ladderController();
  const r = Router();
  r.post('/render', h(c.render));
  return r;
}
