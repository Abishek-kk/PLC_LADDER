/**
 * Speech pipeline tests. These run the real local Vosk engine on spoken audio fixtures
 * (generated offline with the Windows speech synthesiser, then converted with FFmpeg).
 */
import { describe, it, expect, afterAll, beforeAll } from 'vitest';
import request from 'supertest';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { testApp, FIXTURES } from './helpers';

const t = testApp();
const app = t.app;
afterAll(() => t.cleanup());

const fixture = (name: string) => path.join(FIXTURES, name);

async function upload(file: string, endpoint: 'upload' | 'recordings' = 'upload', projectId?: string) {
  const req = request(app).post(`/api/voice/${endpoint}`).attach('audio', fixture(file));
  if (projectId) req.field('projectId', projectId);
  return req;
}

async function transcribe(audioId: string, projectId?: string) {
  const start = await request(app).post('/api/voice/transcribe').send({ audioId, projectId });
  expect(start.status, JSON.stringify(start.body)).toBe(202);
  for (let i = 0; i < 240; i++) {
    const r = await request(app).get(`/api/voice/transcription/${start.body.id}`);
    if (r.body.status !== 'processing') return r.body;
    await new Promise((res) => setTimeout(res, 250));
  }
  throw new Error('transcription did not finish');
}

/** Fail the test if anything in this process tries to open a non-loopback connection. */
function blockNetwork() {
  const original = net.Socket.prototype.connect;
  const attempts: string[] = [];
  net.Socket.prototype.connect = function (this: net.Socket, ...args: unknown[]) {
    const opts = args[0] as { host?: string; path?: string } | number;
    const host = typeof opts === 'object' && opts ? opts.host ?? (opts.path ? 'ipc' : 'localhost') : (args[1] as string) ?? 'localhost';
    if (!['localhost', '127.0.0.1', '::1', 'ipc', '::ffff:127.0.0.1'].includes(String(host))) attempts.push(String(host));
    return original.apply(this, args as never);
  } as typeof original;
  return { attempts, restore: () => (net.Socket.prototype.connect = original) };
}

describe('speech engine status', () => {
  it('reports engine, model and language', async () => {
    const r = await request(app).get('/api/speech/status');
    expect(r.body.engine).toBe('Vosk');
    expect(r.body.available).toBe(true);
    expect(r.body.model.available).toBe(true);
    expect(r.body.model.language).toBe('English (US)');
    expect(r.body.model.location).toBe('speech/models/vosk-model-small-en-us-0.15');
  });
  it('verifies the model by loading it', async () => {
    const r = await request(app).post('/api/speech/verify');
    expect(r.body.model.loadStatus).toBe('verified');
  }, 120_000);
});

describe('transcription pipeline (same for recordings and uploads)', () => {
  let projectId: string;
  beforeAll(async () => {
    projectId = (await request(app).post('/api/projects').send({ projectName: 'Speech test' })).body.id;
  });

  it('WAV upload is transcribed offline with word confidences', async () => {
    const guard = blockNetwork();
    try {
      const up = await upload('start_stop.wav', 'upload', projectId);
      expect(up.status, JSON.stringify(up.body)).toBe(201);
      expect(up.body.durationSec).toBeGreaterThan(5);
      const tr = await transcribe(up.body.id, projectId);
      expect(tr.status).toBe('completed');
      expect(tr.text).toContain('start button is pressed turn on the conveyor motor');
      expect(tr.text).toContain('stop button is pressed turn off the conveyor motor');
      expect(tr.words.length).toBeGreaterThan(10);
      expect(tr.confidence).toBeGreaterThan(0.8);
      expect(tr.model).toBe('vosk-model-small-en-us-0.15');
    } finally {
      guard.restore();
    }
    expect(guard.attempts).toEqual([]);
  }, 90_000);

  it('transcribed text parses into the correct logic (end to end)', async () => {
    const up = await upload('start_stop.wav');
    const tr = await transcribe(up.body.id);
    const a = await request(app).post('/api/instructions/analyze').send({ text: tr.text });
    expect(a.body.canGenerate).toBe(true);
    const c = await request(app).post('/api/instructions/confirm').send({ projectId, text: tr.text, normalized: a.body.normalized });
    expect(c.status).toBe(200);
    expect(c.body.project.stCode).toContain('CONVEYOR_MOTOR := (START_BUTTON OR CONVEYOR_MOTOR) AND NOT STOP_BUTTON;');
  }, 90_000);

  it.each([['start_stop.mp3'], ['start_stop.m4a'], ['start_stop.ogg']])('%s upload is converted and transcribed', async (file) => {
    const up = await upload(file);
    expect(up.status, JSON.stringify(up.body)).toBe(201);
    const tr = await transcribe(up.body.id);
    expect(tr.status).toBe('completed');
    expect(tr.text).toContain('conveyor motor');
  }, 90_000);

  it('browser recording (WebM/Opus) uses the same pipeline', async () => {
    const up = await upload('start_stop.webm', 'recordings', projectId);
    expect(up.status).toBe(201);
    expect(up.body.source).toBe('recording');
    const tr = await transcribe(up.body.id, projectId);
    expect(tr.status).toBe('completed');
    expect(tr.text).toContain('turn off the conveyor motor');
    // Stored locally and playable.
    const audio = await request(app).get(`/api/voice/${up.body.id}/audio`);
    expect(audio.status).toBe(200);
    expect(audio.headers['content-type']).toContain('audio/webm');
  }, 90_000);

  it('silent recording fails with a clear message (no invented text)', async () => {
    const up = await upload('silence.wav', 'recordings');
    expect(up.status).toBe(201);
    const tr = await transcribe(up.body.id);
    expect(tr.status).toBe('failed');
    expect(tr.error).toMatch(/silent/i);
    expect(tr.text).toBeNull();
  }, 60_000);

  it('deletes a recording and its file', async () => {
    const up = await upload('start_stop.ogg');
    expect((await request(app).delete(`/api/voice/${up.body.id}`)).status).toBe(204);
    expect((await request(app).get(`/api/voice/${up.body.id}/audio`)).status).toBe(404);
  });

  it('transcription editing is saved on the project', async () => {
    const edited = 'When the start button is pressed, turn on the conveyor motor.';
    const r = await request(app).put(`/api/projects/${projectId}`).send({ transcription: edited });
    expect(r.body.transcription).toBe(edited);
  });
});

describe('invalid audio', () => {
  it('rejects corrupted audio', async () => {
    const r = await upload('corrupted.wav');
    expect([415, 422]).toContain(r.status);
  });
  it('rejects a truncated WAV that has a valid header', async () => {
    const r = await upload('truncated.wav');
    expect(r.status).toBe(422);
    expect(r.body.error.code).toMatch(/CORRUPTED_AUDIO|NO_AUDIO_STREAM|EMPTY_AUDIO/);
  });
  it('rejects unsupported formats', async () => {
    const r = await upload('notes.txt');
    expect(r.status).toBe(415);
    expect(r.body.error.message).toMatch(/Supported formats: WAV, MP3, M4A, OGG, WebM/);
  });
  it('rejects empty audio', async () => {
    const empty = path.join(t.services.dirs.uploadsTmp, 'empty.wav');
    fs.writeFileSync(empty, '');
    const r = await request(app).post('/api/voice/upload').attach('audio', empty);
    expect(r.status).toBe(400);
    expect(r.body.error.code).toBe('EMPTY_AUDIO');
  });
  it('rejects a request without a file', async () => {
    expect((await request(app).post('/api/voice/upload')).status).toBe(400);
  });
  it('leaves no temporary upload files behind', () => {
    const left = fs.readdirSync(t.services.dirs.uploadsTmp).filter((f) => f !== 'empty.wav');
    expect(left).toEqual([]);
  });
});

describe('incorrect transcription is caught, not converted', () => {
  it('a misheard instruction triggers clarification', async () => {
    // Typical recognition error: "turn off" heard as "turn of".
    const r = await request(app).post('/api/instructions/analyze').send({ text: 'when the stop button is pressed turn of the motor' });
    expect(r.body.canGenerate).toBe(false);
    expect(r.body.issues[0].level).toBe('error');
  });
});

describe('engine unavailable', () => {
  it('missing speech model: status explains setup, transcription refuses', async () => {
    const t2 = testApp({ voskModelPath: path.join(FIXTURES, 'no-such-model') });
    try {
      const st = await request(t2.app).get('/api/speech/status');
      expect(st.body.available).toBe(false);
      expect(st.body.model.available).toBe(false);
      expect(st.body.problems.join(' ')).toMatch(/Speech model not found/);
      expect(st.body.setupInstructions.length).toBeGreaterThan(3);
      const up = await request(t2.app).post('/api/voice/upload').attach('audio', fixture('start_stop.wav'));
      const tr = await request(t2.app).post('/api/voice/transcribe').send({ audioId: up.body.id });
      expect(tr.status).toBe(503);
      expect(tr.body.error.code).toBe('SPEECH_ENGINE_UNAVAILABLE');
      expect(tr.body.error.details.setupInstructions.length).toBeGreaterThan(0);
    } finally {
      t2.cleanup();
    }
  }, 60_000);

  it('speech engine (Python) unavailable', async () => {
    const t3 = testApp({ pythonPath: 'python-does-not-exist-xyz' });
    try {
      const st = await request(t3.app).get('/api/speech/status');
      expect(st.body.available).toBe(false);
      expect(st.body.python.available).toBe(false);
      const up = await request(t3.app).post('/api/voice/upload').attach('audio', fixture('start_stop.wav'));
      expect((await request(t3.app).post('/api/voice/transcribe').send({ audioId: up.body.id })).status).toBe(503);
    } finally {
      t3.cleanup();
    }
  }, 60_000);
});
