/** Static logic validation (see core/src/validator). */
import { validateProject, type ValidationOptions } from '@plc/core';

export function validateLogic(ir: unknown, options: ValidationOptions = {}) {
  return validateProject(ir, options);
}
