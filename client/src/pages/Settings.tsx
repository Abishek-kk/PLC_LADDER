import { useEffect, useState } from 'react';
import { RefreshCw, DatabaseBackup, CheckCircle2, XCircle } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { SpeechStatus } from '../api/types';
import { useSystem } from '../store/systemStore';
import { Alert, Badge, Button, Card, Dot, KeyVal, PageHeader, Spinner, toast } from '../components/ui';
import { formatBytes } from '../lib/format';

const Yes = ({ ok, label }: { ok: boolean; label?: string }) => (
  <span className={`inline-flex items-center gap-1 ${ok ? 'text-ok' : 'text-err'}`}>{ok ? <CheckCircle2 className="h-3.5 w-3.5" /> : <XCircle className="h-3.5 w-3.5" />}{label ?? (ok ? 'Available' : 'Not available')}</span>
);

export default function Settings() {
  const { status, reachable, poll } = useSystem();
  const [speech, setSpeech] = useState<SpeechStatus | null>(null);
  const [speechErr, setSpeechErr] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [backups, setBackups] = useState<Array<{ name: string; sizeBytes: number }> | null>(null);
  const [backingUp, setBackingUp] = useState(false);

  const loadSpeech = (refresh = false) => api.speechStatus(refresh).then((s) => { setSpeech(s); setSpeechErr(null); }).catch((e) => setSpeechErr(errorMessage(e)));
  useEffect(() => {
    void loadSpeech();
    api.backups().then(setBackups).catch(() => setBackups([]));
  }, []);

  async function verify() {
    setVerifying(true);
    try {
      setSpeech(await api.speechVerify());
      void poll();
    } catch (e) {
      toast.err(errorMessage(e));
    } finally {
      setVerifying(false);
    }
  }
  async function backup() {
    setBackingUp(true);
    try {
      const b = await api.backup();
      toast.ok(`Backup created: ${b.name}`);
      setBackups(await api.backups());
    } catch (e) {
      toast.err(errorMessage(e));
    } finally {
      setBackingUp(false);
    }
  }

  const loadLabel: Record<string, string> = { verified: 'Loaded and verified', failed: 'Failed to load', missing: 'Model files missing', 'not-checked': 'Not loaded yet (loads on first transcription)' };

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader title="Settings" description="Local speech engine, system status and data backup. Everything listed here runs on this computer." />

      <div className="grid gap-5 lg:grid-cols-2">
        <Card
          title="Speech recognition engine"
          actions={<><Button size="sm" onClick={() => void loadSpeech(true)} icon={<RefreshCw className="h-3.5 w-3.5" />}>Refresh</Button><Button size="sm" variant="primary" loading={verifying} onClick={verify} data-testid="verify-model">Load and verify model</Button></>}
        >
          {speechErr && <Alert tone="err">{speechErr}</Alert>}
          {!speech ? !speechErr && <Spinner /> : (
            <>
              <div className="mb-3 flex items-center gap-2 text-sm"><Dot ok={speech.available} warn={!speech.available} /> <span className="font-medium">{speech.available ? 'Ready for offline transcription' : 'Not ready'}</span></div>
              <KeyVal rows={[
                ['Engine', `${speech.engine}${speech.vosk.version ? ` ${speech.vosk.version}` : ''} (offline, local)`],
                ['Vosk package', <Yes key="v" ok={speech.vosk.installed} label={speech.vosk.installed ? 'Installed' : 'Not installed'} />],
                ['Python', <span key="p"><Yes ok={speech.python.available} /> <code className="ml-1 text-xs text-muted">{speech.python.command}</code></span>],
                ['Installed model', speech.model.name || '—'],
                ['Model location', <code key="l" className="text-xs">{speech.model.location || '—'}</code>],
                ['Model availability', <Yes key="m" ok={speech.model.available} />],
                ['Supported language', speech.model.language ?? '—'],
                ['Model loading status', <span key="s">{loadLabel[speech.model.loadStatus] ?? speech.model.loadStatus}{speech.model.loadMessage && <div className="text-xs text-muted">{speech.model.loadMessage}</div>}</span>],
                ['FFmpeg', <span key="f"><Yes ok={speech.ffmpeg.available} />{speech.ffmpeg.version && <span className="ml-1 text-xs text-muted">{speech.ffmpeg.version}</span>}</span>],
                ['FFprobe', <Yes key="fp" ok={speech.ffmpeg.ffprobe} />],
              ]} />
              {speech.problems.length > 0 && (
                <Alert tone="warn" className="mt-3" title="Problems">
                  <ul className="list-disc pl-5">{speech.problems.map((p) => <li key={p}>{p}</li>)}</ul>
                </Alert>
              )}
            </>
          )}
        </Card>

        <Card title="Speech model installation">
          <ol className="list-decimal space-y-1.5 pl-5 text-sm">
            {(speech?.setupInstructions ?? [
              'Install Python 3 and run: pip install -r speech/requirements.txt',
              'Download a Vosk model (for example vosk-model-small-en-us-0.15) once, on any computer with internet access.',
              'Extract it into speech/models/ so that speech/models/vosk-model-small-en-us-0.15/am exists.',
              'Install FFmpeg and make sure ffmpeg and ffprobe are on the PATH (or set FFMPEG_PATH / FFPROBE_PATH).',
              'Restart the backend, then press "Load and verify model".',
            ]).map((s) => <li key={s}>{s}</li>)}
          </ol>
          <p className="mt-3 text-xs text-muted">The application never downloads models by itself. A different model can be selected with the VOSK_MODEL_PATH environment variable. Larger models are more accurate but slower to load.</p>
        </Card>

        <Card title="Offline system status" actions={<Button size="sm" onClick={() => void poll()} icon={<RefreshCw className="h-3.5 w-3.5" />}>Refresh</Button>}>
          <KeyVal rows={[
            ['Backend connection', <Yes key="b" ok={reachable && !!status?.backend.available} label={reachable ? 'Connected (127.0.0.1)' : 'Not reachable'} />],
            ['Database', <span key="d"><Yes ok={!!status?.database.available} /> <span className="text-xs text-muted">{status?.database.engine}</span></span>],
            ['Speech engine', <Yes key="s" ok={!!status?.speech.available} label={status?.speech.available ? 'Ready' : 'Not ready'} />],
            ['Speech model', <Yes key="m" ok={!!status?.speech.modelAvailable} label={status?.speech.modelAvailable ? status.speech.modelName : 'Missing'} />],
            ['Storage', <Yes key="st" ok={!!status?.storage.available} />],
            ['Application version', status ? `${status.application.name} ${status.application.version}` : '—'],
            ['Runtime', status?.application.node ?? '—'],
            ['External services', status?.externalServices ?? 'None'],
          ]} />
          <p className="mt-3 text-xs text-muted">Fonts, scripts and styles are served from this computer. The backend makes no outbound network requests; speech recognition uses the local Vosk model only.</p>
        </Card>

        <Card title="Backup and recovery" actions={<Button size="sm" variant="primary" loading={backingUp} onClick={backup} icon={<DatabaseBackup className="h-3.5 w-3.5" />}>Create backup</Button>}>
          <p className="mb-3 text-sm text-muted">Creates a consistent copy of the project database in <code className="text-xs">server/storage/backups</code> (the 10 most recent are kept). Edits in the browser are also kept as a local draft until they are saved, and offered for recovery after an interruption.</p>
          {!backups ? <Spinner /> : backups.length === 0 ? <p className="text-sm text-muted">No backups yet.</p> : (
            <ul className="divide-y divide-line rounded-md border border-line">
              {backups.map((b) => <li key={b.name} className="flex justify-between px-3 py-1.5 text-xs"><span className="font-mono">{b.name}</span><span className="text-muted">{formatBytes(b.sizeBytes)}</span></li>)}
            </ul>
          )}
          <p className="mt-2 text-xs text-muted">To restore, stop the application and replace <code>server/storage/plcvoicelogic.db</code> with a backup file.</p>
        </Card>
      </div>
      <div className="mt-5 flex items-center gap-2 text-xs text-muted"><Badge>No generative AI</Badge> Instruction interpretation, logic construction, validation and code generation are deterministic and rule-based. Speech recognition uses Vosk, a conventional statistical speech recogniser that runs locally.</div>
    </div>
  );
}
