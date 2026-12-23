import { defineConfig } from '@playwright/test';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));

const PORT = Number(process.env.E2E_PORT ?? 5055);
const fakeMic = path.resolve(here, '../server/test/fixtures/start_stop.wav');

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    // Uses the locally installed Microsoft Edge (Chromium) so no browser download is needed.
    channel: process.env.E2E_CHANNEL ?? 'msedge',
    permissions: ['microphone'],
    acceptDownloads: true,
    viewport: { width: 1440, height: 900 },
    launchOptions: {
      args: [
        '--use-fake-ui-for-media-stream',
        '--use-fake-device-for-media-stream',
        // The microphone "hears" a real recorded instruction (played once).
        `--use-file-for-fake-audio-capture=${fakeMic}%noloop`,
      ],
    },
  },
  webServer: {
    command: 'node e2e/start-server.mjs',
    url: `http://127.0.0.1:${PORT}/api/health`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: { E2E_PORT: String(PORT) },
  },
});
