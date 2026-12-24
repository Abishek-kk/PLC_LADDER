import { useState, useCallback } from 'react';
import { Waves, Cpu } from 'lucide-react';
import AudioUpload from './components/AudioUpload';
import VoiceRecorder from './components/VoiceRecorder';
import TranscriptionResult from './components/TranscriptionResult';

type InputMode = 'upload' | 'record';

interface TranscriptionData {
  text: string;
  segments: { start: number; end: number; text: string }[];
  language: string;
  duration: number;
  model: string;
}

export default function App() {
  const [mode, setMode] = useState<InputMode>('upload');
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [recordedBlob, setRecordedBlob] = useState<Blob | null>(null);
  const [transcription, setTranscription] = useState<TranscriptionData | null>(null);
  const [isProcessing, setIsProcessing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleTranscribe = useCallback(async () => {
    const source = mode === 'upload' ? audioFile : recordedBlob;
    if (!source) return;

    setIsProcessing(true);
    setError(null);
    setTranscription(null);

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
      setIsProcessing(false);
    }
  }, [mode, audioFile, recordedBlob]);

  const handleReset = useCallback(() => {
    setTranscription(null);
    setError(null);
  }, []);

  const hasAudio = mode === 'upload' ? audioFile !== null : recordedBlob !== null;

  return (
    <div className="min-h-screen bg-bg">
      {/* Header */}
      <header className="border-b border-border bg-surface/80 backdrop-blur-sm sticky top-0 z-50">
        <div className="mx-auto max-w-4xl px-4 sm:px-6 lg:px-8">
          <div className="flex h-16 items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary text-white">
              <Waves className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-ink">Voice to Text</h1>
              <p className="text-xs text-muted">Powered by Whisper Large-v3</p>
            </div>
            <div className="ml-auto flex items-center gap-2 text-xs text-muted">
              <Cpu className="h-3.5 w-3.5" />
              <span>Local Processing</span>
            </div>
          </div>
        </div>
      </header>

      {/* Main */}
      <main className="mx-auto max-w-4xl px-4 sm:px-6 lg:px-8 py-8">
        {/* Mode Selector */}
        <div className="flex justify-center mb-8">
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

        {/* Input Area */}
        <div className="mb-8">
          {mode === 'upload' ? (
            <AudioUpload file={audioFile} onFileChange={setAudioFile} />
          ) : (
            <VoiceRecorder blob={recordedBlob} onBlobChange={setRecordedBlob} />
          )}
        </div>

        {/* Error */}
        {error && (
          <div className="mb-6 rounded-lg border border-error/20 bg-error/5 px-4 py-3 text-sm text-error">
            {error}
          </div>
        )}

        {/* Transcribe Button */}
        {!transcription && (
          <div className="flex justify-center mb-8">
            <button
              onClick={handleTranscribe}
              disabled={!hasAudio || isProcessing}
              className="btn-primary text-base px-8 py-3"
            >
              {isProcessing ? (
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

        {/* Processing Indicator */}
        {isProcessing && (
          <div className="mb-8 card p-6">
            <div className="flex flex-col items-center gap-4">
              <div className="flex items-center gap-1.5">
                {Array.from({ length: 5 }).map((_, i) => (
                  <div
                    key={i}
                    className="w-1 rounded-full bg-primary"
                    style={{
                      animation: `waveform 1.2s ease-in-out ${i * 0.15}s infinite`,
                      height: '8px',
                    }}
                  />
                ))}
              </div>
              <div className="text-center">
                <p className="text-sm font-medium text-ink">Transcribing audio...</p>
                <p className="text-xs text-muted mt-1">
                  This may take a moment depending on the audio length
                </p>
              </div>
            </div>
          </div>
        )}

        {/* Result */}
        {transcription && (
          <TranscriptionResult data={transcription} onReset={handleReset} />
        )}
      </main>

      {/* Footer */}
      <footer className="border-t border-border bg-surface mt-auto">
        <div className="mx-auto max-w-4xl px-4 sm:px-6 lg:px-8 py-6">
          <p className="text-center text-xs text-muted">
            All audio processing is performed locally using OpenAI Whisper Large-v3. No data is sent to external services.
          </p>
        </div>
      </footer>
    </div>
  );
}
