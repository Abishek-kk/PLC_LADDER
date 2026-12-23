// Starts the real backend for end-to-end tests with a fresh, isolated storage folder.
// The backend serves the built client (client/dist), exactly like `npm start`.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const storage = path.join(here, '.storage');
fs.rmSync(storage, { recursive: true, force: true });
fs.mkdirSync(storage, { recursive: true });

const root = path.resolve(here, '..', '..');
const tsx = path.join(root, 'node_modules', 'tsx', 'dist', 'cli.mjs');
const child = spawn(process.execPath, [tsx, path.join(root, 'server', 'src', 'index.ts')], {
  cwd: root,
  stdio: 'inherit',
  env: { ...process.env, PORT: process.env.E2E_PORT ?? '5055', PLC_STORAGE_DIR: storage },
});
const stop = () => child.kill();
process.on('SIGINT', stop);
process.on('SIGTERM', stop);
process.on('exit', stop);
child.on('exit', (code) => process.exit(code ?? 0));
