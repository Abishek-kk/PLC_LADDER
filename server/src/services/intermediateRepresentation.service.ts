/** IR schema validation and hashing. */
import { safeParseIr, irHash, type PlcProject } from '@plc/core';
import { HttpError } from '../utils/errorHandler';

export function requireValidIr(input: unknown): PlcProject {
  const r = safeParseIr(input);
  if (!r.success) {
    throw new HttpError(422, 'INVALID_IR', 'The PLC logic structure is invalid.', r.error.issues.slice(0, 20).map((i) => ({ path: i.path.join('.'), message: i.message })));
  }
  return r.data;
}

export { irHash };
