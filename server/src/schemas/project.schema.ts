import { z } from 'zod';
import { PlcProject, Target } from '@plc/core';

export const ProjectStatus = z.enum(['draft', 'transcribed', 'logic_generated', 'validated', 'has_errors']);

export const CreateProjectBody = z.object({
  projectName: z.string().trim().min(1, 'Project name is required').max(120),
  machineName: z.string().trim().max(120).default(''),
  description: z.string().trim().max(2000).default(''),
  plcManufacturer: z.string().trim().max(60).default('Generic'),
  plcModel: z.string().trim().max(60).default(''),
  plcPlatform: Target.default('IEC_61131_3'),
  programmingStandard: z.literal('IEC_61131_3').default('IEC_61131_3'),
  inputMethod: z.enum(['voice', 'upload', 'text']).default('voice'),
});

export const UpdateProjectBody = z
  .object({
    projectName: z.string().trim().min(1).max(120),
    machineName: z.string().trim().max(120),
    description: z.string().trim().max(2000),
    plcManufacturer: z.string().trim().max(60),
    plcModel: z.string().trim().max(60),
    plcPlatform: Target,
    inputMethod: z.enum(['voice', 'upload', 'text']),
    originalInstruction: z.string().max(10_000).nullable(),
    transcription: z.string().max(10_000).nullable(),
    audioId: z.string().uuid().nullable(),
    ir: PlcProject.nullable(),
    /** Manually edited Structured Text. Only accepted together with stManual: true. */
    stCode: z.string().max(500_000),
    stManual: z.boolean(),
    /** Create a version snapshot with this label (explicit save). Omit for autosave. */
    versionLabel: z.string().trim().max(120),
  })
  .partial()
  .refine((b) => b.stCode === undefined || b.stManual === true, { message: 'stCode can only be saved with stManual: true (generated code is always derived from the IR).', path: ['stCode'] });

export const ListProjectsQuery = z.object({
  q: z.string().trim().max(120).optional(),
  status: ProjectStatus.optional(),
  platform: Target.optional(),
  sort: z.enum(['updated', 'created', 'name']).default('updated'),
});

export type CreateProjectBody = z.infer<typeof CreateProjectBody>;
export type UpdateProjectBody = z.infer<typeof UpdateProjectBody>;
