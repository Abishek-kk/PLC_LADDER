import { ShieldCheck, AlertTriangle, XCircle, Info } from 'lucide-react';

interface Issue {
  message: string;
  severity: string;
  suggestion: string;
}

interface Props {
  issues: Issue[];
  rungCount: number;
  /** Not everything that was said is in the ladder. */
  incomplete: boolean;
  /** Outputs that got no rung. */
  withheld: string[];
}

export default function ValidationPanel({ issues, rungCount, incomplete, withheld }: Props) {
  const errors = issues.filter((i) => i.severity === 'error');
  const warnings = issues.filter((i) => i.severity === 'warning');
  const hasErrors = errors.length > 0;

  return (
    <div className="card">
      <div className="flex items-center justify-between border-b border-border px-5 py-3">
        <div className="flex items-center gap-2">
          <ShieldCheck className={`h-4 w-4 ${hasErrors || incomplete ? 'text-error' : 'text-success'}`} />
          <h2 className="text-sm font-semibold text-ink">Validation Results</h2>
        </div>
        <div className="flex items-center gap-3 text-xs">
          <span className="text-muted">{rungCount} rung{rungCount !== 1 ? 's' : ''} generated</span>
          {errors.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded-full bg-error/10 px-2 py-0.5 font-medium text-error">
              <XCircle className="h-3 w-3" /> {errors.length} error{errors.length !== 1 ? 's' : ''}
            </span>
          )}
          {warnings.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded-full bg-warning/10 px-2 py-0.5 font-medium text-warning">
              <AlertTriangle className="h-3 w-3" /> {warnings.length} warning{warnings.length !== 1 ? 's' : ''}
            </span>
          )}
          {issues.length === 0 && !incomplete && (
            <span className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2 py-0.5 font-medium text-success">
              All checks passed
            </span>
          )}
        </div>
      </div>

      {incomplete && (
        <div className="flex gap-3 border-b border-border bg-error/5 px-5 py-3 text-error" role="alert">
          <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <p className="text-sm font-semibold">
              {rungCount > 0 ? 'INCOMPLETE: do not use this ladder.' : 'No ladder was drawn.'}
            </p>
            <p className="mt-0.5 text-xs">
              {withheld.length > 0 ? `There is no rung for ${withheld.join(', ')}. ` : 'Not every instruction was understood. '}
              Answer the points below and generate the ladder again.
            </p>
          </div>
        </div>
      )}

      {issues.length > 0 && (
        <div className="divide-y divide-border">
          {issues.map((issue, i) => {
            const isError = issue.severity === 'error';
            return (
              <div key={i} className="flex gap-3 px-5 py-3">
                {isError ? (
                  <XCircle className="h-4 w-4 shrink-0 text-error mt-0.5" />
                ) : (
                  <AlertTriangle className="h-4 w-4 shrink-0 text-warning mt-0.5" />
                )}
                <div>
                  <p className={`text-sm ${isError ? 'text-error' : 'text-ink'}`}>
                    {issue.message}
                  </p>
                  {issue.suggestion && (
                    <p className="mt-0.5 flex items-start gap-1 text-xs text-muted">
                      <Info className="h-3 w-3 shrink-0 mt-0.5" />
                      {issue.suggestion}
                    </p>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
