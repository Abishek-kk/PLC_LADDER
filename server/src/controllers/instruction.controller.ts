import type { Request, Response } from 'express';
import type { Services } from '../services/container';
import { AnalyzeBody, ConfirmBody } from '../schemas/instruction.schema';
import { analyzeInstruction, summarizeAnalysis } from '../services/instructionParser.service';
import { generateLogic } from '../services/plcRuleEngine.service';
import { HttpError } from '../utils/errorHandler';

export function instructionController(s: Services) {
  return {
    /** Structured summary for the review table. */
    analyze(req: Request, res: Response) {
      const { text } = AnalyzeBody.parse(req.body);
      res.json(summarizeAnalysis(analyzeInstruction(text)));
    },
    /** Full parser output, including the statements the engine will use. */
    parse(req: Request, res: Response) {
      const { text } = AnalyzeBody.parse(req.body);
      res.json(analyzeInstruction(text));
    },
    /**
     * The user confirmed the instruction. The server parses the text again (client
     * results are never trusted), checks it matches what the user reviewed, builds the
     * IR and saves it. Nothing is generated while errors or unaccepted assumptions remain.
     */
    confirm(req: Request, res: Response) {
      const body = ConfirmBody.parse(req.body);
      const project = s.projects.get(body.projectId);
      const parsed = analyzeInstruction(body.text);
      if (parsed.normalized !== body.normalized) {
        throw new HttpError(409, 'INSTRUCTION_CHANGED', 'The instruction changed after it was analysed. Analyse it again before confirming.');
      }
      const result = generateLogic(parsed, {
        projectName: project.projectName,
        machineName: project.machineName || undefined,
        target: project.plcPlatform as 'IEC_61131_3',
        manufacturer: project.plcManufacturer || undefined,
        model: project.plcModel || undefined,
        tagOverrides: body.tagOverrides,
        acceptedAssumptions: body.acceptedAssumptions,
      });
      if (!result.ok || !result.ir) {
        res.status(422).json({ error: { code: 'LOGIC_NOT_GENERATED', message: 'The instruction cannot be converted safely. Resolve the listed issues.' }, issues: result.issues, decisions: result.decisions });
        return;
      }
      const analysis = {
        ...summarizeAnalysis(parsed),
        acceptedAssumptions: body.acceptedAssumptions,
        tagOverrides: body.tagOverrides,
        buildIssues: result.issues,
        buildDecisions: result.decisions,
        confirmedAt: new Date().toISOString(),
      };
      s.projects.setAnalysis(project.id, analysis);
      const saved = s.projects.update(project.id, {
        originalInstruction: body.text,
        ir: result.ir,
        stManual: false,
        versionLabel: 'Logic generated from confirmed instruction',
      });
      s.projects.logActivity(project.id, 'logic.generated', `Generated ${result.ir.programs[0].rungs.length} rungs and ${result.ir.tags.length} tags from the confirmed instruction`);
      res.json({ project: saved, issues: result.issues, decisions: result.decisions });
    },
  };
}
