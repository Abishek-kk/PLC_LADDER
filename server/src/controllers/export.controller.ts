import type { Request, Response } from 'express';
import { irHash } from '@plc/core';
import type { Services } from '../services/container';
import { ExportBody } from '../schemas/ladder.schema';
import { buildContext, exportCsv, exportJson, exportLadderPdf, exportPng, exportReportPdf, exportSt, exportSvg, type ExportContext } from '../services/export.service';
import { downloadName } from '../utils/fileValidation';
import { HttpError } from '../utils/errorHandler';
import type { ProjectDto } from '../services/project.service';

export function exportController(s: Services) {
  function context(req: Request): { ctx: ExportContext; project: ProjectDto | null } {
    const body = ExportBody.parse(req.body);
    let project: ProjectDto | null = null;
    let ir = body.ir;
    if (body.projectId) {
      project = s.projects.get(body.projectId);
      ir = body.ir ?? project.ir ?? undefined;
    }
    if (!ir) throw new HttpError(409, 'NO_LOGIC', 'The project has no generated logic to export yet.');
    // Saved manual code belongs to the saved IR. If an unsaved, different IR is supplied,
    // export code generated from that IR instead of pairing it with mismatched manual code.
    const sameAsSaved = !body.ir || (project !== null && project.irHash === irHash(body.ir));
    const useProject = project && !sameAsSaved ? { ...project, stManual: false } : project;
    return { ctx: buildContext(ir, useProject), project };
  }

  function send(res: Response, ctx: ExportContext, ext: string, mime: string, data: string | Buffer, kind: string, projectId?: string) {
    res.setHeader('Content-Type', mime);
    res.setHeader('Content-Disposition', `attachment; filename="${downloadName(ctx.ir.projectName + (kind ? '_' + kind : ''), ext)}"`);
    res.setHeader('X-Validation-Status', ctx.validation.status);
    if (projectId) s.projects.logActivity(projectId, 'export', `Exported ${ext.toUpperCase()}${kind ? ` (${kind.replace(/_/g, ' ')})` : ''}`);
    res.send(data);
  }

  return {
    st(req: Request, res: Response) {
      const { ctx, project } = context(req);
      send(res, ctx, 'st', 'text/plain; charset=utf-8', exportSt(ctx), '', project?.id);
    },
    svg(req: Request, res: Response) {
      const { ctx, project } = context(req);
      send(res, ctx, 'svg', 'image/svg+xml', exportSvg(ctx), 'ladder', project?.id);
    },
    png(req: Request, res: Response) {
      const { ctx, project } = context(req);
      send(res, ctx, 'png', 'image/png', exportPng(ctx), 'ladder', project?.id);
    },
    async pdf(req: Request, res: Response) {
      const { ctx, project } = context(req);
      send(res, ctx, 'pdf', 'application/pdf', await exportLadderPdf(ctx), 'ladder', project?.id);
    },
    async report(req: Request, res: Response) {
      const { ctx, project } = context(req);
      const analysis = project?.analysis as { decisions?: unknown[]; buildDecisions?: unknown[] } | null;
      const decisions = [...((analysis?.decisions as never[]) ?? []), ...((analysis?.buildDecisions as never[]) ?? [])];
      send(res, ctx, 'pdf', 'application/pdf', await exportReportPdf(ctx, { decisions }), 'engineering_report', project?.id);
    },
    json(req: Request, res: Response) {
      const { ctx, project } = context(req);
      send(res, ctx, 'json', 'application/json; charset=utf-8', exportJson(ctx), 'logic', project?.id);
    },
    csv(req: Request, res: Response) {
      const { ctx, project } = context(req);
      send(res, ctx, 'csv', 'text/csv; charset=utf-8', exportCsv(ctx), 'io_list', project?.id);
    },
  };
}
