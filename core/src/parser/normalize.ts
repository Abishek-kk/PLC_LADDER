/**
 * Text normalisation for the instruction parser.
 * Every transformation here is deterministic and recorded as a decision when it changes meaning-bearing text.
 */

const ONES: Record<string, number> = {
  zero: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
  eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17, eighteen: 18, nineteen: 19,
};
const TENS: Record<string, number> = { twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90 };

/** Convert spelled-out numbers ("twenty five", "one hundred and fifty", "two point five") to digits. */
export function wordsToNumbers(text: string): string {
  const tokens = text.split(/\s+/);
  const out: string[] = [];
  let i = 0;
  const isNumWord = (w: string) => w in ONES || w in TENS || w === 'hundred' || w === 'thousand';
  while (i < tokens.length) {
    const w = tokens[i];
    if (!isNumWord(w) || w === 'hundred' || w === 'thousand') {
      out.push(w);
      i++;
      continue;
    }
    let total = 0;
    let current = 0;
    let consumed = 0;
    while (i < tokens.length) {
      const t = tokens[i];
      if (t in ONES) current += ONES[t];
      else if (t in TENS) current += TENS[t];
      else if (t === 'hundred') current = (current || 1) * 100;
      else if (t === 'thousand') {
        total += (current || 1) * 1000;
        current = 0;
      } else if (t === 'and' && consumed > 0 && i + 1 < tokens.length && isNumWord(tokens[i + 1]) && /hundred|thousand/.test(tokens[i - 1])) {
        // "one hundred and fifty"
      } else break;
      i++;
      consumed++;
    }
    let value = String(total + current);
    // decimals: "two point five"
    if (tokens[i] === 'point' && i + 1 < tokens.length && tokens[i + 1] in ONES) {
      let dec = '';
      i++;
      while (i < tokens.length && tokens[i] in ONES && ONES[tokens[i]] < 10) {
        dec += String(ONES[tokens[i]]);
        i++;
      }
      value += '.' + dec;
    }
    out.push(value);
  }
  return out.join(' ');
}

const REPLACEMENTS: Array<[RegExp, string]> = [
  [/[’']/g, "'"],
  [/\bdon't\b/g, 'do not'],
  [/\bdoesn't\b/g, 'does not'],
  [/\bisn't\b/g, 'is not'],
  [/\baren't\b/g, 'are not'],
  [/\bcan't\b|\bcannot\b/g, 'can not'],
  [/\bwon't\b/g, 'will not'],
  [/\be[\s-]?stop\b/g, 'estop'],
  [/\bemergency[\s-]stop\b/g, 'emergency stop'],
  [/\bpush[\s-]?buttons?\b/g, 'button'],
  [/\bpbs?\b/g, 'button'],
  [/\bbuttons\b/g, 'button'],
  [/\bphoto[\s-]?electric\b/g, 'photoelectric'],
  [/\bphoto[\s-]?eye\b/g, 'photo eye'],
  [/\bde[\s-]energi[sz]e(d|s)?\b/g, 'de energize$1'],
  [/\benergi[sz]e/g, 'energize'],
  [/\bhalf a second\b/g, '500 ms'],
  [/\bhalf a minute\b/g, '30 seconds'],
  [/\ba (second|minute|hour)\b/g, '1 $1'],
  [/\bone second\b/g, '1 second'],
  [/(\d+(?:\.\d+)?)\s*(ms|s|sec|secs|min|mins)\b/g, '$1 $2'],
  [/(\d+(?:\.\d+)?)\s*(?:°\s*c|degrees?(?: celsius| c| fahrenheit| f)?)\b/g, '$1'],
  [/(\d+(?:\.\d+)?)\s*(?:bar|psi|kpa|pa|percent|%|liters?|litres?|l\/min|mm|cm)\b/g, '$1'],
  [/\bswitched on\b|\bturned on\b/g, 'turn on'],
  [/\bswitched off\b|\bturned off\b/g, 'turn off'],
  [/\bstarted\b(?!\s+button)/g, 'started'],
];

export interface Normalized {
  text: string;
  sentences: string[];
}

/** Lower-case, fold synonyms, convert numbers, and split into sentences. */
export function normalize(raw: string): Normalized {
  let t = raw.toLowerCase().replace(/\r/g, '');
  for (const [re, rep] of REPLACEMENTS) t = t.replace(re, rep);
  t = t.replace(/-/g, ' ');
  t = t.replace(/[^a-z0-9.,;:!?\n%' ]/g, ' ');
  t = wordsToNumbers(t.replace(/[ \t]+/g, ' ')).replace(/ ([,.;:!?])/g, '$1');
  // Sentence boundaries: . ; ! ? newline (not decimal points), and a leading "then"/"also" that starts a new statement.
  const sentences = t
    .split(/\.(?!\d)|(?<!\d)\.|[;!?\n]+/)
    .flatMap((s) => s.split(/,?\s+(?:and then|after that|afterwards|next)\s*,?\s+(?=(?:when|if|once|turn|switch|start|stop|open|close)\b)/))
    .map((s) => s.replace(/\s+/g, ' ').trim().replace(/^(?:and|also|then|so)\s+/, '').replace(/[,:]+$/, '').trim())
    .filter((s) => s.length > 0);
  return { text: sentences.join('. '), sentences };
}

/** Convert a device phrase to an IEC identifier: "conveyor motor" -> CONVEYOR_MOTOR, "pump 1" -> PUMP_1. */
export function toTagName(words: string[]): string {
  let name = words
    .join('_')
    .toUpperCase()
    .replace(/[^A-Z0-9_]/g, '_')
    .replace(/_+/g, '_')
    .replace(/^_|_$/g, '');
  if (/^\d/.test(name)) name = 'X_' + name;
  return name.slice(0, 40);
}
