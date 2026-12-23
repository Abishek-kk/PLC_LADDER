import { useEffect, type ReactNode, type ButtonHTMLAttributes } from 'react';
import { AlertTriangle, CheckCircle2, Info, Loader2, X, XCircle } from 'lucide-react';
import { create } from 'zustand';

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger';
const VARIANTS: Record<Variant, string> = {
  primary: 'bg-primary text-white hover:bg-primary-700 border border-primary',
  secondary: 'bg-white text-ink border border-line hover:bg-panel',
  ghost: 'bg-transparent text-ink border border-transparent hover:bg-panel',
  danger: 'bg-white text-err border border-err/40 hover:bg-err/5',
};

export function Button({
  variant = 'secondary',
  size = 'md',
  loading,
  icon,
  children,
  className = '',
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: 'sm' | 'md'; loading?: boolean; icon?: ReactNode }) {
  return (
    <button
      type="button"
      {...rest}
      disabled={rest.disabled || loading}
      className={`inline-flex items-center justify-center gap-1.5 rounded-md font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
        size === 'sm' ? 'h-7 px-2.5 text-xs' : 'h-9 px-3.5 text-sm'
      } ${VARIANTS[variant]} ${className}`}
    >
      {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : icon}
      {children}
    </button>
  );
}

export function Card({ title, actions, children, className = '', bodyClass = 'p-4' }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClass?: string }) {
  return (
    <section className={`rounded-lg border border-line bg-white shadow-card ${className}`}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-3 border-b border-line px-4 py-2.5">
          <h2 className="text-sm font-semibold text-ink">{title}</h2>
          <div className="flex items-center gap-2">{actions}</div>
        </header>
      )}
      <div className={bodyClass}>{children}</div>
    </section>
  );
}

const TONES = {
  neutral: 'bg-panel text-muted border-line',
  blue: 'bg-primary-50 text-primary-700 border-primary-100',
  ok: 'bg-ok/10 text-ok border-ok/20',
  warn: 'bg-warn/10 text-warn border-warn/25',
  err: 'bg-err/10 text-err border-err/20',
};
export type Tone = keyof typeof TONES;
export function Badge({ tone = 'neutral', children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] font-medium ${TONES[tone]}`}>{children}</span>;
}

const ALERT = {
  info: { cls: 'border-primary-100 bg-primary-50 text-ink', Icon: Info, ic: 'text-primary' },
  ok: { cls: 'border-ok/25 bg-ok/5 text-ink', Icon: CheckCircle2, ic: 'text-ok' },
  warn: { cls: 'border-warn/30 bg-warn/5 text-ink', Icon: AlertTriangle, ic: 'text-warn' },
  err: { cls: 'border-err/30 bg-err/5 text-ink', Icon: XCircle, ic: 'text-err' },
};
export function Alert({ tone = 'info', title, children, className = '' }: { tone?: keyof typeof ALERT; title?: ReactNode; children?: ReactNode; className?: string }) {
  const a = ALERT[tone];
  return (
    <div role={tone === 'err' ? 'alert' : 'status'} className={`flex gap-2.5 rounded-md border px-3 py-2.5 text-sm ${a.cls} ${className}`}>
      <a.Icon className={`mt-0.5 h-4 w-4 shrink-0 ${a.ic}`} />
      <div className="min-w-0">
        {title && <div className="font-medium">{title}</div>}
        {children && <div className={title ? 'mt-0.5 text-muted' : ''}>{children}</div>}
      </div>
    </div>
  );
}

export function Modal({ open, title, onClose, children, footer, wide }: { open: boolean; title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  useEffect(() => {
    if (!open) return;
    const h = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/30 p-4" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label={title} className={`w-full ${wide ? 'max-w-3xl' : 'max-w-md'} rounded-lg border border-line bg-white shadow-pop`} onMouseDown={(e) => e.stopPropagation()}>
        <header className="flex items-center justify-between border-b border-line px-4 py-3">
          <h2 className="text-sm font-semibold">{title}</h2>
          <button className="rounded p-1 text-muted hover:bg-panel" onClick={onClose} aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </header>
        <div className="max-h-[70vh] overflow-auto p-4">{children}</div>
        {footer && <footer className="flex justify-end gap-2 border-t border-line px-4 py-3">{footer}</footer>}
      </div>
    </div>
  );
}

export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-lg font-semibold text-ink">{title}</h1>
        {description && <p className="mt-0.5 max-w-3xl text-sm text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Empty({ icon, title, children, action }: { icon?: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-line px-6 py-10 text-center">
      {icon && <div className="mb-2 text-muted">{icon}</div>}
      <div className="text-sm font-medium">{title}</div>
      {children && <div className="mt-1 max-w-md text-sm text-muted">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 text-sm text-muted">
      <Loader2 className="h-4 w-4 animate-spin" /> {label ?? 'Loading…'}
    </div>
  );
}

export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: Array<{ id: T; label: string; icon?: ReactNode }> }) {
  return (
    <div role="tablist" className="inline-flex rounded-md border border-line bg-panel p-0.5">
      {items.map((it) => (
        <button
          key={it.id}
          role="tab"
          aria-selected={value === it.id}
          onClick={() => onChange(it.id)}
          className={`inline-flex items-center gap-1.5 rounded px-3 py-1.5 text-sm ${value === it.id ? 'bg-white font-medium text-ink shadow-card' : 'text-muted hover:text-ink'}`}
        >
          {it.icon}
          {it.label}
        </button>
      ))}
    </div>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="rounded-lg border border-line bg-white px-4 py-3 shadow-card">
      <div className="text-xs text-muted">{label}</div>
      <div className="mt-1 text-xl font-semibold tabular-nums">{value}</div>
      {hint && <div className="mt-0.5 text-xs text-muted">{hint}</div>}
    </div>
  );
}

export function Dot({ ok, warn }: { ok: boolean; warn?: boolean }) {
  return <span className={`inline-block h-2 w-2 rounded-full ${ok ? 'bg-ok' : warn ? 'bg-warn' : 'bg-err'}`} />;
}

/* ---- Toasts ---- */
interface Toast {
  id: number;
  tone: 'ok' | 'err' | 'info' | 'warn';
  text: string;
}
export const useToasts = create<{ items: Toast[]; push(t: Omit<Toast, 'id'>): void; drop(id: number): void }>((set) => ({
  items: [],
  push(t) {
    const id = Date.now() + Math.random();
    set((s) => ({ items: [...s.items, { ...t, id }] }));
    setTimeout(() => set((s) => ({ items: s.items.filter((x) => x.id !== id) })), t.tone === 'err' ? 7000 : 3500);
  },
  drop(id) {
    set((s) => ({ items: s.items.filter((x) => x.id !== id) }));
  },
}));
export const toast = {
  ok: (text: string) => useToasts.getState().push({ tone: 'ok', text }),
  err: (text: string) => useToasts.getState().push({ tone: 'err', text }),
  info: (text: string) => useToasts.getState().push({ tone: 'info', text }),
  warn: (text: string) => useToasts.getState().push({ tone: 'warn', text }),
};
export function Toasts() {
  const { items, drop } = useToasts();
  return (
    <div className="fixed bottom-4 right-4 z-[60] flex w-80 flex-col gap-2" aria-live="polite">
      {items.map((t) => (
        <div key={t.id} className="relative shadow-pop">
          <Alert tone={t.tone} className="bg-white pr-8">
            {t.text}
          </Alert>
          <button className="absolute right-2 top-2 rounded p-0.5 text-muted hover:bg-panel" onClick={() => drop(t.id)} aria-label="Dismiss">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
}

export function KeyVal({ rows }: { rows: Array<[string, ReactNode]> }) {
  return (
    <dl className="grid grid-cols-[minmax(110px,auto)_1fr] gap-x-4 gap-y-1.5 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted">{k}</dt>
          <dd className="min-w-0 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
