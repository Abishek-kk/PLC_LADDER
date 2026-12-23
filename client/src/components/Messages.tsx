import type { Issue, ValidationMessage } from '@plc/core';
import { AlertTriangle, CheckCircle2, HelpCircle, Info, XCircle } from 'lucide-react';
import { Badge } from './ui';

const LEVEL = {
  error: { Icon: XCircle, cls: 'text-err', tone: 'err', label: 'Error' },
  assumption: { Icon: HelpCircle, cls: 'text-primary', tone: 'blue', label: 'Needs confirmation' },
  warning: { Icon: AlertTriangle, cls: 'text-warn', tone: 'warn', label: 'Warning' },
  info: { Icon: Info, cls: 'text-muted', tone: 'neutral', label: 'Info' },
} as const;

export function IssueItem({ issue, sentence, children }: { issue: Issue; sentence?: string; children?: React.ReactNode }) {
  const l = LEVEL[issue.level];
  return (
    <li className="flex gap-2.5 border-b border-line px-3 py-2.5 last:border-0">
      <l.Icon className={`mt-0.5 h-4 w-4 shrink-0 ${l.cls}`} />
      <div className="min-w-0 flex-1 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{issue.message}</span>
          <Badge tone={l.tone}>{issue.code}</Badge>
        </div>
        {sentence && <div className="mt-0.5 text-xs text-muted">Sentence {issue.sentenceIndex! + 1}: “{sentence}”</div>}
        {issue.suggestion && <div className="mt-1 text-xs text-ink/80">{issue.suggestion}</div>}
        {children}
      </div>
    </li>
  );
}

export function ValidationTable({ messages, onRung, compact }: { messages: ValidationMessage[]; onRung?: (rungId: string) => void; compact?: boolean }) {
  if (!messages.length)
    return (
      <div className="flex items-center gap-2 px-3 py-3 text-sm text-ok">
        <CheckCircle2 className="h-4 w-4" /> No validation messages.
      </div>
    );
  return (
    <table className={`w-full border-collapse ${compact ? '[&_td]:py-1 [&_td]:text-xs' : 'text-sm'}`} data-testid="validation-table">
      <thead>
        <tr>
          <th className="th w-24">Severity</th>
          <th className="th w-40">ID</th>
          <th className="th">Description</th>
          <th className="th w-16">Rung</th>
          <th className="th w-40">Tag</th>
          <th className="th">Recommended correction</th>
        </tr>
      </thead>
      <tbody>
        {messages.map((m) => {
          const l = LEVEL[m.severity];
          return (
            <tr key={m.id + m.code + (m.rungId ?? '') + (m.tag ?? '')}>
              <td className="td"><Badge tone={l.tone}>{l.label}</Badge></td>
              <td className="td font-mono text-xs">{m.id} <span className="text-muted">{m.code.replace(/^V\d+_/, '')}</span></td>
              <td className="td">{m.description}</td>
              <td className="td tabular-nums">
                {m.rung !== undefined && m.rungId && onRung ? (
                  <button className="text-primary hover:underline" onClick={() => onRung(m.rungId!)}>{String(m.rung).padStart(3, '0')}</button>
                ) : m.rung !== undefined ? String(m.rung).padStart(3, '0') : '—'}
              </td>
              <td className="td font-mono text-xs">{m.tag ?? '—'}</td>
              <td className="td text-muted">{m.recommendation}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function StatusBadge({ status }: { status: 'valid' | 'warning' | 'error' | undefined | null }) {
  if (!status) return <Badge>Not validated</Badge>;
  return status === 'valid' ? <Badge tone="ok">Valid</Badge> : status === 'warning' ? <Badge tone="warn">Warning</Badge> : <Badge tone="err">Error</Badge>;
}
