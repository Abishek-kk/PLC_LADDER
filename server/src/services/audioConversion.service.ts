/**
 * Local audio conversion with FFmpeg / FFprobe.
 * Arguments are always passed as an array (no shell), so file names cannot inject commands.
 */
import { execFile } from 'node:child_process';
import type { AppConfig } from '../config';
import { HttpError } from '../utils/errorHandler';

function run(cmd: string, args: string[], timeoutMs = 120_000): Promise<{ stdout: string; stderr: string }> {
  return new Promise((resolve, reject) => {
    execFile(cmd, args, { timeout: timeoutMs, maxBuffer: 16 * 1024 * 1024, windowsHide: true }, (err, stdout, stderr) => {
      if (err) reject(Object.assign(err, { stdout, stderr }));
      else resolve({ stdout, stderr });
    });
  });
}

export interface ProbeResult {
  durationSec: number | null;
  hasAudio: boolean;
  codec: string | null;
}

export class AudioConversionService {
  constructor(private config: AppConfig) {}

  async isFfmpegAvailable(): Promise<{ ffmpeg: boolean; ffprobe: boolean; version: string | null }> {
    let version: string | null = null;
    let ffmpeg = false;
    let ffprobe = false;
    try {
      const r = await run(this.config.ffmpegPath, ['-version'], 10_000);
      ffmpeg = true;
      version = r.stdout.split('\n')[0].replace(/^ffmpeg version\s+/, '').split(' ')[0] || null;
    } catch {
      /* unavailable */
    }
    try {
      await run(this.config.ffprobePath, ['-version'], 10_000);
      ffprobe = true;
    } catch {
      /* unavailable */
    }
    return { ffmpeg, ffprobe, version };
  }

  /** Inspect a file. Throws HttpError for corrupted / non-audio content. */
  async probe(filePath: string): Promise<ProbeResult> {
    let out: string;
    try {
      out = (await run(this.config.ffprobePath, ['-v', 'error', '-show_entries', 'format=duration:stream=codec_type,codec_name', '-of', 'json', filePath], 30_000)).stdout;
    } catch (e) {
      const err = e as NodeJS.ErrnoException;
      if (err.code === 'ENOENT') throw new HttpError(503, 'FFMPEG_UNAVAILABLE', 'FFprobe is not installed or not on PATH. Install FFmpeg to process audio.');
      throw new HttpError(422, 'CORRUPTED_AUDIO', 'The audio file could not be decoded. It may be corrupted or incomplete.');
    }
    const json = JSON.parse(out || '{}') as { format?: { duration?: string }; streams?: Array<{ codec_type?: string; codec_name?: string }> };
    const audio = (json.streams ?? []).find((s) => s.codec_type === 'audio');
    const d = json.format?.duration ? parseFloat(json.format.duration) : NaN;
    return { durationSec: Number.isFinite(d) ? d : null, hasAudio: !!audio, codec: audio?.codec_name ?? null };
  }

  /** Convert any supported input to 16 kHz mono 16-bit PCM WAV, as required by the Vosk model. */
  async toRecognizerWav(input: string, output: string): Promise<void> {
    try {
      await run(this.config.ffmpegPath, ['-hide_banner', '-loglevel', 'error', '-y', '-i', input, '-vn', '-ac', '1', '-ar', '16000', '-sample_fmt', 's16', '-f', 'wav', output], 180_000);
    } catch (e) {
      const err = e as NodeJS.ErrnoException & { stderr?: string };
      if (err.code === 'ENOENT') throw new HttpError(503, 'FFMPEG_UNAVAILABLE', 'FFmpeg is not installed or not on PATH.');
      throw new HttpError(422, 'CONVERSION_FAILED', 'The audio could not be converted. It may be corrupted or use an unsupported codec.');
    }
  }

  /** Peak level in dBFS (FFmpeg volumedetect). Used to detect silent recordings. */
  async peakLevelDb(wavPath: string): Promise<number | null> {
    try {
      const r = await run(this.config.ffmpegPath, ['-hide_banner', '-nostats', '-i', wavPath, '-af', 'volumedetect', '-f', 'null', '-'], 120_000);
      const m = r.stderr.match(/max_volume:\s*(-?[\d.]+|-inf) dB/);
      if (!m) return null;
      return m[1] === '-inf' ? -Infinity : parseFloat(m[1]);
    } catch {
      return null;
    }
  }
}
