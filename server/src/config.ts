import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(here, '..', '..');
export const APP_VERSION = '1.0.0';

function defaultModelPath(): string {
  const modelsDir = path.join(ROOT, 'speech', 'models');
  if (fs.existsSync(modelsDir)) {
    const first = fs
      .readdirSync(modelsDir, { withFileTypes: true })
      .filter((d) => d.isDirectory() && d.name.startsWith('vosk-model'))
      .map((d) => d.name)
      .sort()[0];
    if (first) return path.join(modelsDir, first);
  }
  return path.join(modelsDir, 'vosk-model-small-en-us-0.15');
}

export interface AppConfig {
  port: number;
  storageDir: string;
  dbPath: string;
  pythonPath: string;
  ffmpegPath: string;
  ffprobePath: string;
  voskModelPath: string;
  speechScript: string;
  maxUploadBytes: number;
  transcriptionTimeoutMs: number;
}

export function loadConfig(overrides: Partial<AppConfig> = {}): AppConfig {
  const storageDir = overrides.storageDir ?? process.env.PLC_STORAGE_DIR ?? path.join(ROOT, 'server', 'storage');
  return {
    port: Number(process.env.PORT ?? 5000),
    storageDir,
    dbPath: path.join(storageDir, 'plcvoicelogic.db'),
    pythonPath: process.env.PYTHON_PATH ?? (process.platform === 'win32' ? 'python' : 'python3'),
    ffmpegPath: process.env.FFMPEG_PATH ?? 'ffmpeg',
    ffprobePath: process.env.FFPROBE_PATH ?? 'ffprobe',
    voskModelPath: process.env.VOSK_MODEL_PATH ?? defaultModelPath(),
    speechScript: path.join(ROOT, 'speech', 'transcribe.py'),
    maxUploadBytes: 25 * 1024 * 1024,
    transcriptionTimeoutMs: 5 * 60_000,
    ...overrides,
  };
}
