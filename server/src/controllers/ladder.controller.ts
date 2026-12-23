import type { Request, Response } from 'express';
import { z } from 'zod';
import { IrBody } from '../schemas/plc.schema';
import { renderLadder } from '../services/ladderGenerator.service';

export function ladderController() {
  return {
    /** Render the ladder diagram for an IR (SVG + layout). */
    render(req: Request, res: Response) {
      const { ir } = IrBody.parse(req.body);
      const opts = z.object({ comments: z.boolean().default(true), highlightTags: z.array(z.string().max(64)).max(50).optional() }).parse(req.body.options ?? {});
      const { svg, layout } = renderLadder(ir, opts);
      res.json({ svg, layout });
    },
  };
}
