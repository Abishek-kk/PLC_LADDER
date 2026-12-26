import { useEffect, useState } from 'react';
import { AlertTriangle, HelpCircle, Info, Plus, Sparkles, Trash2, XCircle } from 'lucide-react';

export interface Interpretation {
  status: 'ready' | 'check' | 'questions' | 'cannot_build' | 'unavailable';
  message: string;
  original: string;
  sentences: { text: string; source_quote: string }[];
  assumptions: string[];
  /** The options are complete sentences if one of them takes the place of the sentence `replaces`. */
  questions: { question: string; about: string; options: string[]; replaces: string }[];
  /** Parts of the user's text that no sentence was made of. */
  unused: string[];
  /** What the checks found: a number, a device or a part that does not agree with the user's text. */
  problems: string[];
  cannot_build: { part: string; reason: string }[];
  retry_after: number | null;
  model: string;
}

export interface Answer {
  question: string;
  answer: string;
  about: string;
  replaces: string;
}

interface Props {
  result: Interpretation;
  isBusy: boolean;
  onAnswer: (answers: Answer[]) => void;
  onConfirm: (text: string) => void;
  onRetry: () => void;
  onClose: () => void;
}

interface Row {
  text: string;
  quote: string;
  written: string; // by the AI; empty for a sentence that the user added
}

const LOOK = {
  ready: 'bg-primary/5 text-primary',
  questions: 'bg-primary/5 text-primary',
  check: 'bg-warning/10 text-warning',
  cannot_build: 'bg-error/5 text-error',
  unavailable: 'bg-error/5 text-error',
};

/** The user's text next to the sentences of the AI. Nothing is drawn before the user confirms. */
export default function AiReview({ result, isBusy, onAnswer, onConfirm, onRetry, onClose }: Props) {
  const [rows, setRows] = useState<Row[]>(result.sentences.map((s) => ({ text: s.text, quote: s.source_quote, written: s.text })));
  const [active, setActive] = useState<number | null>(null);
  const [checked, setChecked] = useState(false);
  const [wait, setWait] = useState(result.retry_after ?? 0);

  useEffect(() => {
    if (wait <= 0) return;
    const timer = setTimeout(() => setWait(wait - 1), 1000);
    return () => clearTimeout(timer);
  }, [wait]);

  const change = (at: number, text: string) => setRows(rows.map((r, i) => (i === at ? { ...r, text } : r)));
  const changed = rows.length !== result.sentences.length || rows.some((r) => r.text !== r.written);
  const asks = result.questions.length > 0;
  const mustCheck = result.problems.length > 0 && !checked;
  const sentences = rows.map((r) => r.text.trim()).filter(Boolean);
  const StatusIcon = asks ? HelpCircle : result.status === 'ready' ? Info : AlertTriangle;

  return (
    <div className="card">
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-5 py-3">
        <Sparkles className="h-4 w-4 text-primary" />
        <h2 className="text-sm font-semibold text-ink">Check what the AI understood</h2>
        <span className="ml-auto text-xs text-muted">{result.model} (Groq)</span>
      </div>

      <div className={`flex gap-3 border-b border-border px-5 py-3 text-sm ${LOOK[result.status]}`} role="status">
        <StatusIcon className="mt-0.5 h-4 w-4 shrink-0" />
        <p>{result.message}</p>
      </div>

      {asks && <Questions questions={result.questions} isBusy={isBusy} onAnswer={onAnswer} />}

      {result.cannot_build.length > 0 && (
        <Points title="The engine cannot build these parts yet" icon={<XCircle className="mt-0.5 h-4 w-4 shrink-0 text-error" />}
          points={result.cannot_build.map((c) => ({ text: c.part, hint: c.reason }))} />
      )}

      {result.problems.length > 0 && (
        <div className="border-b border-border">
          <Points title="Please check these points" icon={<AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />}
            points={result.problems.map((text) => ({ text }))} plain />
          <label className="flex cursor-pointer items-center gap-2 px-5 pb-4 text-sm font-medium text-ink">
            <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} className="h-4 w-4 accent-primary" />
            I have checked these points
          </label>
        </div>
      )}

      <div className="grid gap-px bg-border md:grid-cols-2">
        <section className="bg-surface p-5">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Your text</h3>
          <Marked text={result.original} shown={active === null ? [] : (rows[active]?.quote ?? '').split(' … ')} unused={result.unused} />
          {result.unused.length > 0 && (
            <p className="mt-3 text-xs text-muted">
              <mark className="rounded bg-warning/20 px-1 text-ink">Marked like this</mark>: not used in any sentence.
            </p>
          )}
        </section>

        <section className="bg-surface p-5">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Sentences for the engine (you can edit them)</h3>
          {rows.length === 0 && <p className="mt-3 text-sm text-muted">No sentence yet.</p>}
          <ol className="mt-3 space-y-3">
            {rows.map((row, i) => (
              <li key={i} onMouseEnter={() => setActive(i)} onMouseLeave={() => setActive(null)}>
                <div className="flex items-start gap-2">
                  <span className="w-5 shrink-0 pt-2 text-right text-xs tabular-nums text-muted">{i + 1}</span>
                  <textarea
                    value={row.text}
                    rows={Math.max(1, Math.ceil(row.text.length / 52))}
                    onFocus={() => setActive(i)}
                    onChange={(e) => change(i, e.target.value.replace(/\n/g, ' '))}
                    aria-label={`Sentence ${i + 1}`}
                    className="w-full resize-none rounded-lg border border-border bg-bg px-3 py-1.5 text-sm text-ink focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
                  />
                  <button onClick={() => setRows(rows.filter((_, at) => at !== i))} title="Remove this sentence"
                    className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-error">
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
                <p className="ml-7 mt-0.5 text-xs text-muted">
                  {row.written === '' ? 'added by you' : row.quote ? <>from: “{row.quote}”</> : 'not found in your text'}
                  {row.written !== '' && row.text !== row.written && ' (changed by you)'}
                </p>
              </li>
            ))}
          </ol>
          <button onClick={() => setRows([...rows, { text: '', quote: '', written: '' }])}
            className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
            <Plus className="h-3.5 w-3.5" /> Add a sentence
          </button>
        </section>
      </div>

      {result.assumptions.length > 0 && (
        <div className="border-t border-border">
          <Points title="How the AI understood your words" icon={<Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" />}
            points={result.assumptions.map((text) => ({ text }))} plain />
        </div>
      )}

      <div className="flex flex-wrap items-center justify-end gap-3 border-t border-border px-5 py-4">
        <p className="mr-auto text-xs text-muted">
          {asks ? 'Answer the questions first.'
            : mustCheck ? 'Tick "I have checked these points" first.'
              : result.cannot_build.length > 0 && !changed ? 'Without a change, the ladder will be marked as INCOMPLETE.' : ''}
        </p>
        {result.retry_after !== null && (
          <button onClick={onRetry} disabled={isBusy || wait > 0} className="btn-secondary">
            {wait > 0 ? `Let the AI try again in ${wait} s` : 'Let the AI try again'}
          </button>
        )}
        <button onClick={onClose} disabled={isBusy} className="btn-secondary">Cancel</button>
        <button
          onClick={() => onConfirm(sentences.map((s) => (/[.!?]$/.test(s) ? s : `${s}.`)).join(' '))}
          disabled={isBusy || asks || mustCheck || sentences.length === 0}
          className="btn-primary"
        >
          Confirm and generate
        </button>
      </div>
    </div>
  );
}

/** Every question with its choices and room for an answer in the user's own words. */
function Questions({ questions, isBusy, onAnswer }: { questions: Interpretation['questions']; isBusy: boolean; onAnswer: Props['onAnswer'] }) {
  const [chosen, setChosen] = useState<(string | null)[]>(questions.map(() => null));
  const [own, setOwn] = useState<string[]>(questions.map(() => ''));
  const answers = questions.map((q, i) => ({
    question: q.question,
    about: q.about,
    answer: (chosen[i] ?? own[i]).trim(),
    replaces: chosen[i] ? q.replaces : '',
  }));
  const put = <T,>(list: T[], at: number, value: T) => list.map((v, i) => (i === at ? value : v));

  return (
    <div className="space-y-5 border-b border-border px-5 py-4">
      {questions.map((q, i) => (
        <fieldset key={i}>
          <legend className="text-sm font-medium text-ink">{q.question}</legend>
          {q.about && <p className="mt-0.5 text-xs text-muted">about: “{q.about}”</p>}
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {q.options.map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={chosen[i] === option}
                onClick={() => { setChosen(put(chosen, i, option)); setOwn(put(own, i, '')); }}
                className={`rounded-lg border px-3 py-1.5 text-left text-sm transition ${
                  chosen[i] === option ? 'border-primary bg-primary text-white' : 'border-border bg-surface text-ink hover:bg-bg'
                }`}
              >
                {option}
              </button>
            ))}
            <input
              value={own[i]}
              onChange={(e) => { setOwn(put(own, i, e.target.value)); setChosen(put(chosen, i, null)); }}
              placeholder="or type your own answer"
              aria-label={`Your own answer: ${q.question}`}
              className="min-w-[200px] flex-1 rounded-lg border border-border bg-bg px-3 py-1.5 text-sm text-ink focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
            />
          </div>
        </fieldset>
      ))}
      <button onClick={() => onAnswer(answers)} disabled={isBusy || answers.some((a) => !a.answer)} className="btn-primary">
        Send my answers
      </button>
    </div>
  );
}

function Points({ title, icon, points, plain }: { title: string; icon: JSX.Element; points: { text: string; hint?: string }[]; plain?: boolean }) {
  return (
    <div className={`px-5 py-4 ${plain ? '' : 'border-b border-border'}`}>
      <h3 className="text-sm font-semibold text-ink">{title}</h3>
      <ul className="mt-2 space-y-2">
        {points.map((p, i) => (
          <li key={i} className="flex gap-2 text-sm text-ink">
            {icon}
            <div>
              {p.text}
              {p.hint && <p className="mt-0.5 text-xs text-muted">{p.hint}</p>}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The user's text. The source of the sentence under the mouse is highlighted, and so is what was not used at all. */
function Marked({ text, shown, unused }: { text: string; shown: string[]; unused: string[] }) {
  const look: ('' | 'unused' | 'shown')[] = Array(text.length).fill('');
  const mark = (parts: string[], as: 'unused' | 'shown') => parts.forEach((part) => {
    const at = part ? text.indexOf(part) : -1;
    if (at >= 0) look.fill(as, at, at + part.length);
  });
  mark(unused, 'unused');
  mark(shown, 'shown');

  const pieces: { text: string; as: string }[] = [];
  look.forEach((as, i) => {
    const last = pieces[pieces.length - 1];
    if (last && last.as === as) last.text += text[i];
    else pieces.push({ text: text[i], as });
  });
  return (
    <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-ink">
      {pieces.map((p, i) => (p.as === ''
        ? <span key={i}>{p.text}</span>
        : <mark key={i} className={`rounded text-ink ${p.as === 'shown' ? 'bg-primary/20' : 'bg-warning/20'}`}>{p.text}</mark>))}
    </p>
  );
}
