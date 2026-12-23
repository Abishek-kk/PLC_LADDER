/** Ladder diagram rendering from the IR (same renderer as the browser editor). */
import { renderLadderSvg, type PlcProject, type RenderOptions } from '@plc/core';

export function renderLadder(ir: PlcProject, options: RenderOptions = {}) {
  return renderLadderSvg(ir, options);
}
