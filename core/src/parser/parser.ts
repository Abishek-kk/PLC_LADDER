/**
 * Deterministic, rule-based instruction parser.
 *
 * Pipeline: normalise → split sentences → extract quantities (time, count)
 *           → split condition/action clauses by marker words
 *           → resolve devices against the keyword dictionary and earlier mentions
 *           → build condition trees → statements.
 *
 * The parser never invents behaviour. When something cannot be interpreted it
 * emits an `error` issue (blocks generation). When it must fill a gap with a
 * conventional default it emits an `assumption` issue, which the user must
 * explicitly accept before logic is generated.
 */
import type { CompareOp } from '../ir/schema';
import {
  BUTTON_FOLLOWERS,
  CLOSEABLE_DEVICES,
  CONDITION_MARKERS,
  COUNT_NOUNS,
  DEVICE_KEYWORDS,
  NEGATIVE_STATES,
  OFF_VERBS,
  ON_VERBS,
  POSITIVE_STATES,
  STOPWORDS,
  TIME_UNITS,
  UNSUPPORTED_PATTERNS,
  type DeviceKeyword,
} from './lexicon';
import { normalize, toTagName } from './normalize';
import type { ActionKind, AnalysisRow, Cond, Decision, Entity, Issue, ParseResult, Statement } from './types';

const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const alt = (list: string[]) => [...list].sort((a, b) => b.length - a.length).map(esc).join('|');

const UNIT_RE = alt(Object.keys(TIME_UNITS));
const COUNT_RE = alt(COUNT_NOUNS);
const NUM = '(\\d+(?:\\.\\d+)?)';
const VERB_RE = new RegExp(`\\b(${alt([...ON_VERBS, ...OFF_VERBS, 'latch', 'unlatch', 'set', 'reset'])})(?:s|es|ed|d)?\\b`, 'g');
/** Words that cannot be part of a device name (their presence means two clauses ran together). */
const RUN_ON_WORDS = new Set([
  'turn', 'turns', 'when', 'whenever', 'if', 'once', 'then', 'until', 'unless', 'while', 'after', 'before', 'should', 'must', 'will',
  'shall', 'is', 'are', 'was', 'were', 'be', 'been', 'pressed', 'pushed', 'released', 'detected', 'detects', 'triggered', 'actuated',
  'activated', 'tripped', 'trips', 'starts', 'stops', 'started', 'stopped', 'energize', 'deenergize', 'activate', 'deactivate', 'latch', 'unlatch',
]);
const COPULAS = new Set(['is', 'are', 'was', 'were', 'remains', 'stays', 'becomes', 'gets']);
const MODALS = new Set(['should', 'must', 'will', 'shall', 'to', 'be', 'is', 'are', 'needs', 'has', 'can', 'may', 'would', 'then']);
const STATE_WORDS = new Set([...POSITIVE_STATES, ...NEGATIVE_STATES].flatMap((s) => s.split(' ')));
const COMPARE_PATTERNS: Array<[RegExp, CompareOp]> = [
  [/\b(?:is\s+)?(?:greater than or equal to|at least|reaches|reached|not below|not less than)\b/, 'GE'],
  [/\b(?:is\s+)?(?:less than or equal to|at most|not above|not more than|not greater than)\b/, 'LE'],
  [/\b(?:is\s+)?(?:above|over|greater than|more than|higher than|exceeds|exceeding|rises above|goes above)\b/, 'GT'],
  [/\b(?:is\s+)?(?:below|under|less than|lower than|falls below|drops below|goes below)\b/, 'LT'],
  [/\b(?:is\s+)?(?:not equal to|different from)\b/, 'NE'],
  [/\b(?:is\s+)?(?:equal to|equals|is exactly)\b/, 'EQ'],
];

interface Ctx {
  entities: Map<string, Entity>;
  issues: Issue[];
  decisions: Decision[];
  rows: AnalysisRow[];
  statements: Statement[];
  lastTargets: string[];
  issueSeq: number;
  stmtSeq: number;
  counterResets: Record<string, string>;
}

function issue(ctx: Ctx, i: Omit<Issue, 'id'>) {
  // De-duplicate identical messages.
  if (ctx.issues.some((x) => x.code === i.code && x.message === i.message)) return;
  ctx.issues.push({ id: `ISS_${++ctx.issueSeq}`, ...i });
}
function decide(ctx: Ctx, sentenceIndex: number | undefined, rule: string, detail: string) {
  ctx.decisions.push({ sentenceIndex, rule, detail });
}

// ======================================================================= devices
interface Resolved {
  tag: string;
  role: 'input' | 'output';
  deviceType: string;
  analog: boolean;
  safety: boolean;
  phrase: string;
  note?: string;
  error?: string;
}

function contentWords(text: string): string[] {
  return text.split(/\s+/).filter((w) => w && !STOPWORDS.has(w) && !STATE_WORDS.has(w));
}

/** Find the device keyword in a phrase and build its tag name. Pure: does not register anything. */
function resolveDevice(phraseRaw: string, ctx: Ctx, opts: { expect?: 'input' | 'output'; closedState?: boolean } = {}): Resolved | null {
  const phrase = phraseRaw.trim().replace(/^(the|a|an)\s+/, '');
  if (!phrase) return null;
  if (/^(it|them|they)$/.test(phrase)) {
    if (ctx.lastTargets.length === 1) {
      const e = ctx.entities.get(ctx.lastTargets[0])!;
      return { tag: e.tag, role: 'output', deviceType: e.deviceType, analog: false, safety: !!e.safety, phrase, note: `"${phrase}" refers to ${e.tag} (previous sentence)` };
    }
    return { tag: '', role: 'output', deviceType: '', analog: false, safety: false, phrase, error: `"${phrase}" does not refer to a single device.` };
  }
  const words = phrase.split(/\s+/);
  const joined = ' ' + words.join(' ') + ' ';
  let kw: DeviceKeyword | undefined;
  let kwStart = -1;
  // Head noun = the right-most keyword ("conveyor motor" → motor, modified by conveyor); longest phrase wins ties.
  let bestEnd = -1;
  for (const k of DEVICE_KEYWORDS) {
    const idx = joined.lastIndexOf(' ' + k.phrase + ' ');
    if (idx < 0) continue;
    const end = idx + k.phrase.length;
    if (end > bestEnd || (end === bestEnd && kw && k.phrase.length > kw.phrase.length)) {
      bestEnd = end;
      kw = k;
      kwStart = joined.slice(0, idx).trim() ? joined.slice(0, idx).trim().split(' ').length : 0;
    }
  }
  // Bare "start" / "stop" used as an input = push button.
  if (!kw) {
    const cw = contentWords(phrase);
    const m = cw.join(' ').match(/^(start|stop|reset|run|jog|forward|reverse|auto|manual|cycle start|acknowledge)$/);
    if (m) {
      const tag = toTagName([...m[1].split(' '), 'button']);
      return { tag, role: 'input', deviceType: 'Push button', analog: false, safety: false, phrase, note: `"${phrase}" interpreted as push button ${tag}` };
    }
    // Level switch states for vessels: "tank full", "hopper empty".
    const v = phrase.match(/\b(tank|vessel|bin|hopper|silo|reservoir|sump)\b(?:\s+(\w+))?/);
    if (v) {
      return { tag: toTagName(contentWords(phrase)), role: 'input', deviceType: 'Level switch', analog: false, safety: false, phrase };
    }
    return null;
  }
  const kwWords = kw.phrase.split(' ');
  // A device name never contains clause words; if it does, clauses were run together. Refuse rather than guess.
  const runOn = words.slice(0, kwStart).find((w) => RUN_ON_WORDS.has(w));
  if (runOn) {
    return { tag: '', role: kw.role, deviceType: kw.deviceType, analog: !!kw.analog, safety: !!kw.safety, phrase, error: `Cannot identify a single device in "${phrase}" (contains "${runOn}"). Separate the instructions into sentences.` };
  }
  const before = words.slice(0, kwStart).filter((w) => !STOPWORDS.has(w) && !STATE_WORDS.has(w) && !/^\d+(\.\d+)?$/.test(w));
  if (before.length > 3) {
    return { tag: '', role: kw.role, deviceType: kw.deviceType, analog: !!kw.analog, safety: !!kw.safety, phrase, error: `The device name "${phrase}" is too long to identify reliably.` };
  }
  const after = words.slice(kwStart + kwWords.length);
  const suffix = after.length > 0 && /^([a-z]|\d{1,3}|forward|reverse|fwd|rev|up|down|left|right|fast|slow|in|out|raise|lower|main|auxiliary)$/.test(after[0]) ? [after[0]] : [];
  let nameWords = [...before.slice(-3), ...kwWords, ...suffix];
  if (kw.phrase === 'estop' || kw.phrase.startsWith('emergency stop')) nameWords = ['emergency', 'stop'];
  if (kw.phrase === 'button' && before.length === 0 && suffix.length === 0) {
    return { tag: '', role: 'input', deviceType: 'Push button', analog: false, safety: false, phrase, error: `"${phrase}" does not say which button.` };
  }
  let tag = toTagName(nameWords);
  let note: string | undefined;

  // Coreference: an unqualified keyword ("the motor") refers to an earlier, more specific device of that kind.
  if (before.length === 0 && suffix.length === 0) {
    const candidates = [...ctx.entities.values()].filter(
      (e) => e.tag !== tag && new RegExp(`(^|_)${toTagName(kwWords)}(_|$)`).test(e.tag) && e.role === kw!.role,
    );
    if (!ctx.entities.has(tag) && candidates.length === 1) {
      note = `"${phrase}" refers to ${candidates[0].tag} (mentioned earlier)`;
      tag = candidates[0].tag.replace(/_CLOSED$/, '');
    } else if (!ctx.entities.has(tag) && candidates.length > 1) {
      return {
        tag: '', role: kw.role, deviceType: kw.deviceType, analog: !!kw.analog, safety: !!kw.safety, phrase,
        error: `"${phrase}" is ambiguous: it could be ${candidates.map((c) => c.tag).join(' or ')}.`,
      };
    }
  }
  if (opts.closedState !== undefined && CLOSEABLE_DEVICES.has(kw.phrase) && !tag.endsWith('_CLOSED')) tag = `${tag}_CLOSED`;
  return { tag, role: kw.role, deviceType: kw.deviceType, analog: !!kw.analog, safety: !!kw.safety, phrase, note };
}

function commitEntity(ctx: Ctx, r: Resolved, sentenceIndex: number, asRole: 'input' | 'output', dataType: 'BOOL' | 'REAL' = 'BOOL', assumed = false): Entity {
  if (r.note) decide(ctx, sentenceIndex, 'coreference', r.note);
  const existing = ctx.entities.get(r.tag);
  if (existing) {
    if (!existing.sentences.includes(sentenceIndex)) existing.sentences.push(sentenceIndex);
    if (dataType === 'REAL' && existing.dataType === 'BOOL' && existing.role === 'input') {
      issue(ctx, { level: 'error', code: 'P_TYPE_CONFLICT', sentenceIndex, tag: r.tag, message: `${r.tag} is used both as an on/off signal and as an analog value.`, suggestion: 'Use distinct names for the switch and the analog measurement.' });
    }
    return existing;
  }
  const e: Entity = { tag: r.tag, role: asRole, deviceType: r.deviceType, dataType, safety: r.safety || undefined, phrase: r.phrase, sentences: [sentenceIndex], assumed: assumed || undefined };
  ctx.entities.set(r.tag, e);
  if (r.safety) {
    issue(ctx, {
      level: 'warning', code: 'P_SAFETY_SIGNAL', sentenceIndex, tag: r.tag,
      message: `${r.tag} is a safety-related signal. The generated logic is standard (non-safety-rated) PLC logic.`,
      suggestion: 'Implement the safety function in certified safety hardware (safety relay / safety PLC). Use this signal only for status and permissive logic.',
    });
  }
  return e;
}

// ======================================================================= conditions
function hasStateEvidence(text: string): boolean {
  const words = text.split(/\s+/);
  return (
    words.some((w) => STATE_WORDS.has(w)) ||
    COMPARE_PATTERNS.some(([re]) => re.test(text)) ||
    new RegExp(`\\d+\\s+(?:${COUNT_RE})\\b`).test(text) ||
    /\b(full|empty)\b/.test(text)
  );
}

function parseCondition(textRaw: string, ctx: Ctx, si: number): Cond | null {
  let text = textRaw.trim().replace(/^(?:both|either|the\s+)\s*/, '').replace(/\s+/g, ' ');
  if (!text) return null;
  const orParts = text.split(/\s+or\s+/);
  const hasAnd = /\s+and\s+/.test(text);
  if (orParts.length > 1 && hasAnd) {
    issue(ctx, {
      level: 'assumption', code: 'P_PRECEDENCE', sentenceIndex: si,
      message: `Condition "${text}" mixes AND and OR. Interpreted with AND binding tighter than OR: ${orParts.map((p) => `(${p})`).join(' OR ')}.`,
      suggestion: 'Split the condition into separate sentences if a different grouping is intended.',
    });
  }
  const groups = orParts.map((p) => p.split(/\s+and\s+/));
  // Propagate a shared trailing state ("sensor a or sensor b is activated").
  const flat = groups.flat();
  let sharedState: string | null = null;
  for (let i = flat.length - 1; i >= 0; i--) {
    if (hasStateEvidence(flat[i])) {
      // State tail = from the first verb/state word to the end ("is activated", "are not pressed").
      const w = flat[i].split(/\s+/);
      const k = w.findIndex((x) => ['is', 'are', 'gets', 'get', 'has', 'have', 'not'].includes(x) || STATE_WORDS.has(x));
      if (k > 0) sharedState = w.slice(k).join(' ');
      break;
    }
  }
  const orItems: Cond[] = [];
  for (const g of groups) {
    const andItems: Cond[] = [];
    for (const partRaw of g) {
      let part = partRaw;
      if (!hasStateEvidence(part) && sharedState && !/^\d/.test(part)) {
        part = `${part} ${sharedState}`;
        decide(ctx, si, 'shared-state', `"${partRaw}" takes the state "${sharedState.trim()}" from the rest of the condition`);
      }
      const atom = parseAtom(part, ctx, si);
      if (!atom) return null;
      andItems.push(atom);
    }
    orItems.push(andItems.length === 1 ? andItems[0] : { t: 'and', items: andItems });
  }
  return orItems.length === 1 ? orItems[0] : { t: 'or', items: orItems };
}

function parseAtom(textRaw: string, ctx: Ctx, si: number): Cond | null {
  let text = textRaw.trim();
  // Counted quantity used as a condition: "10 products have been counted".
  const cm = text.match(new RegExp(`(?:^|\\s)(\\d+)\\s+(${COUNT_RE})\\b`));
  if (cm) return { t: 'count', preset: parseInt(cm[1], 10), noun: cm[2] };

  // Held condition: "the motor has been running for 10 seconds".
  const dm = text.match(new RegExp(`^(.*?)\\s+for\\s+${NUM}\\s+(${UNIT_RE})\\b`));
  if (dm) {
    const inner = parseAtom(dm[1], ctx, si);
    if (!inner) return null;
    const ms = Math.round(parseFloat(dm[2]) * TIME_UNITS[dm[3]]);
    decide(ctx, si, 'held-condition', `"${text}" → on-delay timer (TON) of ${ms} ms on the condition`);
    return { t: 'delayed', cond: inner, ms };
  }

  // Analog comparison.
  for (const [re, op] of COMPARE_PATTERNS) {
    const m = text.match(re);
    if (!m) continue;
    const subject = text.slice(0, m.index).trim();
    const rest = text.slice(m.index! + m[0].length).trim();
    const num = rest.match(/^-?\d+(?:\.\d+)?/);
    if (!num) {
      issue(ctx, { level: 'error', code: 'P_MISSING_VALUE', sentenceIndex: si, message: `Comparison "${text}" has no numeric value.`, suggestion: 'State the limit as a number, e.g. "temperature is above 80".' });
      return null;
    }
    const r = resolveDevice(subject, ctx);
    if (!r || r.error) {
      issue(ctx, { level: 'error', code: 'P_UNKNOWN_DEVICE', sentenceIndex: si, message: r?.error ?? `Cannot identify the measured value in "${text}".`, suggestion: 'Name the measurement, e.g. "tank level", "oil temperature".' });
      return null;
    }
    if (r.role === 'output') {
      issue(ctx, { level: 'error', code: 'P_COMPARE_OUTPUT', sentenceIndex: si, message: `"${subject}" is an output device and cannot be compared with a number.`, suggestion: 'Compare an analog measurement such as temperature, pressure, level or flow.' });
      return null;
    }
    // Analog tags are named after the measurement, not the switch.
    const tag = r.tag.replace(/_(SWITCH|SENSOR)$/, '') || r.tag;
    commitEntity(ctx, { ...r, tag, deviceType: r.deviceType.includes('analog') ? r.deviceType : `${r.deviceType} (analog)` }, si, 'input', 'REAL');
    decide(ctx, si, 'comparison', `"${text}" → ${tag} ${op} ${num[0]}`);
    return { t: 'cmp', tag, op, value: parseFloat(num[0]) };
  }

  const words = text.split(/\s+/);
  // "level is low", "pressure is high" (no number): a discrete high/low switch signal, not an analog value.
  const hl = text.match(/^(?:the\s+)?(.*?\b(?:level|pressure|temperature|flow))\s+(?:is\s+|gets\s+|becomes\s+|goes\s+)?(not\s+)?(too\s+)?(high|low)$/);
  if (hl) {
    const r = resolveDevice(hl[1], ctx);
    if (r && !r.error && r.role === 'input') {
      const tag = toTagName([...contentWords(hl[1]).filter((w) => !['sensor', 'switch', 'transmitter'].includes(w)), hl[4]]);
      commitEntity(ctx, { ...r, tag, deviceType: `${r.deviceType.replace(/ \(analog\)$/, '').replace(/ sensor$/i, '')} switch (${hl[4]})`, analog: false }, si, 'input');
      issue(ctx, {
        level: 'warning', code: 'P_DISCRETE_LEVEL', sentenceIndex: si, tag,
        message: `"${text}" has no numeric limit, so ${tag} is treated as a discrete ${hl[4]}-${contentWords(hl[1]).slice(-1)[0]} switch input (TRUE when ${hl[4]}).`,
        suggestion: `For an analog measurement, state the limit, e.g. "${contentWords(hl[1]).join(' ')} is ${hl[4] === 'low' ? 'below 20' : 'above 80'}".`,
      });
      decide(ctx, si, 'discrete-level', `"${text}" → ${hl[2] ? 'NOT ' : ''}${tag}`);
      return { t: 'atom', tag, neg: !!hl[2] };
    }
  }
  let neg = (words.filter((w) => w === 'not' || w === 'no' || w === 'never').length % 2) === 1;
  const hasNeg = NEGATIVE_STATES.some((s) => new RegExp(`\\b${s}\\b`).test(text));
  const closed = /\b(closed|closes|shut)\b/.test(text);
  const opened = /\b(open|opened|opens)\b/.test(text);
  const vessel = text.match(/\b(full|empty)\b/);

  // Drop "a/an <object>" ("detects a product") but keep device suffix letters ("sensor a is activated").
  const kept: string[] = [];
  for (let i = 0; i < words.length; i++) {
    const w = words[i];
    const nxt = words[i + 1];
    if ((w === 'a' || w === 'an') && nxt && !STATE_WORDS.has(nxt) && !['is', 'are', 'and', 'or', 'not', 'has', 'gets'].includes(nxt)) {
      i++; // skip article and its object noun
      continue;
    }
    kept.push(w);
  }
  const phrase = kept
    .filter((w) => !STATE_WORDS.has(w) && !['is', 'are', 'not', 'no', 'never', 'has', 'have', 'been', 'gets', 'get', 'becomes', 'goes', 'product', 'object', 'item'].includes(w))
    .join(' ');
  const r = resolveDevice(vessel ? `${phrase} ${vessel[1]}`.replace(/\b(full|empty)\s+\1\b/, '$1') : phrase, ctx, { closedState: closed || opened ? true : undefined });
  if (!r || r.error) {
    issue(ctx, {
      level: 'error', code: r?.error ? 'P_AMBIGUOUS_DEVICE' : 'P_UNKNOWN_DEVICE', sentenceIndex: si,
      message: r?.error ?? `Cannot identify a device in condition "${text}".`,
      suggestion: 'Name the device explicitly, e.g. "start button", "proximity sensor", "level switch".',
    });
    return null;
  }
  const isCloseable = r.tag.endsWith('_CLOSED');
  if (isCloseable) {
    neg = opened ? !neg : neg;
    decide(ctx, si, 'closeable-device', `"${text}" → ${neg ? 'NOT ' : ''}${r.tag} (TRUE when closed)`);
  } else if (hasNeg) {
    neg = !neg;
  }
  const role = r.role;
  const ent = commitEntity(ctx, r, si, role);
  ent.readInCondition = true;
  if (ent.role === 'output' && hasNeg && /\b(stops|stopped)\b/.test(text)) decide(ctx, si, 'output-state', `"${text}" → NOT ${r.tag}`);
  return { t: 'atom', tag: ent.tag, neg };
}

// ======================================================================= actions
interface ParsedAction {
  kind: ActionKind;
  phrases: string[];
  verb: string;
}

function verbKind(verb: string, phrase: string): ActionKind {
  if (verb === 'latch' || verb === 'set') return 'SET';
  if (verb === 'unlatch' || verb === 'reset') return /\b(counter|count|counts)\b/.test(phrase) ? 'RESET_COUNTER' : 'RESET';
  return ON_VERBS.includes(verb) ? 'ON' : 'OFF';
}

function prepAction(text: string): string {
  return text
    .replace(/\bturns\b/g, 'turn')
    .replace(/\bswitches\b/g, 'switch')
    .replace(/\bshuts\b/g, 'shut')
    .replace(/\b(comes|come|goes|go|is|be|stays|stay|remains|remain)\s+on\b/g, 'turn on')
    .replace(/\b(goes|go|is|be|stays|stay|remains|remain)\s+off\b/g, 'turn off')
    .replace(/\b(turn|switch|shut|power)\s+((?:the\s+)?[a-z0-9 ]+?)\s+(on|off)\b/g, (_m, v, obj, onoff) => (/\b(on|off)\b/.test(obj) ? _m : `${v} ${onoff} ${obj}`))
    .trim();
}

function findVerbs(text: string): Array<{ index: number; word: number; verb: string; len: number }> {
  const out: Array<{ index: number; word: number; verb: string; len: number }> = [];
  VERB_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = VERB_RE.exec(text))) {
    const verb = m[1];
    const after = text.slice(m.index + m[0].length).trim();
    if ((verb === 'start' || verb === 'stop' || verb === 'reset' || verb === 'run') && BUTTON_FOLLOWERS.some((f) => after === f || after.startsWith(f + ' '))) continue;
    if (verb === 'emergency') continue;
    const before = text.slice(0, m.index).trim();
    if (/\bemergency$/.test(before)) continue;
    const prev = before.split(/\s+/).pop() ?? '';
    // "is closed", "has started", "opens": a state of a device, not a command. Passive commands
    // ("should be opened") are still actions.
    if (m[0] !== verb && STATE_WORDS.has(m[0]) && prev !== 'be') continue;
    if ((verb === 'open' || verb === 'close') && m[0] === verb && COPULAS.has(prev)) continue;
    out.push({ index: m.index, word: before ? before.split(/\s+/).length : 0, verb, len: m[0].length });
  }
  return out;
}

/** Parse an action clause. Returns null (and records an issue) if no action verb is present. */
function parseAction(textRaw: string): ParsedAction | null {
  const text = prepAction(textRaw.replace(/^(?:please|then|also|immediately)\s+/, ''));
  const verbs = findVerbs(text);
  if (verbs.length === 0) return null;
  const v = verbs[0];
  const before = text.slice(0, v.index).trim();
  const after = text.slice(v.index + v.len).trim();
  let objectPhrase: string;
  const beforeWords = before.split(/\s+/).filter(Boolean);
  const subject = beforeWords.filter((w) => !MODALS.has(w) && w !== 'needs' && w !== 'has').join(' ');
  if (subject && contentWords(subject).length > 0) objectPhrase = subject;
  else objectPhrase = after;
  objectPhrase = objectPhrase.replace(/\b(again|immediately|automatically|as well|too|now|instantly)\b/g, '').trim();
  const phrases = objectPhrase
    .split(/\s*,\s*|\s+and\s+(?:the\s+)?|\s+as well as\s+/)
    .map((p) => p.trim())
    .filter(Boolean);
  return { kind: verbKind(v.verb, objectPhrase), phrases, verb: v.verb };
}

// ======================================================================= sentence
interface Segment {
  marker: string | null;
  text: string;
}

function splitByMarkers(sentence: string): Segment[] {
  const words = sentence.split(/\s+/);
  const markers = [...CONDITION_MARKERS].sort((a, b) => b.split(' ').length - a.split(' ').length);
  const segs: Segment[] = [];
  let cur: Segment = { marker: null, text: '' };
  for (let i = 0; i < words.length; ) {
    let matched: string | null = null;
    for (const m of markers) {
      const mw = m.split(' ');
      if (mw.every((w, k) => words[i + k] === w)) {
        matched = m;
        break;
      }
    }
    if (matched) {
      if (cur.text.trim() || cur.marker) segs.push(cur);
      cur = { marker: matched, text: '' };
      i += matched.split(' ').length;
    } else {
      cur.text += (cur.text ? ' ' : '') + words[i];
      i++;
    }
  }
  segs.push(cur);
  return segs.map((s) => ({ ...s, text: s.text.replace(/^,\s*|\s*,$/g, '').trim() }));
}

/** For a leading condition with no comma, find where the action starts. */
function splitLeadingCondition(text: string, ctx: Ctx): { cond: string; action: string } | null {
  const comma = text.indexOf(',');
  if (comma > 0) return { cond: text.slice(0, comma).trim(), action: text.slice(comma + 1).trim() };
  const thenIdx = text.search(/\bthen\b/);
  if (thenIdx > 0) return { cond: text.slice(0, thenIdx).trim(), action: text.slice(thenIdx + 4).trim() };
  const prepared = prepAction(text);
  const words = prepared.split(/\s+/);
  let fallback: { cond: string; action: string } | null = null;
  for (const v of findVerbs(prepared)) {
    let start = v.word;
    // Subject-first form: walk back over modals, then over the subject phrase until a state word.
    let k = v.word - 1;
    while (k >= 0 && MODALS.has(words[k])) k--;
    if (k < v.word - 1 || (k >= 0 && !STATE_WORDS.has(words[k]))) {
      let s = k;
      while (s >= 0 && !STATE_WORDS.has(words[s]) && !/^\d/.test(words[s]) && words[s] !== 'is' && words[s] !== 'are') s--;
      start = k < v.word - 1 ? s + 1 : v.word;
    }
    const cond = words.slice(0, start).join(' ');
    const action = words.slice(start).join(' ');
    if (!cond || !hasStateEvidence(cond)) continue;
    const pa = parseAction(action);
    if (!pa || !pa.phrases.length) continue;
    // Accept only a split whose action targets output devices (or "everything").
    const allTargets = /^(?:everything|all\b|the machine|machine|the system|system)/.test(pa.phrases.join(' '));
    if (allTargets || pa.phrases.every((p) => {
      const r = resolveDevice(p, ctx);
      return r && r.error === undefined && r.role === 'output';
    })) return { cond, action };
    // Keep the first structurally valid split so an unknown device is reported as such.
    fallback ??= { cond, action };
  }
  return fallback;
}

function andCond(a: Cond | null, b: Cond | null): Cond | null {
  if (!a) return b;
  if (!b) return a;
  return { t: 'and', items: [...(a.t === 'and' ? a.items : [a]), ...(b.t === 'and' ? b.items : [b])] };
}

export function negateCond(c: Cond): Cond {
  switch (c.t) {
    case 'atom':
      return { ...c, neg: !c.neg };
    case 'cmp': {
      const inv: Record<CompareOp, CompareOp> = { EQ: 'NE', NE: 'EQ', GT: 'LE', LE: 'GT', LT: 'GE', GE: 'LT' };
      return { ...c, op: inv[c.op] };
    }
    case 'and':
      return { t: 'or', items: c.items.map(negateCond) };
    case 'or':
      return { t: 'and', items: c.items.map(negateCond) };
    case 'not':
      return c.cond;
    default:
      return { t: 'not', cond: c };
  }
}

function parseSentence(sentence: string, si: number, ctx: Ctx): void {
  for (const u of UNSUPPORTED_PATTERNS) {
    if (u.re.test(sentence)) {
      issue(ctx, { level: 'error', code: 'P_UNSUPPORTED', sentenceIndex: si, message: `Unsupported: ${u.feature} ("${sentence}").`, suggestion: u.explanation });
      return;
    }
  }
  let text = sentence;
  let delayMs: number | undefined;
  let pulseMs: number | undefined;
  let offDelayMs: number | undefined;
  let count: Statement['count'];
  let afterCond: string | null = null;

  // Count source: "counted by the photo eye", "using sensor b".
  let countSource: string | undefined;
  const srcM = text.match(/\b(?:counted|detected|sensed|measured)\s+(?:by|with|using)\s+(.+?)(?=$|,|\s+(?:and|then|when|if)\b)|\b(?:using|from)\s+(?:the\s+)?(.+?(?:sensor|eye|switch|detector))\b/);
  if (srcM) {
    const r = resolveDevice(srcM[1] ?? srcM[2], ctx);
    if (r && !r.error && r.role === 'input') {
      countSource = r.tag;
      commitEntity(ctx, r, si, 'input');
      text = text.replace(srcM[0], '').trim();
    }
  }
  // Keep-on / off-delay: "keep the fan running for 10 seconds after the motor stops".
  const tof = text.match(new RegExp(`\\bfor\\s+(?:another\\s+|an extra\\s+)?${NUM}\\s+(${UNIT_RE})\\s+after\\s+(.+)$`));
  if (tof && /\b(keep|continue|remain|stay|run on|keeps|continues)\b/.test(text)) {
    offDelayMs = Math.round(parseFloat(tof[1]) * TIME_UNITS[tof[2]]);
    afterCond = tof[3];
    text = text.slice(0, tof.index).replace(/\b(keep|keeps|continue|continues|remain|stay)\b/, 'turn on').replace(/\b(running|on|operating|working)\b\s*$/, '').trim();
    decide(ctx, si, 'off-delay', `"for ${tof[1]} ${tof[2]} after …" with keep/continue → off-delay timer (TOF) ${offDelayMs} ms`);
  }
  // "N seconds after COND" → on-delay with explicit condition.
  const dly = text.match(new RegExp(`\\b${NUM}\\s+(${UNIT_RE})\\s+after\\s+(.+)$`));
  if (!offDelayMs && dly) {
    delayMs = Math.round(parseFloat(dly[1]) * TIME_UNITS[dly[2]]);
    afterCond = dly[3];
    text = text.slice(0, dly.index).trim();
    decide(ctx, si, 'on-delay', `"${dly[1]} ${dly[2]} after …" → on-delay timer (TON) ${delayMs} ms`);
  }
  // "after / wait / delay of N seconds".
  const ad = text.match(new RegExp(`\\b(?:after(?: a delay of)?|wait(?: for)?|delay(?: of)?|with a delay of)\\s+${NUM}\\s+(${UNIT_RE})\\b(?:\\s+(?:and|then))?`));
  if (!offDelayMs && !delayMs && ad) {
    delayMs = Math.round(parseFloat(ad[1]) * TIME_UNITS[ad[2]]);
    text = (text.slice(0, ad.index) + ' ' + text.slice(ad.index! + ad[0].length)).replace(/\s+/g, ' ').replace(/^,|,$/g, '').trim();
    decide(ctx, si, 'on-delay', `"${ad[0].trim()}" → on-delay timer (TON) ${delayMs} ms`);
  }
  // Pulse: "for N seconds".
  const pl = text.match(new RegExp(`\\bfor\\s+${NUM}\\s+(${UNIT_RE})\\b`));
  if (!offDelayMs && pl && !/\b(has been|have been|been)\b/.test(text.slice(0, pl.index))) {
    pulseMs = Math.round(parseFloat(pl[1]) * TIME_UNITS[pl[2]]);
    text = (text.slice(0, pl.index) + ' ' + text.slice(pl.index! + pl[0].length)).replace(/\s+/g, ' ').trim();
    decide(ctx, si, 'pulse', `"${pl[0]}" → pulse timer (TP) ${pulseMs} ms`);
  }
  // Count: "after 10 products", "after counting 10 bottles".
  const cnt = text.match(new RegExp(`\\b(?:after|when|once)\\s+(?:counting\\s+)?(\\d+)\\s+(${COUNT_RE})\\b(?:\\s+(?:have|has)\\s+(?:been\\s+)?(?:counted|passed|detected|produced))?`));
  if (cnt) {
    count = { preset: parseInt(cnt[1], 10), noun: cnt[2], sourceTag: countSource };
    text = (text.slice(0, cnt.index) + ' ' + text.slice(cnt.index! + cnt[0].length)).replace(/\s+/g, ' ').trim();
    decide(ctx, si, 'counter', `"${cnt[0]}" → up counter (CTU) preset ${count.preset}`);
  }

  const segs = splitByMarkers(text);
  let actionText = '';
  const triggers: string[] = [];
  const permissives: Array<{ text: string; negate: boolean }> = [];
  const untils: string[] = [];
  if (afterCond) triggers.push(afterCond);

  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    if (s.marker === null) {
      actionText = actionText ? `${actionText} ${s.text}` : s.text;
      continue;
    }
    let condText = s.text;
    if (i === 0 && !segs.some((x) => x.marker === null && x.text)) {
      // Leading condition: separate condition from action.
      const split = splitLeadingCondition(s.text, ctx);
      if (!split) {
        issue(ctx, { level: 'error', code: 'P_NO_ACTION', sentenceIndex: si, message: `No action found in "${sentence}".`, suggestion: 'Say what should happen, e.g. "turn on the conveyor motor".' });
        return;
      }
      condText = split.cond;
      actionText = split.action;
    }
    switch (s.marker) {
      case 'only when':
      case 'only if':
      case 'while':
      case 'as long as':
      case 'provided':
      case 'provided that':
        permissives.push({ text: condText, negate: false });
        break;
      case 'unless':
        permissives.push({ text: condText, negate: true });
        break;
      case 'until':
        untils.push(condText);
        break;
      case 'before':
        issue(ctx, { level: 'error', code: 'P_AMBIGUOUS_ORDER', sentenceIndex: si, message: `"before ${condText}" describes an ordering that cannot be converted to scan logic unambiguously.`, suggestion: 'Describe each action with its own triggering condition ("when …, turn on …").' });
        return;
      default:
        triggers.push(condText);
    }
  }

  // Compound actions: "latch the alarm and stop the motor" → one statement per verb.
  const verbAlt = alt([...ON_VERBS, ...OFF_VERBS, 'latch', 'unlatch', 'reset']);
  const actionParts = prepAction(actionText).split(new RegExp(`\\s*(?:,\\s*)?\\band\\s+(?:then\\s+)?(?=(?:${verbAlt})(?:s|es|ed|d)?\\b)|\\s*,\\s*(?=(?:${verbAlt})\\b)`));
  const actions: ParsedAction[] = [];
  for (const part of actionParts) {
    const a = parseAction(part);
    if (!a) {
      issue(ctx, { level: 'error', code: 'P_NO_ACTION', sentenceIndex: si, message: `No action found in "${actionParts.length > 1 ? part : sentence}".`, suggestion: 'Use an action verb such as "turn on", "start", "stop", "open", "close".' });
      return;
    }
    actions.push(a);
  }
  if (actions.length > 1) decide(ctx, si, 'compound-action', `${actions.length} actions share the same condition`);

  // Conditions (shared by all actions of the sentence).
  let baseTrigger: Cond | null = null;
  for (const t of triggers) {
    const c = parseCondition(t, ctx, si);
    if (!c) return;
    baseTrigger = andCond(baseTrigger, c);
  }
  let basePermissive: Cond | null = null;
  for (const p of permissives) {
    const c = parseCondition(p.text, ctx, si);
    if (!c) return;
    basePermissive = andCond(basePermissive, p.negate ? negateCond(c) : c);
  }
  // A count used as a condition atom is promoted to the statement's counter spec.
  const pullCount = (c: Cond | null): Cond | null => {
    if (!c) return c;
    if (c.t === 'count') {
      count = { preset: c.preset, noun: c.noun, sourceTag: countSource };
      decide(ctx, si, 'counter', `"${c.preset} ${c.noun}" → up counter (CTU) preset ${c.preset}`);
      return null;
    }
    if (c.t === 'and' || c.t === 'or') {
      const items = c.items.map(pullCount).filter((x): x is Cond => !!x);
      return items.length === 0 ? null : items.length === 1 ? items[0] : { ...c, items };
    }
    return c;
  };
  baseTrigger = pullCount(baseTrigger);

  for (const action of actions) {
    let trigger = baseTrigger;
    let permissive = basePermissive;

    // Resolve targets.
    let targets: Statement['targets'] = [];
    const targetTags: string[] = [];
    const allM = action.phrases.join(' ').match(/^(?:everything|all outputs|all|the machine|machine|the whole machine|the system|system|all (motors|pumps|fans|conveyors|valves|lamps))$/);
    if (allM) {
      const dt = allM[1] ? DEVICE_KEYWORDS.find((k) => k.phrase === allM[1].replace(/s$/, ''))?.deviceType : undefined;
      targets = { all: true, deviceType: dt };
      decide(ctx, si, 'all-outputs', `"${action.phrases.join(' ')}" → applies to all ${dt ? dt.toLowerCase() + ' ' : ''}outputs`);
    } else if (action.kind !== 'RESET_COUNTER') {
      for (const p of action.phrases) {
        const r = resolveDevice(p, ctx, { expect: 'output' });
        if (!r || r.error) {
          issue(ctx, { level: 'error', code: r?.error ? 'P_AMBIGUOUS_DEVICE' : 'P_UNKNOWN_DEVICE', sentenceIndex: si, message: r?.error ?? `Cannot identify the output device "${p}".`, suggestion: 'Name an output device such as motor, conveyor, pump, valve, lamp, buzzer, heater.' });
          return;
        }
        if (r.role === 'input') {
          issue(ctx, { level: 'error', code: 'P_WRITE_INPUT', sentenceIndex: si, tag: r.tag, message: `"${p}" is an input device (${r.deviceType}) and cannot be switched by the PLC.`, suggestion: 'Check the transcription: the action target must be an output device.' });
          return;
        }
        const e = commitEntity(ctx, r, si, 'output');
        e.actionTarget = true;
        e.role = 'output';
        if (!targetTags.includes(e.tag)) targetTags.push(e.tag);
      }
      targets = targetTags;
    }

    if (action.kind === 'RESET_COUNTER') {
      if (!trigger || trigger.t !== 'atom' || trigger.neg) {
        issue(ctx, { level: 'error', code: 'P_COUNTER_RESET', sentenceIndex: si, message: 'A counter reset must name a single input, e.g. "reset the counter when the reset button is pressed".' });
        return;
      }
      ctx.counterResets['*'] = trigger.tag;
      ctx.rows.push({ element: 'Counter reset', value: trigger.tag, sentenceIndex: si });
      decide(ctx, si, 'counter-reset', `Counter reset input → ${trigger.tag}`);
      continue;
    }

    // Missing trigger handling.
    if (!trigger && !count) {
      if (permissive && action.kind === 'ON' && (action.verb === 'start' || action.verb === 'run')) {
        const r: Resolved = { tag: 'START_BUTTON', role: 'input', deviceType: 'Push button', analog: false, safety: false, phrase: 'start' };
        commitEntity(ctx, r, si, 'input', 'BOOL', true);
        trigger = { t: 'atom', tag: 'START_BUTTON', neg: false };
        issue(ctx, {
          level: 'assumption', code: 'P_ASSUMED_TRIGGER', sentenceIndex: si, tag: 'START_BUTTON',
          message: `"${sentence}" gives a permissive but no trigger. Assumed the start command comes from push button START_BUTTON.`,
          suggestion: 'Accept, or rename START_BUTTON in the tag table, or say "when the start button is pressed …".',
        });
      } else if (permissive && action.kind === 'OFF') {
        // "stop the motor unless the guard is closed" → losing the permissive is the stop condition.
        trigger = negateCond(permissive);
        permissive = null;
        decide(ctx, si, 'stop-permissive', 'OFF action with only a permissive: the output is turned off whenever the permissive is lost');
      } else {
        const what = delayMs ? `after ${delayMs / 1000} s of what` : action.kind === 'ON' || action.kind === 'SET' ? 'when it should turn on' : 'when it should turn off';
        issue(ctx, {
          level: 'error', code: 'P_MISSING_CONDITION', sentenceIndex: si,
          message: `"${sentence}" has no condition: ${what}?`,
          suggestion: delayMs
            ? `Name the event that starts the timer, e.g. "start the pump ${delayMs / 1000} seconds after the start button is pressed".`
            : 'Add a condition, e.g. "when the start button is pressed".',
        });
        // Still record recognised elements for the analysis table.
        targetTags.forEach((t) => ctx.rows.push({ element: 'Output', value: t, sentenceIndex: si }));
        if (delayMs) ctx.rows.push({ element: 'Timer', value: `TON, preset ${delayMs} ms`, sentenceIndex: si });
        return;
      }
    }

    ctx.statements.push({
      id: `ST${++ctx.stmtSeq}`,
      sentenceIndex: si,
      text: sentence,
      action: action.kind,
      targets,
      trigger,
      permissive,
      delayMs,
      pulseMs,
      offDelayMs,
      count,
    });
    if (Array.isArray(targets) && targets.length) ctx.lastTargets = targets;
    for (const u of untils) {
      const c = parseCondition(u, ctx, si);
      if (!c) return;
      ctx.statements.push({ id: `ST${++ctx.stmtSeq}`, sentenceIndex: si, text: sentence, action: action.kind === 'ON' ? 'OFF' : 'ON', targets, trigger: c, permissive: null });
      decide(ctx, si, 'until', `"until ${u}" → opposite action when the condition becomes TRUE`);
    }
  }
}

// ======================================================================= public API
export function condToText(c: Cond | null): string {
  if (!c) return '—';
  switch (c.t) {
    case 'atom':
      return c.neg ? `NOT ${c.tag}` : c.tag;
    case 'cmp':
      return `${c.tag} ${{ EQ: '=', NE: '<>', GT: '>', GE: '>=', LT: '<', LE: '<=' }[c.op]} ${c.value}`;
    case 'and':
      return c.items.map((i) => (i.t === 'or' ? `(${condToText(i)})` : condToText(i))).join(' AND ');
    case 'or':
      return c.items.map(condToText).join(' OR ');
    case 'delayed':
      return `(${condToText(c.cond)}) for ${c.ms} ms`;
    case 'count':
      return `${c.preset} ${c.noun}`;
    case 'not':
      return `NOT (${condToText(c.cond)})`;
  }
}

function condHasOp(c: Cond | null, op: 'and' | 'or'): boolean {
  if (!c) return false;
  if (c.t === op) return true;
  if (c.t === 'and' || c.t === 'or') return c.items.some((i) => condHasOp(i, op));
  if (c.t === 'delayed') return condHasOp(c.cond, op);
  return false;
}

const LEADING_MARKERS = new Set(['when', 'whenever', 'if', 'once', 'as soon as']);
const COMPARE_WORDS = new Set(['above', 'below', 'over', 'under', 'greater', 'less', 'more', 'higher', 'lower', 'exceeds', 'equals', 'equal', 'reaches', 'reached', 'least', 'most', 'full', 'empty']);
const VERB_LIST = [...ON_VERBS, ...OFF_VERBS, 'latch', 'unlatch', 'reset'].map((v) => v.split(' ')).sort((a, b) => b.length - a.length);
const MARKER_LIST = [...CONDITION_MARKERS].map((m) => m.split(' ')).sort((a, b) => b.length - a.length);

/**
 * Split unpunctuated speech ("when A turn on B when C turn off B") into clauses.
 * A cut is made only when the current clause is already complete (it has an action and a
 * condition) and a new leading condition marker, or a new action after a satisfied
 * condition, begins. Otherwise text is left untouched for the sentence parser.
 */
export function splitClauses(sentence: string): string[] {
  const words = sentence.split(/\s+/).filter(Boolean);
  const bare = words.map((w) => w.replace(/[,]/g, ''));
  const clauses: string[][] = [];
  let cur: string[] = [];
  let hasAction = false;
  let hasCond = false;
  let inCond = false;
  let condHasState = false;
  const reset = () => {
    if (cur.length) clauses.push(cur);
    cur = [];
    hasAction = false;
    hasCond = false;
    inCond = false;
    condHasState = false;
  };
  const verbLen = (i: number): number => {
    for (const v of VERB_LIST) {
      const ok = v.every((w, k) => bare[i + k] === w || (k === 0 && [w + 's', w + 'es', w + 'ed', w + 'd'].includes(bare[i])));
      if (!ok) continue;
      const nxt = bare.slice(i + v.length).join(' ');
      if (['start', 'stop', 'reset', 'run'].includes(v[0]) && v.length === 1 && BUTTON_FOLLOWERS.some((f) => nxt === f || nxt.startsWith(f + ' '))) return 0;
      if (i > 0 && bare[i - 1] === 'emergency') return 0;
      return v.length;
    }
    return 0;
  };
  for (let i = 0; i < words.length; ) {
    const marker = MARKER_LIST.find((m) => m.every((w, k) => bare[i + k] === w));
    if (marker) {
      const leading = LEADING_MARKERS.has(marker.join(' '));
      if (leading && cur.length && hasAction && hasCond) reset();
      cur.push(...words.slice(i, i + marker.length));
      inCond = true;
      hasCond = true;
      condHasState = false;
      i += marker.length;
      continue;
    }
    const w = bare[i];
    const isState = STATE_WORDS.has(w) || COMPARE_WORDS.has(w) || /^\d/.test(w);
    const vl = verbLen(i);
    const asVerb = vl > 0 && (!isState || (condHasState && ['the', 'a', 'an', 'all'].includes(bare[i + vl] ?? '')));
    if (asVerb) {
      if (inCond && condHasState) {
        if (hasAction) {
          reset();
          hasCond = false;
        }
        hasAction = true;
        inCond = false;
      } else if (!inCond) {
        hasAction = true;
      }
      cur.push(...words.slice(i, i + vl));
      i += vl;
      continue;
    }
    if (isState && inCond) condHasState = true;
    cur.push(words[i]);
    i++;
  }
  reset();
  return clauses
    .map((c) => c.join(' ').replace(/^(?:and|then|also|so)\s+/, '').replace(/\s+(?:and|then|also)$/, '').replace(/[,\s]+$/, '').trim())
    .filter(Boolean);
}

export function parseInstruction(raw: string): ParseResult {
  const ctx: Ctx = { entities: new Map(), issues: [], decisions: [], rows: [], statements: [], lastTargets: [], issueSeq: 0, stmtSeq: 0, counterResets: {} };
  const original = raw;
  if (!raw || !raw.trim()) {
    issue(ctx, { level: 'error', code: 'P_EMPTY', message: 'The instruction is empty.' });
    return { original, normalized: '', sentences: [], entities: [], statements: [], issues: ctx.issues, decisions: [], rows: [], counterResets: {} };
  }
  const norm = normalize(raw);
  // Speech recognisers produce no punctuation: split run-on text into clauses first.
  const sentences: string[] = [];
  const splitNotes: Array<{ index: number; from: string; count: number }> = [];
  for (const s of norm.sentences) {
    const parts = splitClauses(s);
    if (parts.length > 1) splitNotes.push({ index: sentences.length, from: s, count: parts.length });
    sentences.push(...parts);
  }
  for (const n of splitNotes) decide(ctx, n.index, 'clause-split', `Unpunctuated text split into ${n.count} clauses at condition/action boundaries: "${n.from}"`);
  const normalizedText = sentences.join('. ');
  sentences.forEach((s, i) => parseSentence(s, i, ctx));

  // Counters: resolve count input and reset input. Defaults are assumptions the user must accept.
  for (const st of ctx.statements) {
    if (!st.count) continue;
    if (!st.count.sourceTag) {
      const sensors = [...ctx.entities.values()].filter((e) => e.role === 'input' && e.dataType === 'BOOL' && /sensor|photo|proximity|detector|encoder/i.test(e.deviceType));
      let tag: string;
      if (sensors.length === 1) {
        tag = sensors[0].tag;
      } else {
        const noun = st.count.noun.replace(/(es|s)$/, '').replace(/box$/, 'box');
        tag = toTagName([noun, 'sensor']);
        commitEntity(ctx, { tag, role: 'input', deviceType: 'Photoelectric sensor', analog: false, safety: false, phrase: `${noun} sensor` }, st.sentenceIndex, 'input', 'BOOL', true);
      }
      st.count.sourceTag = tag;
      issue(ctx, {
        level: 'assumption', code: 'P_ASSUMED_COUNT_INPUT', sentenceIndex: st.sentenceIndex, tag,
        message: `The instruction does not say which input counts the ${st.count.noun}. Assumed ${tag} (one count per rising edge).`,
        suggestion: `Accept, rename the tag, or say "… counted by the <sensor name>".`,
      });
    }
    if (ctx.counterResets['*']) {
      st.count.resetTag = ctx.counterResets['*'];
    } else {
      // Default: reset by the trigger that turns the same output on (typically the start button).
      const targets = Array.isArray(st.targets) ? st.targets : [];
      const onSt = ctx.statements.find((o) => o !== st && o.action === 'ON' && Array.isArray(o.targets) && o.targets.some((t) => targets.includes(t)) && o.trigger?.t === 'atom' && !o.trigger.neg);
      let tag: string;
      if (onSt && onSt.trigger?.t === 'atom') tag = onSt.trigger.tag;
      else {
        tag = 'COUNTER_RESET';
        commitEntity(ctx, { tag, role: 'input', deviceType: 'Push button', analog: false, safety: false, phrase: 'counter reset' }, st.sentenceIndex, 'input', 'BOOL', true);
      }
      st.count.resetTag = tag;
      issue(ctx, {
        level: 'assumption', code: 'P_ASSUMED_COUNT_RESET', sentenceIndex: st.sentenceIndex, tag,
        message: `No counter reset was described. Assumed the count of ${st.count.noun} resets when ${tag} is TRUE.`,
        suggestion: 'Accept, or add "reset the counter when the reset button is pressed".',
      });
    }
  }

  // Output-type devices that are only read become feedback inputs (assumption).
  const written = new Set<string>();
  for (const st of ctx.statements) if (Array.isArray(st.targets)) st.targets.forEach((t) => written.add(t));
  for (const e of ctx.entities.values()) {
    if (e.role === 'output' && !written.has(e.tag) && e.readInCondition && !e.actionTarget) {
      e.role = 'input';
      e.feedback = true;
      issue(ctx, {
        level: 'assumption', code: 'P_FEEDBACK_INPUT', tag: e.tag, sentenceIndex: e.sentences[0],
        message: `${e.tag} is used as a condition but never controlled by this instruction. Treated as a feedback input signal (e.g. running feedback).`,
        suggestion: 'Accept, or describe when this device is switched on and off.',
      });
    }
  }
  // Analysis rows.
  for (const e of ctx.entities.values()) {
    ctx.rows.push({ element: e.role === 'input' ? (e.dataType === 'REAL' ? 'Analog input' : 'Input') : e.role === 'output' ? 'Output' : 'Internal', value: e.tag, sentenceIndex: e.sentences[0] });
  }
  for (const st of ctx.statements) {
    const tg = Array.isArray(st.targets) ? st.targets.join(', ') : `ALL${st.targets.deviceType ? ' ' + st.targets.deviceType.toUpperCase() : ''} OUTPUTS`;
    ctx.rows.push({ element: 'Action', value: `${st.action} → ${tg}`, sentenceIndex: st.sentenceIndex });
    if (st.trigger) ctx.rows.push({ element: 'Condition', value: condToText(st.trigger), sentenceIndex: st.sentenceIndex });
    if (st.permissive) ctx.rows.push({ element: 'Interlock / permissive', value: condToText(st.permissive), sentenceIndex: st.sentenceIndex });
    if (condHasOp(st.trigger, 'and') || st.permissive) ctx.rows.push({ element: 'Logic', value: 'AND', sentenceIndex: st.sentenceIndex });
    if (condHasOp(st.trigger, 'or')) ctx.rows.push({ element: 'Logic', value: 'OR', sentenceIndex: st.sentenceIndex });
    if (st.delayMs) ctx.rows.push({ element: 'Timer', value: `TON, preset ${st.delayMs} ms`, sentenceIndex: st.sentenceIndex });
    if (st.pulseMs) ctx.rows.push({ element: 'Timer', value: `TP, preset ${st.pulseMs} ms`, sentenceIndex: st.sentenceIndex });
    if (st.offDelayMs) ctx.rows.push({ element: 'Timer', value: `TOF, preset ${st.offDelayMs} ms`, sentenceIndex: st.sentenceIndex });
    if (st.count) ctx.rows.push({ element: 'Counter', value: `CTU, preset ${st.count.preset} (${st.count.noun})`, sentenceIndex: st.sentenceIndex });
  }
  if (ctx.statements.length === 0 && !ctx.issues.some((i) => i.level === 'error')) {
    issue(ctx, { level: 'error', code: 'P_NOTHING', message: 'No machine instruction could be recognised.', suggestion: 'Describe conditions and actions, e.g. "When the start button is pressed, turn on the conveyor motor."' });
  }
  return {
    original,
    normalized: normalizedText,
    sentences,
    entities: [...ctx.entities.values()],
    statements: ctx.statements,
    issues: ctx.issues,
    decisions: ctx.decisions,
    rows: ctx.rows,
    counterResets: ctx.counterResets,
  };
}
