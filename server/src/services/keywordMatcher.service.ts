/** Keyword dictionaries used by the parser, exposed for documentation and the UI. */
import { lexicon } from '@plc/core';

export function keywordDictionary() {
  return {
    inputs: lexicon.DEVICE_KEYWORDS.filter((k) => k.role === 'input').map((k) => ({ phrase: k.phrase, deviceType: k.deviceType, analog: !!k.analog, safety: !!k.safety })),
    outputs: lexicon.DEVICE_KEYWORDS.filter((k) => k.role === 'output').map((k) => ({ phrase: k.phrase, deviceType: k.deviceType })),
    onVerbs: lexicon.ON_VERBS,
    offVerbs: lexicon.OFF_VERBS,
    conditionMarkers: lexicon.CONDITION_MARKERS,
    timeUnits: Object.keys(lexicon.TIME_UNITS),
    countNouns: lexicon.COUNT_NOUNS,
    unsupported: lexicon.UNSUPPORTED_PATTERNS.map((u) => ({ feature: u.feature, explanation: u.explanation })),
  };
}
