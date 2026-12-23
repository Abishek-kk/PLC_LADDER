import { useCallback, useEffect, useRef, useState } from 'react';

export type RecState = 'ready' | 'requesting' | 'recording' | 'paused' | 'stopped' | 'error';

const MIME_CANDIDATES = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/ogg', 'audio/mp4'];

export function extForMime(mime: string): string {
  if (mime.includes('webm')) return 'webm';
  if (mime.includes('ogg')) return 'ogg';
  if (mime.includes('mp4') || mime.includes('m4a') || mime.includes('aac')) return 'm4a';
  return 'webm';
}

export function recorderSupport(): { supported: boolean; reason?: string } {
  if (typeof window === 'undefined') return { supported: false, reason: 'No browser environment.' };
  if (!window.isSecureContext) return { supported: false, reason: 'Microphone access requires a secure context. Open the app at http://localhost or http://127.0.0.1.' };
  if (!navigator.mediaDevices?.getUserMedia) return { supported: false, reason: 'This browser does not provide microphone access (getUserMedia).' };
  if (typeof MediaRecorder === 'undefined') return { supported: false, reason: 'This browser does not support audio recording (MediaRecorder).' };
  if (!MIME_CANDIDATES.some((m) => MediaRecorder.isTypeSupported(m))) return { supported: false, reason: 'This browser cannot record in a format the local converter accepts (WebM, Ogg or MP4 audio).' };
  return { supported: true };
}

/** Browser audio recording with pause/resume, elapsed time and an input level meter. */
export function useRecorder() {
  const [state, setState] = useState<RecState>('ready');
  const [error, setError] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [interrupted, setInterrupted] = useState(false);

  const rec = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const chunks = useRef<Blob[]>([]);
  const ctx = useRef<AudioContext | null>(null);
  const raf = useRef<number>(0);
  const tick = useRef<ReturnType<typeof setInterval> | null>(null);
  const startedAt = useRef(0);
  const accumulated = useRef(0);

  const cleanupStream = useCallback(() => {
    cancelAnimationFrame(raf.current);
    if (tick.current) clearInterval(tick.current);
    tick.current = null;
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    void ctx.current?.close().catch(() => undefined);
    ctx.current = null;
    setLevel(0);
  }, []);

  useEffect(() => () => cleanupStream(), [cleanupStream]);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);

  const runTimer = () => {
    startedAt.current = performance.now();
    if (tick.current) clearInterval(tick.current);
    tick.current = setInterval(() => setElapsed(accumulated.current + (performance.now() - startedAt.current) / 1000), 200);
  };
  const pauseTimer = () => {
    accumulated.current += (performance.now() - startedAt.current) / 1000;
    if (tick.current) clearInterval(tick.current);
    tick.current = null;
    setElapsed(accumulated.current);
  };

  const start = useCallback(async () => {
    const sup = recorderSupport();
    if (!sup.supported) {
      setError(sup.reason!);
      setState('error');
      return;
    }
    setError(null);
    setInterrupted(false);
    setBlob(null);
    setUrl(null);
    setElapsed(0);
    accumulated.current = 0;
    chunks.current = [];
    setState('requesting');
    let s: MediaStream;
    try {
      s = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    } catch (e) {
      const name = (e as DOMException)?.name;
      setError(
        name === 'NotAllowedError' || name === 'SecurityError'
          ? 'Microphone permission was denied. Allow microphone access for this site in the browser settings, or upload an audio file instead.'
          : name === 'NotFoundError' || name === 'OverconstrainedError'
            ? 'No microphone was found. Connect a microphone or upload an audio file instead.'
            : name === 'NotReadableError'
              ? 'The microphone is in use by another application or could not be started.'
              : 'The microphone could not be started.',
      );
      setState('error');
      return;
    }
    stream.current = s;
    const mime = MIME_CANDIDATES.find((m) => MediaRecorder.isTypeSupported(m))!;
    const r = new MediaRecorder(s, { mimeType: mime });
    rec.current = r;
    r.ondataavailable = (ev) => ev.data.size > 0 && chunks.current.push(ev.data);
    r.onstop = () => {
      const b = new Blob(chunks.current, { type: r.mimeType || mime });
      cleanupStream();
      if (b.size < 1500 || accumulated.current < 0.5) {
        setError('The recording is empty or too short. Record at least one complete sentence.');
        setState('error');
        return;
      }
      setBlob(b);
      setUrl(URL.createObjectURL(b));
      setState('stopped');
    };
    r.onerror = () => {
      setError('Recording failed in the browser.');
      setState('error');
      cleanupStream();
    };
    // Interruption: device unplugged or permission revoked mid-recording.
    s.getAudioTracks().forEach((t) =>
      t.addEventListener('ended', () => {
        if (rec.current && rec.current.state !== 'inactive') {
          setInterrupted(true);
          pauseTimer();
          rec.current.stop();
        }
      }),
    );

    // Level meter
    try {
      const ac = new AudioContext();
      ctx.current = ac;
      const src = ac.createMediaStreamSource(s);
      const an = ac.createAnalyser();
      an.fftSize = 1024;
      src.connect(an);
      const buf = new Uint8Array(an.fftSize);
      const loop = () => {
        an.getByteTimeDomainData(buf);
        let peak = 0;
        for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
        setLevel(Math.min(1, peak / 100));
        raf.current = requestAnimationFrame(loop);
      };
      loop();
    } catch {
      /* meter is optional */
    }

    r.start(250);
    runTimer();
    setState('recording');
  }, [cleanupStream]);

  const pause = useCallback(() => {
    if (rec.current?.state === 'recording') {
      rec.current.pause();
      pauseTimer();
      setState('paused');
    }
  }, []);
  const resume = useCallback(() => {
    if (rec.current?.state === 'paused') {
      rec.current.resume();
      runTimer();
      setState('recording');
    }
  }, []);
  const stop = useCallback(() => {
    const r = rec.current;
    if (!r || r.state === 'inactive') return;
    if (r.state === 'recording') pauseTimer();
    r.stop();
  }, []);
  const reset = useCallback(() => {
    if (rec.current && rec.current.state !== 'inactive') {
      rec.current.onstop = null;
      rec.current.stop();
    }
    cleanupStream();
    setBlob(null);
    setUrl(null);
    setElapsed(0);
    accumulated.current = 0;
    setError(null);
    setInterrupted(false);
    setState('ready');
  }, [cleanupStream]);

  return { state, error, elapsed, level, blob, url, interrupted, start, pause, resume, stop, reset };
}
