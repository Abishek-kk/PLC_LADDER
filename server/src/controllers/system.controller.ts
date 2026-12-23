import type { Request, Response } from 'express';
import fs from 'node:fs';
import path from 'node:path';
import type { Services } from '../services/container';
import { APP_VERSION } from '../config';
import { isDatabaseHealthy } from '../database/db';

function storageWritable(dir: string): boolean {
  try {
    const probe = path.join(dir, `.write-test-${process.pid}`);
    fs.writeFileSync(probe, 'ok');
    fs.rmSync(probe);
    return true;
  } catch {
    return false;
  }
}

export function systemController(s: Services) {
  return {
    health(_req: Request, res: Response) {
      res.json({ status: 'ok', version: APP_VERSION, time: new Date().toISOString() });
    },
    async status(_req: Request, res: Response) {
      const speech = await s.speech.status();
      const dbOk = isDatabaseHealthy(s.db);
      const storageOk = storageWritable(s.dirs.audio);
      res.json({
        application: { name: 'PLC VoiceLogic', version: APP_VERSION, node: process.version, offline: true },
        backend: { available: true },
        database: { available: dbOk, engine: 'SQLite (node:sqlite)' },
        storage: { available: storageOk },
        speech: {
          available: speech.available,
          engine: speech.engine,
          modelAvailable: speech.model.available,
          modelName: speech.model.name,
          problems: speech.problems,
        },
        externalServices: 'none – all processing runs on this computer',
      });
    },
    async speechStatus(req: Request, res: Response) {
      res.json(await s.speech.status(req.query.refresh !== undefined));
    },
    async speechVerify(_req: Request, res: Response) {
      res.json(await s.speech.verifyModel());
    },
    /** Consistent copy of the database into storage/backups (VACUUM INTO). */
    backup(_req: Request, res: Response) {
      const name = `backup-${new Date().toISOString().replace(/[:.]/g, '-')}.db`;
      const target = path.join(s.dirs.backups, name);
      s.db.prepare('VACUUM INTO ?').run(target);
      const size = fs.statSync(target).size;
      // Keep the 10 most recent backups.
      const all = fs.readdirSync(s.dirs.backups).filter((f) => f.startsWith('backup-') && f.endsWith('.db')).sort();
      for (const f of all.slice(0, Math.max(0, all.length - 10))) fs.rmSync(path.join(s.dirs.backups, f), { force: true });
      res.status(201).json({ name, sizeBytes: size, location: 'server/storage/backups' });
    },
    listBackups(_req: Request, res: Response) {
      const files = fs.existsSync(s.dirs.backups) ? fs.readdirSync(s.dirs.backups).filter((f) => f.endsWith('.db')).sort().reverse() : [];
      res.json(files.map((f) => ({ name: f, sizeBytes: fs.statSync(path.join(s.dirs.backups, f)).size })));
    },
  };
}
