import { useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Keyboard, Mic, Pause, Play, RotateCcw, Square, Trash2, Upload, FileAudio, Send, ArrowRight, RefreshCw } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { AudioDto, SpeechStatus, TranscriptionDto } from '../api/types';
import { useProject } from '../store/projectStore';
import { RequireProject } from '../components/RequireProject';
import { Alert, Badge, Button, Card, PageHeader, Tabs, toast } from '../components/ui';
import { extForMime, recorderSupport, useRecorder } from '../lib/useRecorder';
import { formatBytes, formatDuration } from '../lib/format';

type Tab = 'record' | 'upload' | 'text';
const ACCEPT = ['wav', 'mp3', 'm4a', 'ogg', 'webm'];
const MAX_BYTES = 25 * 1024 * 1024;

const STAGES: Record<string, string> = {
  queued: 'Queued',
  validating: 'Validating audio',
  converting: 'Converting audio (FFmpeg, 16 kHz mono)',
  checking: 'Checking signal level',
  recognizing: 'Recognising speech (local Vosk model)',
  completed: 'Completed',
  'no-speech': 'No speech recognised',
  silent: 'Audio is silent',
  failed: 'Failed',
};

export default function VoiceInput() {
  return (
    <RequireProject title="Voice input">
      <VoiceInputInner />
    </RequireProject>
  );
}

function VoiceInputInner() {
  const [params, setParams] = useSearchParams();
  const tab = (['record', 'upload', 'text'].includes(params.get('tab') ?? '') ? params.get('tab') : 'record') as Tab;
  const setTab = (t: Tab) => setParams({ tab: t }, { replace: true });
  const [speech, setSpeech] = useState<SpeechStatus | null>(null);
  const [speechErr, setSpeechErr] = useState<string | null>(null);
  const [audio, setAudio] = useState<AudioDto | null>(null);
  const [job, setJob] = useState<TranscriptionDto | null>(null);
  const [jobError, setJobError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.speechStatus().then(setSpeech).catch((e) => setSpeechErr(errorMessage(e)));
  }, []);

  const project = useProject((s) => s.project)!;

  /** One pipeline for recordings and uploads: store locally → transcribe → poll. */
  async function submit(file: Blob, filename: string, source: 'recording' | 'upload') {
    setBusy(true);
    setJob(null);
    setJobError(null);
    try {
      const a = await api.voice.upload(file, filename, source, project.id);
      setAudio(a);
      await transcribe(a.id);
    } catch (e) {
      setJobError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function transcribe(audioId: string) {
    setJobError(null);
    setJob(null);
    try {
      const { id } = await api.voice.transcribe(audioId, project.id);
      let t: TranscriptionDto;
      // Poll the local job until it finishes.
      for (;;) {
        t = await api.voice.transcription(id);
        setJob(t);
        if (t.status !== 'processing') break;
        await new Promise((r) => setTimeout(r, 600));
      }
      if (t.status === 'failed') setJobError(t.error ?? 'Transcription failed.');
      else if (t.stage === 'no-speech' || !t.text) setJobError(t.error ?? 'No speech was recognised in the recording.');
    } catch (e) {
      setJobError(errorMessage(e));
    }
  }

  const speechReady = !!speech?.available;

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Voice Input"
        description="Explain how your machine should operate. Recordings and uploaded files go through the same local pipeline: validation, FFmpeg conversion, offline Vosk speech recognition, then your review."
      />
      {speechErr && <Alert tone="err" className="mb-4" title="Speech status unavailable">{speechErr}</Alert>}
      {speech && !speech.available && <SpeechSetup speech={speech} />}

      <div className="mb-4">
        <Tabs<Tab>
          value={tab}
          onChange={setTab}
          items={[
            { id: 'record', label: 'Record', icon: <Mic className="h-4 w-4" /> },
            { id: 'upload', label: 'Upload audio', icon: <Upload className="h-4 w-4" /> },
            { id: 'text', label: 'Type instruction', icon: <Keyboard className="h-4 w-4" /> },
          ]}
        />
      </div>

      {tab === 'record' && <RecordPanel disabled={!speechReady || busy} busy={busy} onSubmit={(b) => submit(b, `recording.${extForMime(b.type)}`, 'recording')} onReset={() => { setJob(null); setJobError(null); setAudio(null); }} />}
      {tab === 'upload' && <UploadPanel disabled={!speechReady || busy} busy={busy} onSubmit={(f) => submit(f, f.name, 'upload')} onReset={() => { setJob(null); setJobError(null); setAudio(null); }} />}
      {tab === 'text' && <TextPanel />}

      {tab !== 'text' && (job || jobError) && (
        <TranscriptionPanel job={job} error={jobError} audio={audio} onRetry={audio ? () => void transcribe(audio.id) : undefined} />
      )}
    </div>
  );
}

function SpeechSetup({ speech }: { speech: SpeechStatus }) {
  return (
    <Alert tone="warn" className="mb-4" title="The local speech recognition engine is not ready, so audio cannot be transcribed">
      <ul className="mt-1 list-disc pl-5">
        {speech.problems.map((p) => <li key={p}>{p}</li>)}
      </ul>
      <div className="mt-2 font-medium text-ink">Setup</div>
      <ol className="list-decimal pl-5">
        {speech.setupInstructions.map((s) => <li key={s}>{s}</li>)}
      </ol>
      <div className="mt-2">You can still type the instruction in the “Type instruction” tab.</div>
    </Alert>
  );
}

function RecordPanel({ disabled, busy, onSubmit, onReset }: { disabled: boolean; busy: boolean; onSubmit: (b: Blob) => void; onReset: () => void }) {
  const r = useRecorder();
  const sup = recorderSupport();
  const statusLabel = busy ? 'Processing' : { ready: 'Ready', requesting: 'Waiting for microphone permission', recording: 'Recording', paused: 'Paused', stopped: 'Recorded', error: 'Failed' }[r.state];
  const tone = r.state === 'recording' ? 'err' : r.state === 'error' ? 'err' : r.state === 'stopped' ? 'ok' : r.state === 'paused' ? 'warn' : 'neutral';

  return (
    <Card title="Record Your Machine Instructions" actions={<Badge tone={tone}>{statusLabel}</Badge>}>
      <p className="mb-4 text-sm text-muted">Explain how your machine should operate. The system will convert your voice into text. Speak in short sentences, for example: “When the start button is pressed, turn on the conveyor motor. When the stop button is pressed, turn off the conveyor motor.”</p>
      {!sup.supported && <Alert tone="err" className="mb-4" title="Recording is not available in this browser">{sup.reason} You can upload an audio file instead.</Alert>}
      {r.error && <Alert tone="err" className="mb-4">{r.error}</Alert>}
      {r.interrupted && <Alert tone="warn" className="mb-4">The microphone stopped during recording (device disconnected or permission revoked). The audio captured up to that point was kept.</Alert>}

      <div className="flex flex-wrap items-center gap-6">
        <div className="flex flex-col items-center gap-2">
          {r.state === 'recording' || r.state === 'paused' ? (
            <button onClick={r.stop} aria-label="Stop recording" className="flex h-20 w-20 items-center justify-center rounded-full border-2 border-err bg-err/10 text-err hover:bg-err/15" data-testid="rec-stop">
              <Square className="h-7 w-7" fill="currentColor" />
            </button>
          ) : (
            <button
              onClick={() => { onReset(); void r.start(); }}
              disabled={!sup.supported || r.state === 'requesting' || busy}
              aria-label="Start recording"
              data-testid="rec-start"
              className="flex h-20 w-20 items-center justify-center rounded-full border-2 border-primary bg-primary-50 text-primary hover:bg-primary-100 disabled:opacity-40"
            >
              <Mic className="h-8 w-8" />
            </button>
          )}
          <span className="text-xs text-muted">{r.state === 'recording' || r.state === 'paused' ? 'Stop' : r.blob ? 'Re-record' : 'Start recording'}</span>
        </div>

        <div className="min-w-[220px] flex-1">
          <div className="flex items-center gap-3">
            {r.state === 'recording' && <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-err" aria-hidden />}
            <span className="font-mono text-2xl tabular-nums" data-testid="rec-time">{formatDuration(r.elapsed)}</span>
          </div>
          <div className="mt-2 h-2 w-full overflow-hidden rounded bg-panel" aria-label="Input level">
            <div className={`h-full ${r.level > 0.9 ? 'bg-warn' : 'bg-ok'} transition-[width] duration-75`} style={{ width: `${Math.round(r.level * 100)}%` }} />
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            {r.state === 'recording' && <Button size="sm" onClick={r.pause} icon={<Pause className="h-3.5 w-3.5" />} data-testid="rec-pause">Pause</Button>}
            {r.state === 'paused' && <Button size="sm" onClick={r.resume} icon={<Play className="h-3.5 w-3.5" />} data-testid="rec-resume">Resume</Button>}
          </div>
        </div>
      </div>

      {r.blob && r.url && (
        <div className="mt-5 rounded-md border border-line bg-panel p-3">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-sm">
            <span className="flex items-center gap-2"><FileAudio className="h-4 w-4 text-muted" /> Recording · {formatDuration(r.elapsed)} · {formatBytes(r.blob.size)} · {r.blob.type.split(';')[0]}</span>
            <div className="flex gap-2">
              <Button size="sm" onClick={() => { onReset(); r.reset(); }} icon={<Trash2 className="h-3.5 w-3.5" />}>Delete</Button>
              <Button size="sm" onClick={() => { onReset(); void r.start(); }} icon={<RotateCcw className="h-3.5 w-3.5" />}>Re-record</Button>
              <Button size="sm" variant="primary" disabled={disabled} loading={busy} onClick={() => onSubmit(r.blob!)} icon={<Send className="h-3.5 w-3.5" />} data-testid="rec-submit">Submit for transcription</Button>
            </div>
          </div>
          <audio controls src={r.url} className="w-full" data-testid="rec-playback" />
          <p className="mt-2 text-xs text-muted">The recording is stored only in local application storage on this computer.</p>
        </div>
      )}
    </Card>
  );
}

function UploadPanel({ disabled, busy, onSubmit, onReset }: { disabled: boolean; busy: boolean; onSubmit: (f: File) => void; onReset: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [duration, setDuration] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);

  function pick(f: File | undefined) {
    onReset();
    setError(null);
    setDuration(null);
    if (!f) return;
    const ext = f.name.split('.').pop()?.toLowerCase() ?? '';
    if (!ACCEPT.includes(ext)) {
      setFile(null);
      setUrl(null);
      setError(`“${f.name}” is not a supported audio format. Supported: ${ACCEPT.map((e) => e.toUpperCase()).join(', ')}.`);
      return;
    }
    if (f.size === 0) {
      setError('The file is empty.');
      return;
    }
    if (f.size > MAX_BYTES) {
      setError(`The file is ${formatBytes(f.size)}. The maximum size is ${formatBytes(MAX_BYTES)}.`);
      return;
    }
    setFile(f);
    setUrl(URL.createObjectURL(f));
  }

  return (
    <Card title="Upload an existing recording">
      <div
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files[0]); }}
        className={`flex flex-col items-center justify-center rounded-md border-2 border-dashed px-6 py-8 text-center ${over ? 'border-primary bg-primary-50' : 'border-line'}`}
      >
        <Upload className="mb-2 h-6 w-6 text-muted" />
        <div className="text-sm">Drag and drop an audio file here, or</div>
        <Button size="sm" className="mt-2" onClick={() => input.current?.click()}>Browse files</Button>
        <input ref={input} type="file" className="hidden" accept={ACCEPT.map((e) => '.' + e).join(',')} onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ''; }} data-testid="upload-input" />
        <div className="mt-2 text-xs text-muted">WAV, MP3, M4A, OGG, WebM · up to 25 MB · converted locally with FFmpeg</div>
      </div>
      {error && <Alert tone="err" className="mt-3">{error}</Alert>}
      {file && url && (
        <div className="mt-4 rounded-md border border-line bg-panel p-3">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-sm">
            <span className="flex min-w-0 items-center gap-2"><FileAudio className="h-4 w-4 shrink-0 text-muted" /><span className="truncate font-medium">{file.name}</span><span className="text-muted">· {formatBytes(file.size)} · {duration ? formatDuration(duration) : 'duration unknown'}</span></span>
            <div className="flex gap-2">
              <Button size="sm" onClick={() => { setFile(null); setUrl(null); onReset(); }} icon={<Trash2 className="h-3.5 w-3.5" />}>Remove</Button>
              <Button size="sm" onClick={() => input.current?.click()}>Upload another file</Button>
              <Button size="sm" variant="primary" disabled={disabled} loading={busy} onClick={() => onSubmit(file)} icon={<Send className="h-3.5 w-3.5" />} data-testid="upload-submit">Submit for transcription</Button>
            </div>
          </div>
          <audio controls src={url} className="w-full" onLoadedMetadata={(e) => Number.isFinite(e.currentTarget.duration) && setDuration(e.currentTarget.duration)} />
        </div>
      )}
    </Card>
  );
}

function TranscriptionPanel({ job, error, audio, onRetry }: { job: TranscriptionDto | null; error: string | null; audio: AudioDto | null; onRetry?: () => void }) {
  const nav = useNavigate();
  const { project, setProject } = useProject();
  const [text, setText] = useState('');
  const [reviewed, setReviewed] = useState(false);
  const [saving, setSaving] = useState(false);
  const completed = job?.status === 'completed' && job.stage === 'completed' && !!job.text;

  useEffect(() => {
    if (completed) {
      setText(job!.text ?? '');
      setReviewed(false);
    }
  }, [completed, job?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const low = job?.lowConfidenceWords ?? [];
  const needsReview = completed && low.length > 0;

  async function use() {
    if (!project) return;
    setSaving(true);
    try {
      const p = await api.projects.update(project.id, {
        transcription: job?.text ?? null,
        originalInstruction: text.trim(),
        inputMethod: audio?.source === 'upload' ? 'upload' : 'voice',
        audioId: audio?.id ?? null,
      });
      setProject(p);
      toast.ok('Transcription saved to the project');
      nav('/analysis');
    } catch (e) {
      toast.err(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card className="mt-5" title="Transcription" actions={job && <Badge tone={job.status === 'completed' ? 'ok' : job.status === 'failed' ? 'err' : 'blue'}>{job.status === 'processing' ? 'Processing' : job.status === 'completed' ? 'Completed' : 'Failed'}</Badge>}>
      {job?.status === 'processing' && (
        <div data-testid="transcription-progress">
          <div className="mb-1 flex justify-between text-sm"><span>{STAGES[job.stage] ?? job.stage}</span><span className="tabular-nums text-muted">{Math.round(job.progress * 100)}%</span></div>
          <div className="h-2 overflow-hidden rounded bg-panel"><div className="h-full bg-primary transition-[width]" style={{ width: `${Math.max(3, job.progress * 100)}%` }} /></div>
        </div>
      )}
      {error && (
        <Alert tone="err" title={job?.stage === 'no-speech' ? 'No speech was recognised' : /silent/i.test(error) ? 'The audio is silent' : 'Transcription failed'}>
          {error}
          {onRetry && <div className="mt-2"><Button size="sm" onClick={onRetry} icon={<RefreshCw className="h-3.5 w-3.5" />}>Retry transcription</Button></div>}
        </Alert>
      )}
      {completed && (
        <div className="space-y-3" data-testid="transcription-result">
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
            <span>Engine: Vosk (offline)</span>
            <span>Model: {job!.model}</span>
            {job!.confidence !== null && <span>Average word confidence: {(job!.confidence * 100).toFixed(0)}%</span>}
            {audio?.durationSec ? <span>Audio: {formatDuration(audio.durationSec)}</span> : null}
          </div>
          <div>
            <div className="label">Recognised text {low.length > 0 && <span className="font-normal text-muted">— words below {(job!.lowConfidenceThreshold * 100).toFixed(0)}% confidence are highlighted</span>}</div>
            <p className="rounded-md border border-line bg-panel px-3 py-2 text-sm leading-6" data-testid="recognized-text">
              {job!.words.length
                ? job!.words.map((w, i) => (
                    <span key={i}>
                      <span className={w.conf < job!.lowConfidenceThreshold ? 'rounded bg-warn/20 px-0.5 underline decoration-warn decoration-dotted' : ''} title={`confidence ${(w.conf * 100).toFixed(0)}%`}>{w.word}</span>{' '}
                    </span>
                  ))
                : job!.text}
            </p>
          </div>
          <div>
            <label className="label" htmlFor="tx">Review and correct the text</label>
            <textarea id="tx" className="input min-h-[110px] font-mono text-[13px]" value={text} onChange={(e) => setText(e.target.value)} data-testid="transcription-edit" />
            <p className="help">Speech recognition can mishear device names and numbers. Check every tag name, time and count before continuing. Punctuation helps: end each rule with a full stop.</p>
          </div>
          {needsReview && (
            <label className="flex items-start gap-2 rounded-md border border-warn/30 bg-warn/5 px-3 py-2 text-sm">
              <input type="checkbox" className="mt-0.5" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} data-testid="confirm-review" />
              <span>I have checked the low-confidence words ({low.map((w) => `“${w.word}”`).join(', ')}) and corrected them where necessary.</span>
            </label>
          )}
          <div className="flex flex-wrap justify-end gap-2">
            {onRetry && <Button onClick={onRetry} icon={<RefreshCw className="h-4 w-4" />}>Retry transcription</Button>}
            <Button variant="primary" disabled={!text.trim() || (needsReview && !reviewed)} loading={saving} onClick={use} icon={<ArrowRight className="h-4 w-4" />} data-testid="use-transcription">
              Use this text
            </Button>
          </div>
        </div>
      )}
    </Card>
  );
}

function TextPanel() {
  const nav = useNavigate();
  const { project, setProject } = useProject();
  const [text, setText] = useState(project?.originalInstruction ?? '');
  const [saving, setSaving] = useState(false);
  const examples = [
    'When the start button is pressed, turn on the conveyor motor. When the stop button is pressed, turn off the conveyor motor.',
    'Start the pump only when the safety guard is closed. Stop the pump when the stop button is pressed.',
    'Turn on the conveyor when sensor A or sensor B is activated.',
    'When the start button is pressed, start the pump after 5 seconds. When the stop button is pressed, stop the pump.',
  ];
  async function use() {
    if (!project) return;
    setSaving(true);
    try {
      const p = await api.projects.update(project.id, { originalInstruction: text.trim(), inputMethod: 'text' });
      setProject(p);
      nav('/analysis');
    } catch (e) {
      toast.err(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }
  return (
    <Card title="Type the machine instruction">
      <textarea className="input min-h-[150px] font-mono text-[13px]" maxLength={10000} value={text} onChange={(e) => setText(e.target.value)} placeholder="When the start button is pressed, turn on the conveyor motor. …" data-testid="text-instruction" />
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-muted">{text.length} / 10,000 characters</span>
        <Button variant="primary" disabled={!text.trim()} loading={saving} onClick={use} icon={<ArrowRight className="h-4 w-4" />} data-testid="text-continue">Continue to analysis</Button>
      </div>
      <div className="mt-4">
        <div className="label">Examples of supported phrasing</div>
        <ul className="space-y-1">
          {examples.map((e) => (
            <li key={e}><button className="text-left text-sm text-primary hover:underline" onClick={() => setText(e)}>{e}</button></li>
          ))}
        </ul>
      </div>
    </Card>
  );
}
