import type { Request, Response } from 'express';
import { z } from 'zod';
import type { Services } from '../services/container';
import { CreateProjectBody, ListProjectsQuery, UpdateProjectBody } from '../schemas/project.schema';
import { assertUuid } from '../utils/fileValidation';
import { HttpError } from '../utils/errorHandler';

export function projectController(s: Services) {
  return {
    create(req: Request, res: Response) {
      const body = CreateProjectBody.parse(req.body);
      res.status(201).json(s.projects.create(body));
    },
    list(req: Request, res: Response) {
      res.json(s.projects.list(ListProjectsQuery.parse(req.query)));
    },
    get(req: Request, res: Response) {
      res.json(s.projects.get(assertUuid(req.params.id, 'project id')));
    },
    update(req: Request, res: Response) {
      const id = assertUuid(req.params.id, 'project id');
      const body = UpdateProjectBody.parse(req.body);
      if (body.audioId) {
        const exists = s.db.prepare('SELECT 1 FROM audio_files WHERE id = ?').get(body.audioId);
        if (!exists) throw new HttpError(400, 'AUDIO_NOT_FOUND', 'Referenced audio file does not exist');
        s.db.prepare('UPDATE audio_files SET project_id = ? WHERE id = ?').run(id, body.audioId);
      }
      res.json(s.projects.update(id, body));
    },
    remove(req: Request, res: Response) {
      s.projects.delete(assertUuid(req.params.id, 'project id'));
      res.status(204).end();
    },
    versions(req: Request, res: Response) {
      res.json(s.projects.versions(assertUuid(req.params.id, 'project id')));
    },
    getVersion(req: Request, res: Response) {
      const v = z.coerce.number().int().positive().parse(req.params.version);
      res.json(s.projects.getVersion(assertUuid(req.params.id, 'project id'), v));
    },
    restore(req: Request, res: Response) {
      const v = z.coerce.number().int().positive().parse(req.params.version);
      res.json(s.projects.restoreVersion(assertUuid(req.params.id, 'project id'), v));
    },
    duplicate(req: Request, res: Response) {
      const body = z.object({ projectName: z.string().trim().min(1).max(120).optional() }).parse(req.body ?? {});
      res.status(201).json(s.projects.duplicate(assertUuid(req.params.id, 'project id'), body.projectName));
    },
    stats(_req: Request, res: Response) {
      res.json(s.projects.stats());
    },
  };
}
