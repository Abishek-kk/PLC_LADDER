/** Scan-cycle simulation (software model only; never connected to hardware). */
import { initialState, runScans, outputSnapshot, type PlcProject, type SimState } from '@plc/core';

export function simulate(ir: PlcProject, state: SimState | null, inputs: Record<string, boolean | number>, scans: number, dtMs: number) {
  const start = state ?? initialState(ir);
  const next = runScans(ir, start, inputs, scans, dtMs);
  return { state: next, outputs: outputSnapshot(ir, next), notice: 'Simulation of the generated logic. Not connected to any PLC or physical I/O.' };
}
