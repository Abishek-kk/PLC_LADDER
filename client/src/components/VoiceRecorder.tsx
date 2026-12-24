import { useState, useRef, useCallback, useEffect } from 'react';
import { Mic, Square, Pause, Play, Trash2 } from 'lucide-react';

interface Props {
  blob: Blob | null;
  onBlobChange: (blob: Blob | null) => void;
}

type RecorderState = 'idle' | 'recording' | 'paused' | 'done';

export default function VoiceRecorder({ blob, onBlobChange }: Props) {
  const [state, setState] = useState<RecorderState>(blob ? 'done' : 'idle');
  const [elapsed, setElapsed] = useState(0);
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [bars, setBars] = useState<number[]>(Array(32).fill(4));

  const mediaRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const animRef = useRef<number | null>(null);
  const streamRef = useRef<MediaStream | null>(null);

  useEffect(() => {
    if (blob) {
      const url = URL.createObjectURL(blob);
      setAudioUrl(url);
      return () => URL.revokeObjectURL(url);
    }
    setAudioUrl(null);
  }, [blob]);

  const cleanup = useCallback(() => {
    if (timerRef.current) clearInterval(timerRef.current);
    if (animRef.current) cancelAnimationFrame(animRef.current);
    streamRef.current?.getTracks().forEach((t) => t.stop());
    mediaRef.current = null;
    analyserRef.current = null;
    streamRef.current = null;
  }, []);

  useEffect(() => () => cleanup(), [cleanup]);

  const startVisualizer = useCallback((stream: MediaStream) => {
    const ctx = new AudioContext();
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 128;
    src.connect(analyser);
    analyserRef.current = analyser;

    const data = new Uint8Array(analyser.frequencyBinCount);
    const draw = () => {
      analyser.getByteFrequencyData(data);
      const newBars = Array.from({ length: 32 }, (_, i) => {
        const idx = Math.floor((i / 32) * data.length);
        return Math.max(4, (data[idx] / 255) * 40);
      });
      setBars(newBars);
      animRef.current = requestAnimationFrame(draw);
    };
    draw();
  }, []);

  const startRecording = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      const recorder = new MediaRecorder(stream, { mimeType: 'audio/webm;codecs=opus' });
      mediaRef.current = recorder;
      chunksRef.current = [];

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };

      recorder.onstop = () => {
        const b = new Blob(chunksRef.current, { type: 'audio/webm' });
        onBlobChange(b);
        setState('done');
        if (animRef.current) cancelAnimationFrame(animRef.current);
        setBars(Array(32).fill(4));
        streamRef.current?.getTracks().forEach((t) => t.stop());
      };

      recorder.start(250);
      setElapsed(0);
      setState('recording');
      startVisualizer(stream);

      timerRef.current = window.setInterval(() => setElapsed((e) => e + 1), 1000);
    } catch {
      alert('Microphone access is required. Please allow microphone permissions and try again.');
    }
  }, [onBlobChange, startVisualizer]);

  const pauseRecording = useCallback(() => {
    mediaRef.current?.pause();
    setState('paused');
    if (timerRef.current) clearInterval(timerRef.current);
  }, []);

  const resumeRecording = useCallback(() => {
    mediaRef.current?.resume();
    setState('recording');
    timerRef.current = window.setInterval(() => setElapsed((e) => e + 1), 1000);
  }, []);

  const stopRecording = useCallback(() => {
    if (timerRef.current) clearInterval(timerRef.current);
    mediaRef.current?.stop();
  }, []);

  const discard = useCallback(() => {
    cleanup();
    onBlobChange(null);
    setElapsed(0);
    setState('idle');
  }, [cleanup, onBlobChange]);

  const formatTime = (s: number) => {
    const m = Math.floor(s / 60);
    const sec = s % 60;
    return `${m}:${sec.toString().padStart(2, '0')}`;
  };

  if (state === 'done' && blob) {
    return (
      <div className="card p-6">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-full bg-success/10 text-success">
              <Mic className="h-5 w-5" />
            </div>
            <div>
              <p className="text-sm font-semibold text-ink">Recording complete</p>
              <p className="text-xs text-muted">{formatTime(elapsed)} recorded</p>
            </div>
          </div>
          <button onClick={discard} className="btn-secondary text-xs px-3 py-1.5" title="Discard recording">
            <Trash2 className="h-3.5 w-3.5" />
            Discard
          </button>
        </div>
        {audioUrl && <audio controls src={audioUrl} className="w-full h-10" preload="metadata" />}
      </div>
    );
  }

  if (state === 'recording' || state === 'paused') {
    return (
      <div className="card p-6">
        <div className="flex flex-col items-center gap-5">
          {/* Visualizer */}
          <div className="flex items-end justify-center gap-[3px] h-12 w-full max-w-md">
            {bars.map((h, i) => (
              <div
                key={i}
                className={`w-1.5 rounded-full transition-all duration-75 ${
                  state === 'paused' ? 'bg-warning/40' : 'bg-primary'
                }`}
                style={{ height: `${h}px` }}
              />
            ))}
          </div>

          {/* Timer and status */}
          <div className="text-center">
            <p className="text-3xl font-mono font-semibold text-ink tabular-nums">{formatTime(elapsed)}</p>
            <div className="mt-1 flex items-center justify-center gap-2">
              <span
                className={`inline-block h-2 w-2 rounded-full ${
                  state === 'paused' ? 'bg-warning' : 'bg-error animate-recording'
                }`}
              />
              <span className="text-xs font-medium text-muted">
                {state === 'paused' ? 'Paused' : 'Recording'}
              </span>
            </div>
          </div>

          {/* Controls */}
          <div className="flex items-center gap-3">
            {state === 'recording' ? (
              <button onClick={pauseRecording} className="btn-secondary">
                <Pause className="h-4 w-4" />
                Pause
              </button>
            ) : (
              <button onClick={resumeRecording} className="btn-secondary">
                <Play className="h-4 w-4" />
                Resume
              </button>
            )}
            <button onClick={stopRecording} className="btn-primary bg-error hover:bg-red-700">
              <Square className="h-4 w-4" />
              Stop
            </button>
          </div>
        </div>
      </div>
    );
  }

  // Idle state
  return (
    <div className="card p-10">
      <div className="flex flex-col items-center gap-4">
        <button
          onClick={startRecording}
          className="group flex h-20 w-20 items-center justify-center rounded-full bg-primary text-white shadow-elevated transition-all duration-300 hover:scale-105 hover:shadow-glow active:scale-95"
        >
          <Mic className="h-8 w-8 transition-transform group-hover:scale-110" />
        </button>
        <div className="text-center">
          <p className="text-sm font-semibold text-ink">Click to start recording</p>
          <p className="mt-1 text-xs text-muted">
            Speak clearly into your microphone
          </p>
        </div>
      </div>
    </div>
  );
}
