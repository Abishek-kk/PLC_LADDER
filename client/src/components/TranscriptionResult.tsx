import { useState, useCallback, useRef } from 'react';
import { Copy, Check, Download, RotateCcw, Pencil, Languages, Clock, Cpu, Zap, AlertTriangle } from 'lucide-react';

interface Segment {
  start: number;
  end: number;
  text: string;
}

interface Correction {
  original: string;
  suggested: string;
  position: number;
}

interface TranscriptionData {
  text: string;
  corrected_text?: string;
  corrections?: Correction[];
  has_corrections?: boolean;
  segments: Segment[];
  language: string;
  duration: number;
  model: string;
}

interface Props {
  data: TranscriptionData;
  onReset: () => void;
  onGenerateLadder: (text: string) => void;
  isGenerating: boolean;
}

export default function TranscriptionResult({ data, onReset, onGenerateLadder, isGenerating }: Props) {
  const [editedText, setEditedText] = useState(data.corrected_text || data.text);
  const [isEditing, setIsEditing] = useState(false);
  const [copied, setCopied] = useState(false);
  const [showOriginal, setShowOriginal] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(editedText);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = editedText;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  }, [editedText]);

  const handleDownload = useCallback(() => {
    const blob = new Blob([editedText], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `transcript-${new Date().toISOString().slice(0, 19).replace(/:/g, '-')}.txt`;
    a.click();
    URL.revokeObjectURL(url);
  }, [editedText]);

  const toggleEdit = useCallback(() => {
    setIsEditing((v) => {
      if (!v) setTimeout(() => textareaRef.current?.focus(), 50);
      return !v;
    });
  }, []);

  const langName = new Intl.DisplayNames(['en'], { type: 'language' });
  let detectedLang: string;
  try {
    detectedLang = langName.of(data.language) || data.language;
  } catch {
    detectedLang = data.language;
  }

  return (
    <div className="space-y-4">
      {/* Meta bar */}
      <div className="flex flex-wrap items-center gap-4 text-xs text-muted">
        <span className="inline-flex items-center gap-1.5">
          <Languages className="h-3.5 w-3.5" />
          {detectedLang}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Clock className="h-3.5 w-3.5" />
          {data.duration}s processing
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Cpu className="h-3.5 w-3.5" />
          {data.model}
        </span>
      </div>

      {/* Correction banner */}
      {data.has_corrections && data.corrections && data.corrections.length > 0 && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-4">
          <div className="flex items-start gap-3">
            <AlertTriangle className="h-4 w-4 text-amber-600 mt-0.5 shrink-0" />
            <div className="flex-1 min-w-0">
              <p className="text-sm font-medium text-amber-800">
                {data.corrections.length} word{data.corrections.length > 1 ? 's' : ''} corrected for PLC vocabulary
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {data.corrections.map((c, i) => (
                  <span key={i} className="inline-flex items-center gap-1.5 rounded-md bg-amber-100 px-2 py-1 text-xs">
                    <span className="line-through text-amber-600">{c.original}</span>
                    <span className="text-amber-800">→</span>
                    <span className="font-medium text-amber-900">{c.suggested}</span>
                  </span>
                ))}
              </div>
              <div className="mt-2 flex items-center gap-3">
                <button
                  onClick={() => setShowOriginal(!showOriginal)}
                  className="text-xs text-amber-700 underline hover:text-amber-900"
                >
                  {showOriginal ? 'Hide' : 'Show'} original text
                </button>
                <button
                  onClick={() => { setEditedText(data.text); setIsEditing(true); }}
                  className="text-xs text-amber-700 underline hover:text-amber-900"
                >
                  Revert to original
                </button>
              </div>
              {showOriginal && (
                <p className="mt-2 text-xs text-amber-700 bg-amber-100 rounded-md p-2 font-mono">
                  {data.text}
                </p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Transcript card */}
      <div className="card">
        <div className="flex items-center justify-between border-b border-border px-5 py-3">
          <h2 className="text-sm font-semibold text-ink">Transcription Result</h2>
          <div className="flex items-center gap-1">
            <button onClick={toggleEdit} className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink" title={isEditing ? 'Stop editing' : 'Edit text'}>
              <Pencil className="h-4 w-4" />
            </button>
            <button onClick={handleCopy} className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink" title="Copy to clipboard">
              {copied ? <Check className="h-4 w-4 text-success" /> : <Copy className="h-4 w-4" />}
            </button>
            <button onClick={handleDownload} className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink" title="Download as TXT">
              <Download className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="p-5">
          {isEditing ? (
            <textarea
              ref={textareaRef}
              value={editedText}
              onChange={(e) => setEditedText(e.target.value)}
              className="w-full min-h-[160px] resize-y rounded-lg border border-border bg-bg p-4 text-sm text-ink leading-relaxed focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20 font-sans"
              spellCheck
            />
          ) : (
            <div className="text-sm text-ink leading-relaxed whitespace-pre-wrap">
              {editedText}
            </div>
          )}
        </div>
      </div>

      {/* Segments */}
      {data.segments.length > 1 && (
        <details className="card">
          <summary className="cursor-pointer select-none px-5 py-3 text-sm font-medium text-muted hover:text-ink transition">
            Timed segments ({data.segments.length})
          </summary>
          <div className="border-t border-border divide-y divide-border max-h-64 overflow-y-auto">
            {data.segments.map((seg, i) => (
              <div key={i} className="flex gap-4 px-5 py-2.5 text-sm">
                <span className="shrink-0 font-mono text-xs text-muted tabular-nums w-24">
                  {formatTimestamp(seg.start)} → {formatTimestamp(seg.end)}
                </span>
                <span className="text-ink">{seg.text}</span>
              </div>
            ))}
          </div>
        </details>
      )}

      {/* Generate Ladder Logic + Transcribe Another */}
      <div className="flex flex-wrap justify-center gap-3 pt-2">
        <button onClick={onReset} className="btn-secondary">
          <RotateCcw className="h-4 w-4" />
          Transcribe Another
        </button>
        <button
          onClick={() => onGenerateLadder(editedText)}
          disabled={!editedText.trim() || isGenerating}
          className="btn-primary"
        >
          {isGenerating ? (
            <>
              <svg className="h-4 w-4 animate-spin" viewBox="0 0 24 24" fill="none">
                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
              </svg>
              Generating...
            </>
          ) : (
            <>
              <Zap className="h-4 w-4" />
              Generate Ladder Logic
            </>
          )}
        </button>
      </div>
    </div>
  );
}

function formatTimestamp(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}
