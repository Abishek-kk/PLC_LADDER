import { z } from 'zod';

export const AnalyzeBody = z.object({
  text: z.string().max(10_000, 'Instruction is too long (maximum 10,000 characters)'),
});

export const ConfirmBody = z.object({
  projectId: z.string().uuid(),
  text: z.string().min(1).max(10_000),
  /** Normalised text the client analysed; must match the server's parse of `text`. */
  normalized: z.string().max(20_000),
  tagOverrides: z.record(z.string().max(64), z.string().max(64)).default({}),
  acceptedAssumptions: z.array(z.string().max(32)).max(200).default([]),
});
