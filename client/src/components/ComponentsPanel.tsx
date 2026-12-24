import { CircuitBoard, ArrowRightLeft } from 'lucide-react';

interface Component {
  name: string;
  type: string;
  contact?: string;
  address: string;
  description: string;
}

interface ParsedSentence {
  original: string;
  inputs: { name: string; original: string }[];
  outputs: { name: string; original: string }[];
  actions: { type: string; original: string }[];
  logic_operators: string[];
  is_ambiguous: boolean;
  ambiguity_reason: string;
}

interface Props {
  inputs: Component[];
  outputs: Component[];
  parsedSentences: ParsedSentence[];
}

export default function ComponentsPanel({ inputs, outputs, parsedSentences }: Props) {
  return (
    <div className="card">
      <div className="flex items-center gap-2 border-b border-border px-5 py-3">
        <CircuitBoard className="h-4 w-4 text-primary" />
        <h2 className="text-sm font-semibold text-ink">Detected Components</h2>
      </div>

      <div className="p-5 space-y-5">
        {/* Inputs */}
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wider text-muted mb-2">Inputs</h3>
          {inputs.length === 0 ? (
            <p className="text-xs text-muted italic">No inputs detected</p>
          ) : (
            <div className="flex flex-wrap gap-2">
              {inputs.map((inp, i) => (
                <span
                  key={i}
                  className="inline-flex items-center gap-1.5 rounded-md border border-primary-200 bg-primary-50 px-2.5 py-1 text-xs font-medium text-primary-800"
                >
                  <span className="font-mono text-[10px] text-primary/60">{inp.address}</span>
                  {inp.name}
                  {inp.contact === 'NC' && (
                    <span className="rounded bg-error/10 px-1 text-[10px] font-bold text-error">NC</span>
                  )}
                </span>
              ))}
            </div>
          )}
        </div>

        {/* Outputs */}
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wider text-muted mb-2">Outputs</h3>
          {outputs.length === 0 ? (
            <p className="text-xs text-muted italic">No outputs detected</p>
          ) : (
            <div className="flex flex-wrap gap-2">
              {outputs.map((out, i) => (
                <span
                  key={i}
                  className="inline-flex items-center gap-1.5 rounded-md border border-green-200 bg-green-50 px-2.5 py-1 text-xs font-medium text-green-800"
                >
                  <span className="font-mono text-[10px] text-green-500">{out.address}</span>
                  {out.name}
                </span>
              ))}
            </div>
          )}
        </div>

        {/* Parsed sentences detail */}
        <details className="group">
          <summary className="flex items-center gap-2 cursor-pointer select-none text-xs font-medium text-muted hover:text-ink transition">
            <ArrowRightLeft className="h-3.5 w-3.5" />
            Parsing details ({parsedSentences.length} instructions)
          </summary>
          <div className="mt-3 space-y-2">
            {parsedSentences.map((s, i) => (
              <div
                key={i}
                className={`rounded-lg border p-3 text-xs ${
                  s.is_ambiguous
                    ? 'border-warning/30 bg-warning/5'
                    : 'border-border bg-bg'
                }`}
              >
                <p className="font-medium text-ink mb-1">"{s.original}"</p>
                <div className="flex flex-wrap gap-2 text-muted">
                  {s.inputs.map((inp, j) => (
                    <span key={`i${j}`} className="rounded bg-primary-50 px-1.5 py-0.5 text-primary-700">
                      IN: {inp.name}
                    </span>
                  ))}
                  {s.outputs.map((out, j) => (
                    <span key={`o${j}`} className="rounded bg-green-50 px-1.5 py-0.5 text-green-700">
                      OUT: {out.name}
                    </span>
                  ))}
                  {s.actions.map((act, j) => (
                    <span key={`a${j}`} className="rounded bg-accent/10 px-1.5 py-0.5 text-accent">
                      {act.type}: {act.original}
                    </span>
                  ))}
                  {s.logic_operators.map((op, j) => (
                    <span key={`l${j}`} className="rounded bg-gray-100 px-1.5 py-0.5 text-gray-600">
                      {op}
                    </span>
                  ))}
                </div>
                {s.is_ambiguous && (
                  <p className="mt-1.5 text-warning font-medium">{s.ambiguity_reason}</p>
                )}
              </div>
            ))}
          </div>
        </details>
      </div>
    </div>
  );
}
