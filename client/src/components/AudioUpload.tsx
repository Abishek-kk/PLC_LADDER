import { useCallback, useRef, useState, useEffect } from 'react';
import { Upload, FileAudio, X, RefreshCw } from 'lucide-react';

const ACCEPT = '.wav,.mp3,.m4a,.webm';
const ACCEPT_SET = new Set(['audio/wav', 'audio/mpeg', 'audio/mp3', 'audio/mp4', 'audio/m4a', 'audio/x-m4a', 'audio/webm', 'audio/x-wav']);

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDuration(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

interface Props {
  file: File | null;
  onFileChange: (file: File | null) => void;
}

export default function AudioUpload({ file, onFileChange }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);
  const [duration, setDuration] = useState<number | null>(null);
  const [audioUrl, setAudioUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!file) {
      setDuration(null);
      setAudioUrl(null);
      return;
    }
    const url = URL.createObjectURL(file);
    setAudioUrl(url);

    const audio = new Audio();
    audio.addEventListener('loadedmetadata', () => {
      if (isFinite(audio.duration)) setDuration(audio.duration);
    });
    audio.src = url;

    return () => URL.revokeObjectURL(url);
  }, [file]);

  const validateAndSet = useCallback(
    (f: File) => {
      const ext = f.name.split('.').pop()?.toLowerCase();
      if (!ext || !['wav', 'mp3', 'm4a', 'webm'].includes(ext)) {
        if (!ACCEPT_SET.has(f.type)) return;
      }
      onFileChange(f);
    },
    [onFileChange],
  );

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      setDragOver(false);
      const f = e.dataTransfer.files[0];
      if (f) validateAndSet(f);
    },
    [validateAndSet],
  );

  const onInputChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const f = e.target.files?.[0];
      if (f) validateAndSet(f);
      e.target.value = '';
    },
    [validateAndSet],
  );

  if (file) {
    return (
      <div className="card p-6">
        <div className="flex items-start gap-4">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg bg-primary-50 text-primary">
            <FileAudio className="h-6 w-6" />
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold text-ink">{file.name}</p>
            <div className="mt-1 flex flex-wrap items-center gap-3 text-xs text-muted">
              <span>{formatSize(file.size)}</span>
              {duration !== null && (
                <>
                  <span className="text-border">|</span>
                  <span>{formatDuration(duration)}</span>
                </>
              )}
              <span className="text-border">|</span>
              <span className="uppercase">{file.name.split('.').pop()}</span>
            </div>
            {audioUrl && (
              <audio controls src={audioUrl} className="mt-3 w-full h-10" preload="metadata" />
            )}
          </div>
          <div className="flex shrink-0 gap-2">
            <button
              onClick={() => inputRef.current?.click()}
              className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink"
              title="Replace file"
            >
              <RefreshCw className="h-4 w-4" />
            </button>
            <button
              onClick={() => onFileChange(null)}
              className="rounded-lg p-2 text-muted transition hover:bg-error/10 hover:text-error"
              title="Remove file"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
        <input ref={inputRef} type="file" accept={ACCEPT} className="hidden" onChange={onInputChange} />
      </div>
    );
  }

  return (
    <div
      onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
      onDragLeave={() => setDragOver(false)}
      onDrop={onDrop}
      onClick={() => inputRef.current?.click()}
      className={`card cursor-pointer border-2 border-dashed p-10 text-center transition-all duration-200 ${
        dragOver ? 'border-primary bg-primary-50/50 shadow-glow' : 'border-border hover:border-primary/40 hover:bg-bg'
      }`}
    >
      <div className="flex flex-col items-center gap-3">
        <div
          className={`flex h-14 w-14 items-center justify-center rounded-full transition-colors ${
            dragOver ? 'bg-primary/10 text-primary' : 'bg-bg text-muted'
          }`}
        >
          <Upload className="h-7 w-7" />
        </div>
        <div>
          <p className="text-sm font-semibold text-ink">
            {dragOver ? 'Drop your audio file here' : 'Drag & drop your audio file here'}
          </p>
          <p className="mt-1 text-xs text-muted">
            or <span className="text-primary font-medium">browse files</span>
          </p>
        </div>
        <p className="text-xs text-muted/70">Supports WAV, MP3, M4A, WebM — up to 100 MB</p>
      </div>
      <input ref={inputRef} type="file" accept={ACCEPT} className="hidden" onChange={onInputChange} />
    </div>
  );
}
