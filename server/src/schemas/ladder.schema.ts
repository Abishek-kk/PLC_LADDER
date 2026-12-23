import { z } from 'zod';
import { PlcProject } from '@plc/core';

/** Export requests reference a saved project, or carry an IR directly (unsaved work). */
export const ExportBody = z
  .object({
    projectId: z.string().uuid().optional(),
    ir: PlcProject.optional(),
  })
  .refine((b) => b.projectId || b.ir, { message: 'projectId or ir is required' });
