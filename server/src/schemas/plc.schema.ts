import { z } from 'zod';
import { PlcProject, Target } from '@plc/core';

export const IrBody = z.object({ ir: PlcProject });

export const ValidateBody = z.object({
  ir: z.unknown(),
  stCode: z.string().max(500_000).optional(),
  stManual: z.boolean().optional(),
  requireFaultHandling: z.boolean().optional(),
});

const SimValue = z.union([z.boolean(), z.number().finite()]);

export const SimulateBody = z.object({
  ir: PlcProject,
  /** Previous simulator state; omitted to start from power-up. */
  state: z.record(z.string(), z.unknown()).nullable().optional(),
  inputs: z.record(z.string().max(64), SimValue).default({}),
  scans: z.number().int().min(1).max(10_000).default(1),
  dtMs: z.number().int().min(1).max(60_000).default(100),
});

export const CompileBody = z.object({
  ir: PlcProject,
  target: Target.optional(),
});
