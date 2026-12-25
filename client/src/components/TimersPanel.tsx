import { Timer } from 'lucide-react';

interface TimerCounter {
  id: string;
  address: string;
  kind: 'TIMER' | 'COUNTER';
  type: string;
  literal: string;
  text: string;
  starts: string;
  reset: string | null;
  outputs: string[];
  step: string | null;
  states: { state: string; when: string; meaning: string }[];
  interruption: string;
  power_up: string;
}

export type TimerTable = TimerCounter[];

/** Every timer and counter: what it measures, what starts it, what sets it back and in which states it can be. */
export default function TimersPanel({ blocks }: { blocks: TimerTable }) {
  if (!blocks.length) return null;
  const timers = blocks.filter((b) => b.kind === 'TIMER').length;
  const counters = blocks.length - timers;

  return (
    <div className="card">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-5 py-3">
        <div className="flex items-center gap-2">
          <Timer className="h-4 w-4 text-primary" />
          <h2 className="text-sm font-semibold text-ink">Timers and counters</h2>
        </div>
        <span className="text-xs text-muted">
          {timers} timer{timers !== 1 ? 's' : ''}, {counters} counter{counters !== 1 ? 's' : ''}
        </span>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] text-left text-xs">
          <thead className="text-muted">
            <tr className="border-b border-border">
              {['Address', 'Name', 'Type', 'Preset', 'Starts or counts when', 'Set back by', 'Used for'].map((title) => (
                <th key={title} className="px-3 py-2 font-medium first:pl-5 last:pr-5">{title}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border align-top">
            {blocks.map((b) => (
              <tr key={b.id}>
                <td className="py-2 pl-5 pr-3 font-mono text-muted">{b.address}</td>
                <td className="px-3 py-2 font-mono font-medium text-ink">{b.id}</td>
                <td className="px-3 py-2 font-mono text-ink">{b.type}</td>
                <td className="px-3 py-2 text-ink">
                  <span className="font-mono">{b.literal}</span>
                  {b.text && <span className="block text-muted">{b.text}</span>}
                </td>
                <td className="px-3 py-2 text-ink">{b.starts}</td>
                <td className="px-3 py-2 text-ink">
                  {b.reset ?? <span className="font-medium text-warning">nothing sets it back</span>}
                </td>
                <td className="py-2 pl-3 pr-5 font-mono text-ink">
                  {b.outputs.join(', ') || '–'}
                  {b.step && <span className="block text-muted">{b.step}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <details className="border-t border-border px-5 py-3">
        <summary className="cursor-pointer select-none text-xs font-medium text-muted transition hover:text-ink">
          States and interruptions
        </summary>
        <div className="mt-3 space-y-4">
          {blocks.map((b) => (
            <div key={b.id} className="text-xs text-ink">
              <p className="font-mono font-medium">{b.id} ({b.type})</p>
              <dl className="mt-1 grid gap-x-4 gap-y-1 sm:grid-cols-[6rem_minmax(0,16rem)_1fr]">
                {b.states.map((s) => (
                  <div key={s.state} className="sm:contents">
                    <dt className="font-medium">{s.state}</dt>
                    <dd className="font-mono text-muted">{s.when}</dd>
                    <dd className="mb-1 sm:mb-0">{s.meaning}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-1 text-muted">{b.interruption} {b.power_up}</p>
            </div>
          ))}
        </div>
      </details>
    </div>
  );
}
