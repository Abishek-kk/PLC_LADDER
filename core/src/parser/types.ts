import type { CompareOp } from '../ir/schema';

/** Boolean condition tree produced by the parser (pre-IR). */
export type Cond =
  | { t: 'atom'; tag: string; neg: boolean }
  | { t: 'cmp'; tag: string; op: CompareOp; value: number }
  | { t: 'and'; items: Cond[] }
  | { t: 'or'; items: Cond[] }
  /** TRUE once `cond` has been continuously TRUE for `ms` (becomes a TON). */
  | { t: 'delayed'; cond: Cond; ms: number }
  /** Counter done bit for a counted quantity (becomes a CTU). */
  | { t: 'count'; preset: number; noun: string }
  | { t: 'not'; cond: Cond };

export type EntityRole = 'input' | 'output' | 'internal';

export interface Entity {
  tag: string;
  role: EntityRole;
  deviceType: string;
  dataType: 'BOOL' | 'REAL';
  safety?: boolean;
  /** Phrase as heard. */
  phrase: string;
  sentences: number[];
  /** True when the entity came from an assumption the user must acknowledge. */
  assumed?: boolean;
  /** Set when an output-type device is only ever read (treated as feedback input). */
  feedback?: boolean;
  /** Internal bookkeeping. */
  readInCondition?: boolean;
  actionTarget?: boolean;
}

export type ActionKind = 'ON' | 'OFF' | 'SET' | 'RESET' | 'RESET_COUNTER';

export interface Statement {
  id: string;
  sentenceIndex: number;
  text: string;
  action: ActionKind;
  /** Output tags, or ALL (with optional deviceType filter, e.g. all motors). */
  targets: string[] | { all: true; deviceType?: string };
  trigger: Cond | null;
  permissive: Cond | null;
  /** On-delay: action happens `delayMs` after trigger becomes TRUE (TON). */
  delayMs?: number;
  /** Pulse: output ON for `pulseMs` on trigger (TP). */
  pulseMs?: number;
  /** Off-delay: output held ON for `offDelayMs` after trigger (stop condition) occurs (TOF). */
  offDelayMs?: number;
  /** Counted quantity (CTU): action happens after `preset` counts. */
  count?: { preset: number; noun: string; sourceTag?: string; resetTag?: string };
}

export type IssueLevel = 'error' | 'assumption' | 'warning' | 'info';

export interface Issue {
  id: string;
  level: IssueLevel;
  code: string;
  message: string;
  sentenceIndex?: number;
  tag?: string;
  suggestion?: string;
}

export interface Decision {
  sentenceIndex?: number;
  rule: string;
  detail: string;
}

export interface AnalysisRow {
  element: string;
  value: string;
  sentenceIndex?: number;
}

export interface ParseResult {
  original: string;
  normalized: string;
  sentences: string[];
  entities: Entity[];
  statements: Statement[];
  issues: Issue[];
  decisions: Decision[];
  rows: AnalysisRow[];
  /** Counter specs discovered (keyed by noun). */
  counterResets: Record<string, string>;
}
