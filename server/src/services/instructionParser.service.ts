/** Rule-based instruction parsing (deterministic; see core/src/parser). */
import { parseInstruction, type ParseResult } from '@plc/core';

export function analyzeInstruction(text: string): ParseResult {
  return parseInstruction(text);
}

/** Compact analysis for the review table: rows, issues and decisions, without internal statements. */
export function summarizeAnalysis(r: ParseResult) {
  const errors = r.issues.filter((i) => i.level === 'error').length;
  const assumptions = r.issues.filter((i) => i.level === 'assumption').length;
  return {
    original: r.original,
    normalized: r.normalized,
    sentences: r.sentences,
    entities: r.entities.map(({ readInCondition: _a, actionTarget: _b, ...e }) => e),
    rows: r.rows,
    issues: r.issues,
    decisions: r.decisions,
    canGenerate: errors === 0,
    requiresAcceptance: assumptions > 0,
  };
}
