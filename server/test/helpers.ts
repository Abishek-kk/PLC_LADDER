import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createApp } from '../src/app';
import type { AppConfig } from '../src/config';

export const FIXTURES = path.join(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')), 'fixtures');

export function testApp(overrides: Partial<AppConfig> = {}) {
  const storageDir = fs.mkdtempSync(path.join(os.tmpdir(), 'plcvl-test-'));
  const { app, services } = createApp({ storageDir, ...overrides });
  return {
    app,
    services,
    cleanup() {
      try {
        services.db.close();
      } catch {
        /* already closed */
      }
      fs.rmSync(storageDir, { recursive: true, force: true });
    },
  };
}

export const START_STOP = 'When the start button is pressed, turn on the conveyor motor. When the stop button is pressed, turn off the conveyor motor.';

/** Binary response parser for supertest. */
export function binaryParser(res: NodeJS.ReadableStream & { setEncoding: (e: string) => void }, cb: (err: Error | null, body: Buffer) => void) {
  const chunks: Buffer[] = [];
  res.on('data', (c: Buffer) => chunks.push(Buffer.from(c)));
  res.on('end', () => cb(null, Buffer.concat(chunks)));
}
