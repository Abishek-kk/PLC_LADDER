/**
 * Offline speech-to-text using the local Vosk engine (Python worker, see speech/transcribe.py).
 *
 * Pipeline (identical for browser recordings and uploaded files):
 *   audio validation → FFmpeg conversion (16 kHz mono PCM) → silence check → Vosk recognition → text
 *
 * Vosk is a conventional statistical speech recogniser (Kaldi). It is not a generative model
 * and it never sends audio anywhere: the model is a local directory.
 */
import { spawn, execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import type { AppConfig } from '../config';
import { ROOT } from '../config';
import type { Db } from '../database/db';
import { AudioConversionService } from './audioConversion.service';
import { safeJoin } from '../utils/fileValidation';
import { HttpError } from '../utils/errorHandler';

export interface SpeechStatus {
  engine: 'Vosk';
  available: boolean;
  python: { available: boolean; command: string };
  vosk: { installed: boolean; version: string | null };
  model: {
    name: string;
    location: string;
    available: boolean;
    language: string | null;
    loadStatus: 'not-checked' | 'verified' | 'failed' | 'missing';
    loadMessage?: string;
  };
  ffmpeg: { available: boolean; ffprobe: boolean; version: string | null };
  problems: string[];
  setupInstructions: string[];
}

export interface RecognitionResult {
  text: string;
  words: Array<{ word: string; conf: number; start: number; end: number }>;
  confidence: number | null;
  duration: number;
  model: string;
}

const LANG_FROM_MODEL: Array<[RegExp, string]> = [
  [/en-us/i, 'English (US)'],
  [/en-in/i, 'English (India)'],
  [/en/i, 'English'],
  [/de/i, 'German'],
  [/fr/i, 'French'],
  [/es/i, 'Spanish'],
  [/hi/i, 'Hindi'],
  [/ru/i, 'Russian'],
  [/cn|zh/i, 'Chinese'],
];

export const LOW_CONFIDENCE = 0.6;

function exec(cmd: string, args: string[], timeoutMs: number): Promise<{ stdout: string; stderr: string }> {
  return new Promise((resolve, reject) => {
    execFile(cmd, args, { timeout: timeoutMs, windowsHide: true, maxBuffer: 4 * 1024 * 1024 }, (err, stdout, stderr) => {
      if (err) reject(Object.assign(err, { stdout, stderr }));
      else resolve({ stdout, stderr });
    });
  });
}

export class SpeechToTextService {
  private cached: { at: number; status: SpeechStatus } | null = null;
  private loadState: { status: SpeechStatus['model']['loadStatus']; message?: string } = { status: 'not-checked' };
  readonly audio: AudioConversionService;

  constructor(
    private config: AppConfig,
    private db: Db,
  ) {
    this.audio = new AudioConversionService(config);
  }

  get audioDir() {
    return path.join(this.config.storageDir, 'audio');
  }

  private modelLocation(): string {
    const rel = path.relative(ROOT, this.config.voskModelPath);
    // Show a path relative to the application folder; never expose unrelated absolute paths.
    return rel.startsWith('..') ? path.basename(this.config.voskModelPath) : rel.split(path.sep).join('/');
  }

  private modelFilesPresent(): boolean {
    const p = this.config.voskModelPath;
    if (!fs.existsSync(p) || !fs.statSync(p).isDirectory()) return false;
    // Vosk models contain an acoustic model and configuration.
    return fs.existsSync(path.join(p, 'am')) && fs.existsSync(path.join(p, 'conf'));
  }

  async status(force = false): Promise<SpeechStatus> {
    if (!force && this.cached && Date.now() - this.cached.at < 15_000) return this.cached.status;
    const problems: string[] = [];
    let pythonOk = false;
    let voskOk = false;
    let voskVersion: string | null = null;
    try {
      const r = await exec(this.config.pythonPath, ['-c', 'import vosk,sys; print(getattr(vosk, "__version__", "installed"))'], 20_000);
      pythonOk = true;
      voskOk = true;
      voskVersion = r.stdout.trim() || 'installed';
    } catch (e) {
      const err = e as NodeJS.ErrnoException & { stderr?: string };
      if (err.code === 'ENOENT') problems.push('Python is not installed or not on PATH.');
      else {
        pythonOk = true;
        problems.push('The Vosk Python package is not installed.');
      }
    }
    const modelOk = this.modelFilesPresent();
    if (!modelOk) problems.push(`Speech model not found at ${this.modelLocation()}.`);
    const ff = await this.audio.isFfmpegAvailable();
    if (!ff.ffmpeg || !ff.ffprobe) problems.push('FFmpeg/FFprobe is not installed or not on PATH.');
    const name = path.basename(this.config.voskModelPath);
    const language = LANG_FROM_MODEL.find(([re]) => re.test(name))?.[1] ?? null;
    const status: SpeechStatus = {
      engine: 'Vosk',
      available: pythonOk && voskOk && modelOk && ff.ffmpeg && ff.ffprobe && this.loadState.status !== 'failed',
      python: { available: pythonOk, command: this.config.pythonPath },
      vosk: { installed: voskOk, version: voskVersion },
      model: {
        name,
        location: this.modelLocation(),
        available: modelOk,
        language,
        loadStatus: modelOk ? this.loadState.status : 'missing',
        loadMessage: this.loadState.message,
      },
      ffmpeg: { available: ff.ffmpeg, ffprobe: ff.ffprobe, version: ff.version },
      problems,
      setupInstructions: [
        'Install Python 3.9 or newer.',
        'Install the Vosk package: pip install -r speech/requirements.txt',
        'Download a Vosk model once (for example vosk-model-small-en-us-0.15 from alphacephei.com/vosk/models) and unpack it into speech/models/.',
        'Or set the VOSK_MODEL_PATH environment variable to the unpacked model folder.',
        'Install FFmpeg and make sure ffmpeg and ffprobe are on PATH (or set FFMPEG_PATH / FFPROBE_PATH).',
        'Restart the backend. No internet connection is needed after these steps.',
      ],
    };
    this.cached = { at: Date.now(), status };
    return status;
  }

  /** Fully load the model once to verify it (takes a few seconds). */
  async verifyModel(): Promise<SpeechStatus> {
    try {
      const r = await exec(this.config.pythonPath, [this.config.speechScript, '--check', '--model', this.config.voskModelPath], 120_000);
      const json = JSON.parse(r.stdout.trim().split('\n').pop() || '{}');
      this.loadState = json.ok ? { status: 'verified', message: `Model loaded successfully (Vosk ${json.vosk}).` } : { status: 'failed', message: json.error ?? 'Unknown error' };
    } catch (e) {
      const err = e as { stdout?: string; message: string };
      let msg = err.message;
      try {
        msg = JSON.parse((err.stdout ?? '').trim().split('\n').pop() || '{}').error ?? msg;
      } catch {
        /* keep message */
      }
      this.loadState = { status: this.modelFilesPresent() ? 'failed' : 'missing', message: msg.replace(/[A-Z]:\\[^\s"]+|\/[^\s"]+\/[^\s"]+/g, '<path>') };
    }
    return this.status(true);
  }

  /** Run Vosk on a 16 kHz mono WAV. */
  recognize(wavPath: string, onProgress: (p: number) => void): Promise<RecognitionResult> {
    return new Promise((resolve, reject) => {
      const child = spawn(this.config.pythonPath, [this.config.speechScript, '--model', this.config.voskModelPath, '--input', wavPath], { windowsHide: true });
      let stdout = '';
      let stderrBuf = '';
      const timer = setTimeout(() => {
        child.kill();
        reject(new HttpError(504, 'TRANSCRIPTION_TIMEOUT', 'Speech recognition took too long and was stopped.'));
      }, this.config.transcriptionTimeoutMs);
      child.stdout.on('data', (d) => (stdout += d.toString()));
      child.stderr.on('data', (d) => {
        stderrBuf += d.toString();
        const lines = stderrBuf.split('\n');
        stderrBuf = lines.pop() ?? '';
        for (const l of lines) {
          const m = l.match(/^PROGRESS ([\d.]+)/);
          if (m) onProgress(Math.min(1, parseFloat(m[1])));
        }
      });
      child.on('error', (err) => {
        clearTimeout(timer);
        reject(new HttpError(503, 'SPEECH_ENGINE_UNAVAILABLE', (err as NodeJS.ErrnoException).code === 'ENOENT' ? 'Python is not available, so the speech engine cannot run.' : 'The speech engine could not be started.'));
      });
      child.on('close', (code) => {
        clearTimeout(timer);
        const last = stdout.trim().split('\n').pop() ?? '';
        let json: Record<string, unknown> = {};
        try {
          json = JSON.parse(last);
        } catch {
          /* handled below */
        }
        if (code !== 0 || json.error) {
          const msg = typeof json.error === 'string' ? json.error : 'Speech recognition failed.';
          const engineMissing = code === 3 || code === 4;
          reject(new HttpError(engineMissing ? 503 : 422, engineMissing ? 'SPEECH_ENGINE_UNAVAILABLE' : 'RECOGNITION_FAILED', msg));
          return;
        }
        resolve(json as unknown as RecognitionResult);
      });
    });
  }

  /** Create a transcription job and run it in the background. Returns the job id. */
  async startTranscription(audioId: string, projectId: string | null): Promise<string> {
    const audio = this.db.prepare('SELECT * FROM audio_files WHERE id = ?').get(audioId) as { stored_name: string; duration_sec: number | null } | undefined;
    if (!audio) throw new HttpError(404, 'AUDIO_NOT_FOUND', 'Audio file not found');
    const st = await this.status();
    if (!st.available) {
      throw new HttpError(503, 'SPEECH_ENGINE_UNAVAILABLE', 'The local speech recognition engine is not available. Open Settings for setup instructions.', { problems: st.problems, setupInstructions: st.setupInstructions });
    }
    const id = crypto.randomUUID();
    this.db
      .prepare('INSERT INTO transcriptions (id, audio_id, project_id, status, stage, progress, model, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)')
      .run(id, audioId, projectId, 'processing', 'queued', 0, path.basename(this.config.voskModelPath), new Date().toISOString());
    void this.runJob(id, audio.stored_name);
    return id;
  }

  private update(id: string, fields: Record<string, string | number | null>) {
    const keys = Object.keys(fields);
    this.db.prepare(`UPDATE transcriptions SET ${keys.map((k) => `${k} = ?`).join(', ')} WHERE id = ?`).run(...keys.map((k) => fields[k]), id);
  }

  private async runJob(id: string, storedName: string) {
    const input = safeJoin(this.audioDir, storedName);
    const wav = safeJoin(this.audioDir, `${id}.16k.wav`);
    try {
      this.update(id, { stage: 'validating', progress: 0.02 });
      const probe = await this.audio.probe(input);
      if (!probe.hasAudio) throw new HttpError(422, 'NO_AUDIO_STREAM', 'The file does not contain an audio stream.');
      if (probe.durationSec !== null && probe.durationSec < 0.3) throw new HttpError(422, 'EMPTY_AUDIO', 'The recording is too short to contain speech.');

      this.update(id, { stage: 'converting', progress: 0.08 });
      await this.audio.toRecognizerWav(input, wav);

      this.update(id, { stage: 'checking', progress: 0.12 });
      const peak = await this.audio.peakLevelDb(wav);
      if (peak !== null && peak < -55) throw new HttpError(422, 'SILENT_AUDIO', `The recording is silent (peak level ${peak === -Infinity ? '-∞' : peak.toFixed(1)} dB). Check the microphone and record again.`);

      this.update(id, { stage: 'recognizing', progress: 0.15 });
      const result = await this.recognize(wav, (p) => this.update(id, { progress: 0.15 + p * 0.85 }));
      const text = (result.text ?? '').trim();
      this.update(id, {
        status: 'completed',
        stage: text ? 'completed' : 'no-speech',
        progress: 1,
        text,
        words_json: JSON.stringify(result.words ?? []),
        confidence: result.confidence,
        error: text ? null : 'No speech was recognised in the recording.',
        completed_at: new Date().toISOString(),
      });
    } catch (e) {
      const msg = e instanceof HttpError ? e.message : 'Speech recognition failed unexpectedly.';
      if (!(e instanceof HttpError)) console.error('[transcription]', e);
      this.update(id, { status: 'failed', stage: 'failed', error: msg, completed_at: new Date().toISOString() });
    } finally {
      fs.rm(wav, { force: true }, () => undefined);
    }
  }

  getTranscription(id: string) {
    const row = this.db.prepare('SELECT * FROM transcriptions WHERE id = ?').get(id) as Record<string, unknown> | undefined;
    if (!row) throw new HttpError(404, 'TRANSCRIPTION_NOT_FOUND', 'Transcription not found');
    const words = row.words_json ? (JSON.parse(String(row.words_json)) as RecognitionResult['words']) : [];
    return {
      id: row.id,
      audioId: row.audio_id,
      projectId: row.project_id,
      status: row.status,
      stage: row.stage,
      progress: row.progress,
      text: row.text ?? null,
      words,
      lowConfidenceWords: words.filter((w) => w.conf < LOW_CONFIDENCE).map((w) => ({ word: w.word, conf: w.conf, start: w.start })),
      confidence: row.confidence ?? null,
      lowConfidenceThreshold: LOW_CONFIDENCE,
      model: row.model,
      error: row.error ?? null,
      createdAt: row.created_at,
      completedAt: row.completed_at ?? null,
    };
  }
}
