import { useState, useCallback } from 'react';
import { Waves, Cpu, Zap } from 'lucide-react';
import AudioUpload from './components/AudioUpload';
import VoiceRecorder from './components/VoiceRecorder';
import TranscriptionResult from './components/TranscriptionResult';
import LadderDiagram, { type DiagramData } from './components/LadderDiagram';
import ComponentsPanel from './components/ComponentsPanel';
import ValidationPanel from './components/ValidationPanel';
import MemoryPanel, { type MemoryMap } from './components/MemoryPanel';
import TimersPanel, { type TimerTable } from './components/TimersPanel';

type InputMode = 'upload' | 'record';

interface TranscriptionData {
  text: string;
  corrected_text?: string;
  corrections?: { original: string; suggested: string; position: number }[];
  has_corrections?: boolean;
  segments: { start: number; end: number; text: string }[];
  language: string;
  duration: number;
  model: string;
}

interface LadderResult {
  program: {
    title: string;
    rungs: unknown[];
    all_inputs: { name: string; type: string; address: string; description: string }[];
    all_outputs: { name: string; type: string; address: string; description: string }[];
    issues: { message: string; severity: string; suggestion: string }[];
  };
  diagram: DiagramData;
  ir_validation?: { status: string; withheld: Record<string, string> };
  ladder_validation?: { checked_rungs: number };
  timers_counters?: TimerTable;
  memory?: MemoryMap;
  parsed_sentences: {
    original: string;
    inputs: { name: string; original: string }[];
    outputs: { name: string; original: string }[];
    actions: { type: string; original: string }[];
    logic_operators: string[];
    is_ambiguous: boolean;
    ambiguity_reason: string;
  }[];
}

const PIPELINE_STEPS = [
  'Preprocessing text...',
  'Recognizing components...',
  'Parsing instructions...',
  'Extracting logic conditions...',
  'Building intermediate representation...',
  'Validating logic...',
  'Generating ladder diagram...',
];

export default function App() {
  const [mode, setMode] = useState<InputMode>('upload');
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [recordedBlob, setRecordedBlob] = useState<Blob | null>(null);
  const [transcription, setTranscription] = useState<TranscriptionData | null>(null);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [ladderResult, setLadderResult] = useState<LadderResult | null>(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [pipelineStep, setPipelineStep] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const handleTranscribe = useCallback(async () => {
    const source = mode === 'upload' ? audioFile : recordedBlob;
    if (!source) return;

    setIsTranscribing(true);
    setError(null);
    setTranscription(null);
    setLadderResult(null);

    const formData = new FormData();
    if (source instanceof File) {
      formData.append('audio', source);
    } else {
      formData.append('audio', source, 'recording.webm');
    }

    try {
      const res = await fetch('/api/transcribe', { method: 'POST', body: formData });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail || `Server error (${res.status})`);
      }
      const data: TranscriptionData = await res.json();
      if (!data.text) {
        throw new Error('No speech detected in the audio. Please try again with clearer audio.');
      }
      setTranscription(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'An unexpected error occurred');
    } finally {
      setIsTranscribing(false);
    }
  }, [mode, audioFile, recordedBlob]);

  const handleGenerateLadder = useCallback(async (text: string) => {
    setIsGenerating(true);
    setError(null);
    setLadderResult(null);
    setPipelineStep(0);

    const stepInterval = setInterval(() => {
      setPipelineStep((s) => Math.min(s + 1, PIPELINE_STEPS.length - 1));
    }, 400);

    try {
      const res = await fetch('/api/generate-ladder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail || `Server error (${res.status})`);
      }
      const data: LadderResult = await res.json();
      setLadderResult(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Ladder generation failed');
    } finally {
      clearInterval(stepInterval);
      setIsGenerating(false);
    }
  }, []);

  const handleReset = useCallback(() => {
    setTranscription(null);
    setLadderResult(null);
    setError(null);
  }, []);

  const hasAudio = mode === 'upload' ? audioFile !== null : recordedBlob !== null;

  return (
    <div className="min-h-screen bg-bg">
      {/* Header */}
      <header className="border-b border-border bg-surface/80 backdrop-blur-sm sticky top-0 z-50">
        <div className="mx-auto max-w-5xl px-4 sm:px-6 lg:px-8">
          <div className="flex h-16 items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary text-white">
              <Waves className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-ink">PLC Voice Logic</h1>
              <p className="text-xs text-muted">Voice → Text → Ladder Logic</p>
            </div>
            <div className="ml-auto flex items-center gap-4 text-xs text-muted">
              <span className="hidden sm:inline-flex items-center gap-1.5">
                <Cpu className="h-3.5 w-3.5" />
                Whisper STT
              </span>
              <span className="hidden sm:inline-flex items-center gap-1.5">
                <Zap className="h-3.5 w-3.5" />
                Rule-Based Engine
              </span>
            </div>
          </div>
        </div>
      </header>

      {/* Main */}
      <main className="mx-auto max-w-5xl px-4 sm:px-6 lg:px-8 py-8 space-y-8">
        {/* Mode Selector */}
        <div className="flex justify-center">
          <div className="inline-flex rounded-lg border border-border bg-surface p-1 shadow-card">
            <button
              onClick={() => { setMode('upload'); setError(null); }}
              className={`rounded-md px-5 py-2 text-sm font-medium transition-all duration-200 ${
                mode === 'upload'
                  ? 'bg-primary text-white shadow-card'
                  : 'text-muted hover:text-ink'
              }`}
            >
              Upload Audio
            </button>
            <button
              onClick={() => { setMode('record'); setError(null); }}
              className={`rounded-md px-5 py-2 text-sm font-medium transition-all duration-200 ${
                mode === 'record'
                  ? 'bg-primary text-white shadow-card'
                  : 'text-muted hover:text-ink'
              }`}
            >
              Record Voice
            </button>
          </div>
        </div>

        {/* Audio Input */}
        <div>
          {mode === 'upload' ? (
            <AudioUpload file={audioFile} onFileChange={setAudioFile} />
          ) : (
            <VoiceRecorder blob={recordedBlob} onBlobChange={setRecordedBlob} />
          )}
        </div>

        {/* Error */}
        {error && (
          <div className="rounded-lg border border-error/20 bg-error/5 px-4 py-3 text-sm text-error">
            {error}
          </div>
        )}

        {/* Transcribe Button */}
        {!transcription && (
          <div className="flex justify-center">
            <button
              onClick={handleTranscribe}
              disabled={!hasAudio || isTranscribing}
              className="btn-primary text-base px-8 py-3"
            >
              {isTranscribing ? (
                <>
                  <svg className="h-5 w-5 animate-spin" viewBox="0 0 24 24" fill="none">
                    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                  </svg>
                  Processing with Whisper...
                </>
              ) : (
                'Convert Voice to Text'
              )}
            </button>
          </div>
        )}

        {/* Transcribing indicator */}
        {isTranscribing && (
          <div className="card p-6">
            <div className="flex flex-col items-center gap-4">
              <div className="flex items-center gap-1.5">
                {Array.from({ length: 5 }).map((_, i) => (
                  <div
                    key={i}
                    className="w-1 rounded-full bg-primary"
                    style={{ animation: `waveform 1.2s ease-in-out ${i * 0.15}s infinite`, height: '8px' }}
                  />
                ))}
              </div>
              <p className="text-sm font-medium text-ink">Transcribing audio...</p>
            </div>
          </div>
        )}

        {/* Transcription Result */}
        {transcription && (
          <TranscriptionResult
            data={transcription}
            onReset={handleReset}
            onGenerateLadder={handleGenerateLadder}
            isGenerating={isGenerating}
          />
        )}

        {/* Pipeline Processing Status */}
        {isGenerating && (
          <div className="card p-6">
            <h3 className="text-sm font-semibold text-ink mb-4">Processing Pipeline</h3>
            <div className="space-y-2">
              {PIPELINE_STEPS.map((step, i) => (
                <div key={i} className="flex items-center gap-3">
                  <div className={`h-2 w-2 rounded-full transition-colors ${
                    i < pipelineStep ? 'bg-success' : i === pipelineStep ? 'bg-primary animate-pulse' : 'bg-border'
                  }`} />
                  <span className={`text-xs transition-colors ${
                    i <= pipelineStep ? 'text-ink' : 'text-muted'
                  }`}>
                    {step}
                  </span>
                  {i < pipelineStep && <span className="text-[10px] text-success font-medium">Done</span>}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Ladder Result */}
        {ladderResult && (
          <div className="space-y-6">
            {/* Validation */}
            <ValidationPanel
              issues={ladderResult.program.issues}
              rungCount={ladderResult.program.rungs.length}
              incomplete={ladderResult.ir_validation !== undefined && ladderResult.ir_validation.status !== 'valid'}
              withheld={Object.keys(ladderResult.ir_validation?.withheld ?? {})}
            />

            {/* Components */}
            <ComponentsPanel
              inputs={ladderResult.program.all_inputs.filter((c) => c.type === 'DIGITAL_INPUT')}
              outputs={ladderResult.program.all_outputs}
              parsedSentences={ladderResult.parsed_sentences}
            />

            {/* Times and counts */}
            {ladderResult.timers_counters && <TimersPanel blocks={ladderResult.timers_counters} />}

            {/* Stored states */}
            {ladderResult.memory && <MemoryPanel memory={ladderResult.memory} />}

            {/* Diagram */}
            <LadderDiagram diagram={ladderResult.diagram} checkedRungs={ladderResult.ladder_validation?.checked_rungs} />
          </div>
        )}
      </main>

      {/* Footer */}
      <footer className="border-t border-border bg-surface mt-8">
        <div className="mx-auto max-w-5xl px-4 sm:px-6 lg:px-8 py-6">
          <p className="text-center text-xs text-muted">
            All processing is performed locally. Speech recognition: Whisper. Logic generation: deterministic rule-based engine. Generated logic must be reviewed by qualified personnel before deployment.
          </p>
        </div>
      </footer>
    </div>
  );
}
