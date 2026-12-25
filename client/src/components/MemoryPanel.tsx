import { Database, Power } from 'lucide-react';

interface MemoryElement {
  id: string;
  address: string;
  kind: string;
  owner: string;
  purpose: string;
  lifetime: 'LATCHED' | 'FOLLOWS';
  set_when: string | null;
  reset_when: string | null;
  retain: boolean;
}

export interface MemoryMap {
  elements: MemoryElement[];
  declarations: string;
  restarts_by_itself: string[];
}

/** Every bit, timer and counter that remembers something: what it is for, what sets it and what ends it. */
export default function MemoryPanel({ memory }: { memory: MemoryMap }) {
  const { elements, declarations } = memory;
  if (!elements.length) return null;
  const latched = elements.filter((m) => m.lifetime === 'LATCHED').length;

  return (
    <div className="card">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-5 py-3">
        <div className="flex items-center gap-2">
          <Database className="h-4 w-4 text-primary" />
          <h2 className="text-sm font-semibold text-ink">Memory</h2>
        </div>
        <span className="text-xs text-muted">
          {elements.length} element{elements.length !== 1 ? 's' : ''}, {latched} latched
        </span>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] text-left text-xs">
          <thead className="text-muted">
            <tr className="border-b border-border">
              {['Address', 'Name', 'Belongs to', 'Purpose', 'Set when', 'Reset when', 'After power-up'].map((title) => (
                <th key={title} className="px-3 py-2 font-medium first:pl-5 last:pr-5">{title}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border align-top">
            {elements.map((m) => (
              <tr key={m.id}>
                <td className="py-2 pl-5 pr-3 font-mono text-muted">{m.address}</td>
                <td className="px-3 py-2 font-mono font-medium text-ink">{m.id}</td>
                <td className="px-3 py-2 font-mono text-ink">{m.owner}</td>
                <td className="px-3 py-2 text-ink">{m.purpose}</td>
                <td className="px-3 py-2 font-mono text-ink">{m.set_when ?? <Missing text="nothing sets it" />}</td>
                <td className="px-3 py-2 font-mono text-ink">{m.reset_when ?? <Missing text="nothing resets it" />}</td>
                <td className="py-2 pl-3 pr-5">
                  {m.retain ? <span className="font-medium text-warning">as before</span> : <span className="text-muted">off</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <details className="border-t border-border px-5 py-3">
        <summary className="flex cursor-pointer select-none items-center gap-2 text-xs font-medium text-muted transition hover:text-ink">
          <Power className="h-3.5 w-3.5" />
          Variable declarations (IEC 61131-3)
        </summary>
        <p className="mt-2 text-xs text-muted">
          Whether memory survives a power failure is set up in the PLC. Check that its settings agree with these declarations.
        </p>
        <pre className="mt-2 overflow-x-auto rounded-lg border border-border bg-bg p-3 text-[11px] leading-relaxed text-ink">
          {declarations}
        </pre>
      </details>
    </div>
  );
}

function Missing({ text }: { text: string }) {
  return <span className="font-sans font-medium text-warning">{text}</span>;
}
