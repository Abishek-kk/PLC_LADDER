/**
 * Intermediate PLC Representation (IR).
 *
 * The single source of truth for a project's logic. The Ladder diagram,
 * the Structured Text, the validator and the simulator all consume this
 * structure; none of them read parser output directly.
 *
 * Ladder model:
 *   A rung is a power-flow network from the left rail to one or more
 *   output instructions at the right rail.
 *   - `logic` is a series/parallel tree of conditions (contacts, edge contacts,
 *     comparison boxes). `null` means the rung is unconditionally energised.
 *   - `outputs` are placed in parallel at the right rail and all receive the
 *     same rung power (coils, timer/counter boxes, math/move boxes).
 */
import { z } from 'zod';

export const IR_SCHEMA_VERSION = '1.0.0';

// ---------------------------------------------------------------- identifiers
/** IEC 61131-3 identifier: letter or underscore, then letters/digits/underscores, no double underscore. */
export const IDENTIFIER_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
export const Identifier = z
  .string()
  .min(1, 'Identifier is required')
  .max(64, 'Identifier longer than 64 characters')
  .regex(IDENTIFIER_RE, 'Invalid IEC identifier (letters, digits, underscore; must not start with a digit)')
  .refine((s) => !s.includes('__'), 'IEC identifiers must not contain consecutive underscores');

/** Tag reference: identifier with optional member access, e.g. MOTOR or T_PUMP.Q. */
export const TagRef = z
  .string()
  .min(1)
  .max(72)
  .regex(/^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$/, 'Invalid tag reference (expected NAME or INSTANCE.MEMBER)');

// ---------------------------------------------------------------- data types
export const ELEMENTARY_TYPES = ['BOOL', 'INT', 'DINT', 'REAL', 'TIME', 'WORD'] as const;
export const FB_TYPES = ['TON', 'TOF', 'TP', 'CTU', 'CTD', 'CTUD', 'R_TRIG', 'F_TRIG'] as const;
export const DataType = z.enum([...ELEMENTARY_TYPES, ...FB_TYPES]);
export type DataType = z.infer<typeof DataType>;

export const Direction = z.enum(['INPUT', 'OUTPUT', 'INTERNAL']);
export type Direction = z.infer<typeof Direction>;

/** Physical signal class, used by I/O configuration. */
export const IoKind = z.enum(['DI', 'DO', 'AI', 'AO', 'MEMORY']);
export type IoKind = z.infer<typeof IoKind>;

export const Tag = z.object({
  name: Identifier,
  dataType: DataType,
  direction: Direction,
  ioKind: IoKind.optional(),
  /** Free-form; validated per target adapter (e.g. %IX0.0 for IEC). */
  address: z.string().max(32).optional(),
  description: z.string().max(200).optional(),
  deviceType: z.string().max(40).optional(),
  hardwareModule: z.string().max(40).optional(),
  channel: z.number().int().min(0).max(4095).optional(),
  initialValue: z.union([z.boolean(), z.number()]).optional(),
  /** Marks signals that interface with safety functions. Never implies safety rating. */
  safetyRelated: z.boolean().optional(),
});
export type Tag = z.infer<typeof Tag>;

// ---------------------------------------------------------------- operands
export const Operand = z.union([
  z.object({ kind: z.literal('tag'), tag: TagRef }),
  z.object({ kind: z.literal('const'), value: z.number().finite() }),
]);
export type Operand = z.infer<typeof Operand>;

// ---------------------------------------------------------------- condition network
export const ContactVariant = z.enum(['NO', 'NC', 'P', 'N']);
export type ContactVariant = z.infer<typeof ContactVariant>;
export const CompareOp = z.enum(['EQ', 'NE', 'GT', 'GE', 'LT', 'LE']);
export type CompareOp = z.infer<typeof CompareOp>;

export interface ContactNode {
  kind: 'contact';
  id: string;
  variant: ContactVariant;
  tag: string;
  comment?: string;
}
export interface CompareNode {
  kind: 'compare';
  id: string;
  op: CompareOp;
  a: Operand;
  b: Operand;
}
export interface SeriesNode {
  kind: 'series';
  id: string;
  items: LogicNode[];
}
export interface ParallelNode {
  kind: 'parallel';
  id: string;
  branches: LogicNode[];
}
export type LogicNode = ContactNode | CompareNode | SeriesNode | ParallelNode;

const ElementId = z.string().min(1).max(64);

export const LogicNode: z.ZodType<LogicNode> = z.lazy(() =>
  z.discriminatedUnion('kind', [
    z.object({ kind: z.literal('contact'), id: ElementId, variant: ContactVariant, tag: TagRef, comment: z.string().max(200).optional() }),
    z.object({ kind: z.literal('compare'), id: ElementId, op: CompareOp, a: Operand, b: Operand }),
    z.object({ kind: z.literal('series'), id: ElementId, items: z.array(LogicNode).min(1, 'Series must contain at least one element') }),
    z.object({ kind: z.literal('parallel'), id: ElementId, branches: z.array(LogicNode).min(2, 'Parallel branch needs at least two paths') }),
  ]),
) as z.ZodType<LogicNode>;

// ---------------------------------------------------------------- output instructions
export const CoilVariant = z.enum(['OUT', 'SET', 'RESET', 'NEG']);
export type CoilVariant = z.infer<typeof CoilVariant>;
export const TimerType = z.enum(['TON', 'TOF', 'TP']);
export type TimerType = z.infer<typeof TimerType>;
export const CounterType = z.enum(['CTU', 'CTD']);
export type CounterType = z.infer<typeof CounterType>;
export const MathOp = z.enum(['ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'MOVE']);
export type MathOp = z.infer<typeof MathOp>;

export const CoilOutput = z.object({
  kind: z.literal('coil'),
  id: ElementId,
  variant: CoilVariant,
  tag: Identifier,
});
export const TimerOutput = z.object({
  kind: z.literal('timer'),
  id: ElementId,
  timerType: TimerType,
  /** Timer instance tag (dataType must equal timerType). */
  instance: Identifier,
  /** Preset in milliseconds. */
  presetMs: z.number().int().positive('Timer preset must be greater than zero').max(2_147_483_647),
});
export const CounterOutput = z.object({
  kind: z.literal('counter'),
  id: ElementId,
  counterType: CounterType,
  instance: Identifier,
  preset: z.number().int().min(1, 'Counter preset must be at least 1').max(32767),
  /** CTU: R (reset) input tag. CTD: LD (load) input tag. */
  resetTag: TagRef.optional(),
});
export const MathOutput = z.object({
  kind: z.literal('math'),
  id: ElementId,
  op: MathOp,
  in1: Operand,
  /** Not used by MOVE. */
  in2: Operand.optional(),
  out: Identifier,
});
export const OutputElement = z.discriminatedUnion('kind', [CoilOutput, TimerOutput, CounterOutput, MathOutput]);
export type CoilOutput = z.infer<typeof CoilOutput>;
export type TimerOutput = z.infer<typeof TimerOutput>;
export type CounterOutput = z.infer<typeof CounterOutput>;
export type MathOutput = z.infer<typeof MathOutput>;
export type OutputElement = z.infer<typeof OutputElement>;

// ---------------------------------------------------------------- structure
export const Rung = z.object({
  id: ElementId,
  comment: z.string().max(500).optional(),
  logic: LogicNode.nullable(),
  outputs: z.array(OutputElement),
  /** Origin of this rung: generated from an instruction sentence, or added manually. */
  source: z
    .object({ kind: z.enum(['parser', 'manual']), sentenceIndex: z.number().int().optional(), text: z.string().optional() })
    .optional(),
});
export type Rung = z.infer<typeof Rung>;

export const Task = z.object({
  name: Identifier,
  type: z.enum(['CYCLIC', 'FREEWHEELING', 'EVENT']),
  intervalMs: z.number().int().positive().optional(),
  priority: z.number().int().min(0).max(31).optional(),
});
export type Task = z.infer<typeof Task>;

export const Program = z.object({
  name: Identifier,
  comment: z.string().max(500).optional(),
  task: Task,
  /** Execution order = array order. */
  rungs: z.array(Rung),
});
export type Program = z.infer<typeof Program>;

export const Target = z.enum(['IEC_61131_3', 'SIEMENS', 'ROCKWELL', 'MITSUBISHI', 'SCHNEIDER', 'OMRON']);
export type Target = z.infer<typeof Target>;

export const PlcProject = z.object({
  schemaVersion: z.literal(IR_SCHEMA_VERSION),
  projectName: z.string().min(1).max(120),
  machineName: z.string().max(120).optional(),
  standard: z.literal('IEC_61131_3'),
  target: Target,
  platform: z.object({ manufacturer: z.string().max(60).optional(), model: z.string().max(60).optional() }).optional(),
  tags: z.array(Tag),
  programs: z.array(Program).min(1, 'A project must contain at least one program'),
  generatedAt: z.string().optional(),
});
export type PlcProject = z.infer<typeof PlcProject>;

/** Validate and return a typed IR, or throw a ZodError. */
export function parseIr(input: unknown): PlcProject {
  return PlcProject.parse(input);
}

export function safeParseIr(input: unknown) {
  return PlcProject.safeParse(input);
}

export function emptyProject(projectName: string, target: Target = 'IEC_61131_3'): PlcProject {
  return {
    schemaVersion: IR_SCHEMA_VERSION,
    projectName,
    standard: 'IEC_61131_3',
    target,
    tags: [],
    programs: [{ name: 'MAIN', task: { name: 'MainTask', type: 'CYCLIC', intervalMs: 10 }, rungs: [] }],
  };
}
