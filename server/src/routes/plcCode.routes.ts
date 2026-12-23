import { Router } from 'express';
import { plcCodeController } from '../controllers/plcCode.controller';
import { validatorController } from '../controllers/validator.controller';
import { asyncHandler as h } from '../utils/errorHandler';

export function plcRoutes() {
  const c = plcCodeController();
  const v = validatorController();
  const r = Router();
  r.get('/platforms', h(c.platforms));
  r.get('/instructions', h(c.instructions));
  r.post('/generate', h(c.generate));
  r.post('/compile', h(c.compile));
  r.post('/validate', h(v.validate));
  r.post('/simulate', h(v.simulate));
  return r;
}
