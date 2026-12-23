import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowRight, Eraser, RefreshCw, ShieldAlert } from 'lucide-react';
import type { Issue } from '@plc/core';
import { api, ApiError, errorMessage } from '../api/client';
import type { AnalysisSummary } from '../api/types';
import { useProject } from '../store/projectStore';
import { RequireProject } from '../components/RequireProject';
import { IssueItem } from '../components/Messages';
import { Alert, Badge, Button, Card, PageHeader, Spinner, toast } from '../components/ui';

const IDENT = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;

export default function InstructionAnalysis() {
  return (
    <RequireProject title="Instruction analysis">
      <Inner />
    </RequireProject>
  );
}

function Inner() {
  const nav = useNavigate();
  const { project, setProject } = useProject();
  const stored = project!.analysis;
  const [text, setText] = useState(project!.originalInstruction ?? project!.transcription ?? '');
  const [analysis, setAnalysis] = useState<AnalysisSummary | null>(null);
  const [analysedText, setAnalysedText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [overrides, setOverrides] = useState<Record<string, string>>(stored?.tagOverrides ?? {});
  const [accepted, setAccepted] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const [buildIssues, setBuildIssues] = useState<Issue[] | null>(null);

  async function analyse(t = text) {
    if (!t.trim()) {
      setAnalysis(null);
      setAnalysedText(null);
      return;
    }
    setBusy(true);
    setError(null);
    setBuildIssues(null);
    try {
      const a = await api.instructions.analyze(t);
      setAnalysis(a);
      setAnalysedText(t);
      // Keep acceptance only for assumptions that still exist with the same message.
      setAccepted((prev) => prev.filter((id) => a.issues.some((i) => i.id === id && i.level === 'assumption')));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (text.trim()) void analyse(text);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const stale = analysedText !== null && analysedText !== text;
  const byLevel = useMemo(() => {
    const g: Record<string, Issue[]> = { error: [], assumption: [], warning: [], info: [] };
    for (const i of analysis?.issues ?? []) g[i.level].push(i);
    return g;
  }, [analysis]);
  const overrideErrors = useMemo(() => {
    const errs: Record<string, string> = {};
    const finals = new Map<string, string>();
    for (const e of analysis?.entities ?? []) {
      const v = (overrides[e.tag] ?? '').trim();
      const final = v || e.tag;
      if (v && (!IDENT.test(v) || v.includes('__'))) errs[e.tag] = 'Use letters, digits and single underscores; start with a letter.';
      const k = final.toUpperCase();
      if (finals.has(k) && !errs[e.tag]) errs[`~${e.tag}`] = `Merges with ${finals.get(k)} into one signal. Only do this if both phrases mean the same device.`;
      finals.set(k, e.tag);
    }
    return errs;
  }, [analysis, overrides]);

  const assumptions = byLevel.assumption;
  const allAccepted = assumptions.every((a) => accepted.includes(a.id));
  const canConfirm = !!analysis && !stale && analysis.canGenerate && allAccepted && !Object.keys(overrideErrors).some((k) => !k.startsWith('~')) && !busy;

  async function confirm() {
    if (!analysis || !project) return;
    setConfirming(true);
    setBuildIssues(null);
    try {
      const cleanOverrides = Object.fromEntries(Object.entries(overrides).map(([k, v]) => [k, v.trim().toUpperCase()]).filter(([k, v]) => v && v !== k));
      const r = await api.instructions.confirm({ projectId: project.id, text, normalized: analysis.normalized, tagOverrides: cleanOverrides, acceptedAssumptions: accepted });
      setProject(r.project);
      const warn = r.issues.filter((i) => i.level !== 'info');
      toast.ok(`Logic generated: ${r.project.ir?.programs[0].rungs.length ?? 0} rungs, ${r.project.ir?.tags.length ?? 0} tags`);
      if (warn.length) setBuildIssues(r.issues);
      else nav('/ladder');
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) {
        const body = e.body as { issues?: Issue[] } | undefined;
        setBuildIssues(body?.issues ?? []);
        setError(e.message);
      } else if (e instanceof ApiError && e.status === 409) {
        setError(e.message);
        void analyse(text);
      } else setError(errorMessage(e));
    } finally {
      setConfirming(false);
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Instruction Analysis"
        description="Review the instruction and what the rule-based parser identified. Nothing is generated until you confirm. Unclear or unsupported statements are reported for clarification instead of being guessed."
      />

      <Card title="Instruction" actions={project!.transcription && <Badge tone="blue">From transcription</Badge>}>
        <textarea
          className="input min-h-[120px] font-mono text-[13px]"
          value={text}
          maxLength={10000}
          onChange={(e) => setText(e.target.value)}
          data-testid="analysis-text"
          aria-label="Instruction text"
        />
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <div className="text-xs text-muted">
            {stale ? <span className="text-warn">The text changed. Reprocess it before continuing.</span> : analysedText ? 'Analysis is up to date.' : 'Not analysed yet.'}
          </div>
          <div className="flex gap-2">
            <Button onClick={() => { setText(''); setAnalysis(null); setAnalysedText(null); }} icon={<Eraser className="h-4 w-4" />}>Clear instruction</Button>
            <Button onClick={() => void analyse()} loading={busy} disabled={!text.trim()} icon={<RefreshCw className="h-4 w-4" />} data-testid="analyse">Reprocess instruction</Button>
          </div>
        </div>
      </Card>

      {error && <Alert tone="err" className="mt-4">{error}</Alert>}
      {busy && !analysis && <div className="mt-4"><Spinner label="Analysing…" /></div>}

      {analysis && (
        <div className={`mt-5 space-y-5 ${stale ? 'opacity-60' : ''}`}>
          <div className="grid gap-5 lg:grid-cols-2">
            <Card title="Identified elements" bodyClass="">
              {analysis.rows.length === 0 ? (
                <p className="p-4 text-sm text-muted">No elements identified.</p>
              ) : (
                <table className="w-full border-collapse" data-testid="elements-table">
                  <thead><tr><th className="th w-36">Element</th><th className="th">Identified value</th><th className="th w-20">Sentence</th></tr></thead>
                  <tbody>
                    {analysis.rows.map((r, i) => (
                      <tr key={i}><td className="td text-muted">{r.element}</td><td className="td font-mono text-xs">{r.value}</td><td className="td tabular-nums text-muted">{r.sentenceIndex !== undefined ? r.sentenceIndex + 1 : '—'}</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>

            <Card title="Sentences as interpreted" bodyClass="">
              <ol className="divide-y divide-line">
                {analysis.sentences.map((s, i) => (
                  <li key={i} className="flex gap-3 px-4 py-2 text-sm">
                    <span className="w-5 shrink-0 tabular-nums text-muted">{i + 1}</span>
                    <span className="font-mono text-xs leading-5">{s}</span>
                  </li>
                ))}
              </ol>
            </Card>
          </div>

          <Card title="Tags" bodyClass="">
            {analysis.entities.length === 0 ? (
              <p className="p-4 text-sm text-muted">No devices identified.</p>
            ) : (
              <table className="w-full border-collapse" data-testid="entities-table">
                <thead><tr><th className="th">Heard as</th><th className="th">Class</th><th className="th">Device</th><th className="th">Type</th><th className="th">Generated tag</th><th className="th w-64">Correct tag name</th></tr></thead>
                <tbody>
                  {analysis.entities.map((e) => (
                    <tr key={e.tag}>
                      <td className="td">“{e.phrase}”</td>
                      <td className="td">
                        <Badge tone={e.role === 'input' ? 'blue' : e.role === 'output' ? 'ok' : 'neutral'}>{e.role === 'input' ? (e.feedback ? 'Input (feedback)' : 'Input') : e.role === 'output' ? 'Output' : 'Internal'}</Badge>
                        {e.safety && <span className="ml-1"><Badge tone="warn"><ShieldAlert className="h-3 w-3" /> Safety-related</Badge></span>}
                        {e.assumed && <span className="ml-1"><Badge tone="blue">Assumed</Badge></span>}
                      </td>
                      <td className="td text-xs text-muted">{e.deviceType}</td>
                      <td className="td font-mono text-xs">{e.dataType}</td>
                      <td className="td font-mono text-xs">{e.tag}</td>
                      <td className="td">
                        <input className="input h-8 py-1 font-mono text-xs uppercase" placeholder={e.tag} value={overrides[e.tag] ?? ''} maxLength={64} onChange={(ev) => setOverrides((o) => ({ ...o, [e.tag]: ev.target.value }))} aria-label={`Tag name for ${e.tag}`} />
                        {overrideErrors[e.tag] && <div className="mt-1 text-xs text-err">{overrideErrors[e.tag]}</div>}
                        {overrideErrors[`~${e.tag}`] && <div className="mt-1 text-xs text-warn">{overrideErrors[`~${e.tag}`]}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          <Card title={`Clarifications and findings (${analysis.issues.length})`} bodyClass="">
            {analysis.issues.length === 0 ? (
              <p className="p-4 text-sm text-ok">The instruction was interpreted without ambiguity.</p>
            ) : (
              <ul data-testid="issues">
                {[...byLevel.error, ...byLevel.assumption, ...byLevel.warning, ...byLevel.info].map((i) => (
                  <IssueItem key={i.id} issue={i} sentence={i.sentenceIndex !== undefined ? analysis.sentences[i.sentenceIndex] : undefined}>
                    {i.level === 'assumption' && (
                      <label className="mt-2 flex items-center gap-2 text-xs">
                        <input type="checkbox" checked={accepted.includes(i.id)} onChange={(e) => setAccepted((a) => (e.target.checked ? [...a, i.id] : a.filter((x) => x !== i.id)))} data-testid={`accept-${i.id}`} />
                        I confirm this interpretation is correct for the machine.
                      </label>
                    )}
                  </IssueItem>
                ))}
              </ul>
            )}
          </Card>

          {analysis.decisions.length > 0 && (
            <Card title="Parser decision log" bodyClass="">
              <ul className="max-h-64 divide-y divide-line overflow-auto">
                {analysis.decisions.map((d, i) => (
                  <li key={i} className="flex gap-3 px-4 py-1.5 text-xs">
                    <span className="w-24 shrink-0 font-mono text-muted">{d.rule}</span>
                    <span className="flex-1">{d.detail}</span>
                    <span className="text-muted">{d.sentenceIndex !== undefined ? `S${d.sentenceIndex + 1}` : ''}</span>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          {buildIssues && buildIssues.length > 0 && (
            <Card title="Logic generation findings" bodyClass="">
              <ul>{buildIssues.map((i) => <IssueItem key={i.id + i.code} issue={i} />)}</ul>
              {project!.ir && (
                <div className="flex justify-end border-t border-line p-3">
                  <Link to="/ladder"><Button variant="primary" icon={<ArrowRight className="h-4 w-4" />}>Open ladder editor</Button></Link>
                </div>
              )}
            </Card>
          )}

          <div className="flex flex-wrap items-center justify-end gap-3 rounded-lg border border-line bg-panel px-4 py-3">
            <div className="mr-auto text-sm">
              {!analysis.canGenerate ? (
                <span className="text-err">Resolve {byLevel.error.length} error{byLevel.error.length === 1 ? '' : 's'} by rephrasing the instruction.</span>
              ) : !allAccepted ? (
                <span className="text-primary">Confirm {assumptions.length - assumptions.filter((a) => accepted.includes(a.id)).length} interpretation(s) above, or rephrase the instruction.</span>
              ) : stale ? (
                <span className="text-warn">Reprocess the edited instruction first.</span>
              ) : (
                <span className="text-muted">Ready. {project!.ir ? 'Confirming replaces the current logic (the previous state stays in version history).' : ''}</span>
              )}
            </div>
            <Button variant="primary" disabled={!canConfirm} loading={confirming} onClick={confirm} icon={<ArrowRight className="h-4 w-4" />} data-testid="confirm">
              Confirm and generate PLC logic
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
