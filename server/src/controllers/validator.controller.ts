import type { Request, Response } from 'express';
import type { SimState } from '@plc/core';
import { SimulateBody, ValidateBody } from '../schemas/plc.schema';
import { validateLogic } from '../services/logicValidator.service';
import { simulate } from '../services/simulation.service';

export function validatorController() {
  return {
    validate(req: Request, res: Response) {
      const b = ValidateBody.parse(req.body);
      res.json(validateLogic(b.ir, { stCode: b.stCode, stManual: b.stManual, requireFaultHandling: b.requireFaultHandling }));
    },
    simulate(req: Request, res: Response) {
      const b = SimulateBody.parse(req.body);
      res.json(simulate(b.ir, (b.state as unknown as SimState) ?? null, b.inputs, b.scans, b.dtMs));
    },
  };
}
