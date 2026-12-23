/** Structured Text generation and vendor compilation through adapters. */
import { generateStructuredText, getAdapter, ADAPTERS, type PlcProject } from '@plc/core';
import { HttpError } from '../utils/errorHandler';

export function generateSt(ir: PlcProject) {
  return generateStructuredText(ir);
}

export function compile(ir: PlcProject, target?: string) {
  const adapter = getAdapter(target ?? ir.target);
  if (adapter.status !== 'implemented') {
    throw new HttpError(501, 'ADAPTER_NOT_IMPLEMENTED', `${adapter.name} export is not implemented. No vendor file is generated. Use the Generic IEC 61131-3 target.`);
  }
  return { adapter: adapter.id, files: adapter.compile({ ...ir, target: adapter.id }) };
}

export function platforms() {
  return ADAPTERS.map((a) => ({
    id: a.id,
    name: a.name,
    vendor: a.vendor,
    status: a.status,
    supportedInstructions: a.supportedInstructions,
    dataTypes: a.dataTypes,
    addressing: a.addressing,
    timerSemantics: a.timerSemantics,
    counterSemantics: a.counterSemantics,
    limitations: a.limitations,
    exportFormat: a.exportFormat,
  }));
}
