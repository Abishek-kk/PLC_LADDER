import { Fragment, useMemo } from 'react';

const KW = new Set(
  'PROGRAM END_PROGRAM VAR VAR_INPUT VAR_OUTPUT VAR_IN_OUT VAR_GLOBAL END_VAR IF THEN ELSIF ELSE END_IF AND OR NOT XOR MOD CASE OF END_CASE FOR TO BY DO END_FOR WHILE END_WHILE REPEAT UNTIL END_REPEAT RETURN TRUE FALSE FUNCTION_BLOCK END_FUNCTION_BLOCK CONSTANT RETAIN AT'.split(' '),
);
const TY = new Set('BOOL INT DINT UINT REAL LREAL TIME WORD DWORD BYTE STRING TON TOF TP CTU CTD CTUD R_TRIG F_TRIG'.split(' '));

type Tok = { c: string; t: string };

/** Small, safe tokenizer for IEC 61131-3 Structured Text (display only, never executed). */
export function tokenizeSt(code: string): Tok[][] {
  const lines = code.split('\n');
  const out: Tok[][] = [];
  let inComment = false;
  for (const line of lines) {
    const toks: Tok[] = [];
    let i = 0;
    while (i < line.length) {
      if (inComment) {
        const end = line.indexOf('*)', i);
        const stop = end === -1 ? line.length : end + 2;
        toks.push({ c: 'cm', t: line.slice(i, stop) });
        if (end !== -1) inComment = false;
        i = stop;
        continue;
      }
      const rest = line.slice(i);
      if (rest.startsWith('(*')) {
        inComment = true;
        continue;
      }
      if (rest.startsWith('//')) {
        toks.push({ c: 'cm', t: rest });
        break;
      }
      let m = rest.match(/^T#[0-9A-Za-z_.]+/i) || rest.match(/^'[^']*'/);
      if (m) { toks.push({ c: 'lit', t: m[0] }); i += m[0].length; continue; }
      m = rest.match(/^%[IQM][XBWDL]?\d+(\.\d+)?/);
      if (m) { toks.push({ c: 'lit', t: m[0] }); i += m[0].length; continue; }
      m = rest.match(/^\d+(\.\d+)?/);
      if (m) { toks.push({ c: 'nu', t: m[0] }); i += m[0].length; continue; }
      m = rest.match(/^[A-Za-z_][A-Za-z0-9_]*/);
      if (m) {
        const w = m[0];
        toks.push({ c: KW.has(w.toUpperCase()) ? 'kw' : TY.has(w.toUpperCase()) ? 'ty' : '', t: w });
        i += w.length;
        continue;
      }
      m = rest.match(/^(:=|<>|>=|<=|[:;()+\-*/<>=,.])/);
      if (m) { toks.push({ c: 'op', t: m[0] }); i += m[0].length; continue; }
      toks.push({ c: '', t: line[i] });
      i++;
    }
    out.push(toks);
  }
  return out;
}

export function StCode({ code, highlightLine }: { code: string; highlightLine?: number }) {
  const lines = useMemo(() => tokenizeSt(code), [code]);
  return (
    <pre className="st-code overflow-auto rounded-md border border-line bg-panel py-2 font-mono text-[12.5px] leading-5" data-testid="st-code">
      {lines.map((toks, n) => (
        <div key={n} className={`flex ${highlightLine === n + 1 ? 'bg-primary-50' : ''}`}>
          <span className="w-12 shrink-0 select-none pr-3 text-right text-muted/60">{n + 1}</span>
          <code className="whitespace-pre pr-4">
            {toks.map((t, k) => (t.c ? <span key={k} className={t.c}>{t.t}</span> : <Fragment key={k}>{t.t}</Fragment>))}
            {toks.length === 0 && ' '}
          </code>
        </div>
      ))}
    </pre>
  );
}
