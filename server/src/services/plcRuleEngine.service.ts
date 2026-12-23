/** PLC rule engine: confirmed statements → IR (see core/src/engine/ruleEngine.ts). */
import { buildIr, type BuildOptions, type ParseResult } from '@plc/core';

export function generateLogic(parse: ParseResult, options: BuildOptions) {
  return buildIr(parse, options);
}
