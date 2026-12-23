/**
 * Audio file validation: extension whitelist, declared MIME type and file signature (magic bytes).
 * The content is checked again by FFprobe before conversion (corrupted files are rejected there).
 */
import fs from 'node:fs';
import { HttpError } from './errorHandler';

export interface AudioFormat {
  ext: string;
  label: string;
  mimes: string[];
  signature: (b: Buffer) => boolean;
}

export const AUDIO_FORMATS: AudioFormat[] = [
  { ext: 'wav', label: 'WAV', mimes: ['audio/wav', 'audio/x-wav', 'audio/wave', 'audio/vnd.wave'], signature: (b) => b.toString('ascii', 0, 4) === 'RIFF' && b.toString('ascii', 8, 12) === 'WAVE' },
  { ext: 'mp3', label: 'MP3', mimes: ['audio/mpeg', 'audio/mp3'], signature: (b) => b.toString('ascii', 0, 3) === 'ID3' || (b[0] === 0xff && (b[1] & 0xe0) === 0xe0) },
  { ext: 'm4a', label: 'M4A', mimes: ['audio/mp4', 'audio/x-m4a', 'audio/m4a', 'audio/aac', 'video/mp4'], signature: (b) => b.toString('ascii', 4, 8) === 'ftyp' },
  { ext: 'ogg', label: 'OGG', mimes: ['audio/ogg', 'application/ogg', 'audio/opus', 'video/ogg'], signature: (b) => b.toString('ascii', 0, 4) === 'OggS' },
  { ext: 'webm', label: 'WebM', mimes: ['audio/webm', 'video/webm'], signature: (b) => b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3 },
];

export const SUPPORTED_EXTENSIONS = AUDIO_FORMATS.map((f) => f.ext);

/** Map a browser MIME type (possibly with codecs parameter) to a supported extension. */
export function extensionForMime(mime: string): string | null {
  const base = mime.split(';')[0].trim().toLowerCase();
  return AUDIO_FORMATS.find((f) => f.mimes.includes(base))?.ext ?? null;
}

/**
 * Validate an uploaded file. Returns the detected extension.
 * `originalName` decides the claimed format; the signature must agree with it.
 */
export function validateAudioFile(filePath: string, originalName: string, mime: string): string {
  const extMatch = originalName.toLowerCase().match(/\.([a-z0-9]+)$/);
  let ext = extMatch ? extMatch[1] : extensionForMime(mime);
  if (ext === 'oga' || ext === 'opus') ext = 'ogg';
  if (ext === 'mp4' || ext === 'aac') ext = 'm4a';
  const format = AUDIO_FORMATS.find((f) => f.ext === ext);
  if (!format) {
    throw new HttpError(415, 'UNSUPPORTED_FORMAT', `Unsupported audio format${ext ? ` ".${ext}"` : ''}. Supported formats: ${AUDIO_FORMATS.map((f) => f.label).join(', ')}.`);
  }
  const stat = fs.statSync(filePath);
  if (stat.size === 0) throw new HttpError(400, 'EMPTY_AUDIO', 'The audio file is empty.');
  if (stat.size < 64) throw new HttpError(400, 'EMPTY_AUDIO', 'The audio file is too small to contain speech.');
  const fd = fs.openSync(filePath, 'r');
  const head = Buffer.alloc(16);
  try {
    fs.readSync(fd, head, 0, 16, 0);
  } finally {
    fs.closeSync(fd);
  }
  if (!format.signature(head)) {
    const actual = AUDIO_FORMATS.find((f) => f.signature(head));
    throw new HttpError(
      415,
      'FORMAT_MISMATCH',
      actual
        ? `The file is named .${ext} but its content is ${actual.label}. Rename it or export it again.`
        : `The file content is not valid ${format.label} audio (it may be corrupted).`,
    );
  }
  return format.ext;
}
