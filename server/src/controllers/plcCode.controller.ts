import type { Request, Response } from 'express';
import { INSTRUCTION_REGISTRY, registrySummary, validateProject, renderLadderSvg } from '@plc/core';
import { CompileBody, IrBody } from '../schemas/plc.schema';
import { compile, generateSt, platforms } from '../services/plcCodeGenerator.service';
import { keywordDictionary } from '../services/keywordMatcher.service';
import { GRAMMAR_RULES } from '../services/grammarEngine.service';

export function plcCodeController() {
  return {
    platforms(_req: Request, res: Response) {
      res.json(platforms());
    },
    instructions(_req: Request, res: Response) {
      res.json({ instructions: INSTRUCTION_REGISTRY, summary: registrySummary(), keywords: keywordDictionary(), grammar: GRAMMAR_RULES });
    },
    /** Generate ST + ladder from one validated IR (both outputs from the same source). */
    generate(req: Request, res: Response) {
      const { ir } = IrBody.parse(req.body);
      const st = generateSt(ir);
      const validation = validateProject(ir, { stCode: st.code });
      res.json({ stCode: st.code, irHash: st.hash, svg: renderLadderSvg(ir).svg, validation });
    },
    compile(req: Request, res: Response) {
      const { ir, target } = CompileBody.parse(req.body);
      res.json(compile(ir, target));
    },
  };
}
