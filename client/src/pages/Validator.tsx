import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { RefreshCw, ShieldAlert } from 'lucide-react';
import type { ValidationResult } from '@plc/core';
import { api, errorMessage } from '../api/client';
import { useProject } from '../store/projectStore';
import { RequireProject } from '../components/RequireProject';
import { StatusBadge, ValidationTable } from '../components/Messages';
import { Alert, Button, Card, PageHeader, Spinner, Stat } from '../components/ui';

type Filter = 'all' | 'error' | 'warning' | 'info';

export default function Validator() {
  return (
    <RequireProject title="The logic validator" needIr>
      <Inner />
    </RequireProject>
  );
}

function Inner() {
  const nav = useNavigate();
  const { ir, project } = useProject();
  const [result, setResult] = useState<ValidationResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');
  const [fault, setFault] = useState(() => localStorage.getItem('plcvl.rule.fault') === '1');

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const p = project!;
      setResult(await api.plc.validate(ir!, { stCode: p.stManual ? p.stCode ?? undefined : undefined, stManual: p.stManual, requireFaultHandling: fault }));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    localStorage.setItem('plcvl.rule.fault', fault ? '1' : '0');
    void run();
  }, [ir, fault]); // eslint-disable-line react-hooks/exhaustive-deps

  const msgs = (result?.messages ?? []).filter((m) => filter === 'all' || m.severity === filter);

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Logic Validator"
        description="Static checks on the logic model: tags and data types, rung structure, timers and counters, conflicting writes, contradictions, interlocks, I/O assignments, platform support and diagram/code consistency."
        actions={<Button onClick={run} loading={busy} icon={<RefreshCw className="h-4 w-4" />}>Validate again</Button>}
      />
      <Alert tone="warn" className="mb-4" title="Static validation does not prove the machine is safe">
        These checks find structural and logical problems in the program. They cannot show that the behaviour is correct in every physical operating condition, and they do not replace safety-rated hardware, a risk assessment or professional safety validation.
      </Alert>
      {error && <Alert tone="err" className="mb-4">{error}</Alert>}
      {!result ? (
        <Spinner label="Validating…" />
      ) : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="Result" value={<StatusBadge status={result.status} />} />
            <Stat label="Errors" value={<span className={result.counts.error ? 'text-err' : ''}>{result.counts.error}</span>} />
            <Stat label="Warnings" value={<span className={result.counts.warning ? 'text-warn' : ''}>{result.counts.warning}</span>} />
            <Stat label="Information" value={result.counts.info} />
          </div>
          <Card
            bodyClass=""
            title={
              <div className="flex flex-wrap items-center gap-2">
                <span>Messages</span>
                {(['all', 'error', 'warning', 'info'] as Filter[]).map((f) => (
                  <button key={f} onClick={() => setFilter(f)} className={`rounded px-2 py-0.5 text-xs ${filter === f ? 'bg-primary-50 font-medium text-primary' : 'text-muted hover:bg-panel'}`}>
                    {f === 'all' ? 'All' : f === 'error' ? 'Errors' : f === 'warning' ? 'Warnings' : 'Info'}
                  </button>
                ))}
              </div>
            }
            actions={
              <label className="flex items-center gap-2 text-xs font-normal">
                <input type="checkbox" checked={fault} onChange={(e) => setFault(e.target.checked)} />
                <ShieldAlert className="h-3.5 w-3.5 text-muted" /> Design rule: motors require fault/overload handling
              </label>
            }
          >
            <ValidationTable messages={msgs} onRung={() => nav('/ladder')} />
          </Card>
          <p className="mt-3 text-xs text-muted">Validated by the local backend using the same engine as the editor · logic model {result.irHash}</p>
        </>
      )}
    </div>
  );
}
