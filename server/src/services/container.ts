import fs from 'node:fs';
import path from 'node:path';
import type { AppConfig } from '../config';
import { openDatabase, type Db } from '../database/db';
import { ProjectService } from './project.service';
import { SpeechToTextService } from './speechToText.service';

export interface Services {
  config: AppConfig;
  db: Db;
  projects: ProjectService;
  speech: SpeechToTextService;
  dirs: { audio: string; uploadsTmp: string; backups: string };
}

export function createServices(config: AppConfig): Services {
  const dirs = {
    audio: path.join(config.storageDir, 'audio'),
    uploadsTmp: path.join(config.storageDir, 'tmp'),
    backups: path.join(config.storageDir, 'backups'),
  };
  for (const d of Object.values(dirs)) fs.mkdirSync(d, { recursive: true });
  const db = openDatabase(config.dbPath);
  // Interrupted transcriptions (server stopped mid-job) are marked failed so the UI can retry.
  db.prepare("UPDATE transcriptions SET status = 'failed', stage = 'failed', error = 'Interrupted: the backend was restarted during transcription. Retry.' WHERE status = 'processing'").run();
  return {
    config,
    db,
    projects: new ProjectService(db, dirs.audio),
    speech: new SpeechToTextService(config, db),
    dirs,
  };
}
