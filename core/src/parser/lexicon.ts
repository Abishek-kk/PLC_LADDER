/**
 * Keyword dictionaries for the deterministic instruction parser.
 * All matching is done on normalised (lower-case, number-converted) text.
 */

export type DeviceRole = 'input' | 'output';

export interface DeviceKeyword {
  /** Phrase as it appears in normalised text (may be multi-word). */
  phrase: string;
  role: DeviceRole;
  /** Device category shown in the analysis table. */
  deviceType: string;
  /** Whether a comparison against a number makes this an analog signal. */
  analog?: boolean;
  safety?: boolean;
}

/** Ordered longest-first at load so multi-word phrases win. */
export const DEVICE_KEYWORDS: DeviceKeyword[] = ([
  // ---- inputs
  { phrase: 'emergency stop button', role: 'input', deviceType: 'Emergency stop', safety: true },
  { phrase: 'emergency stop', role: 'input', deviceType: 'Emergency stop', safety: true },
  { phrase: 'estop', role: 'input', deviceType: 'Emergency stop', safety: true },
  { phrase: 'limit switch', role: 'input', deviceType: 'Limit switch' },
  { phrase: 'selector switch', role: 'input', deviceType: 'Selector switch' },
  { phrase: 'guard switch', role: 'input', deviceType: 'Guard switch', safety: true },
  { phrase: 'safety guard', role: 'input', deviceType: 'Guard switch', safety: true },
  { phrase: 'guard', role: 'input', deviceType: 'Guard switch', safety: true },
  { phrase: 'door', role: 'input', deviceType: 'Door switch', safety: true },
  { phrase: 'gate', role: 'input', deviceType: 'Gate switch', safety: true },
  { phrase: 'pressure switch', role: 'input', deviceType: 'Pressure switch' },
  { phrase: 'float switch', role: 'input', deviceType: 'Level switch' },
  { phrase: 'level switch', role: 'input', deviceType: 'Level switch' },
  { phrase: 'flow switch', role: 'input', deviceType: 'Flow switch' },
  { phrase: 'temperature sensor', role: 'input', deviceType: 'Temperature sensor', analog: true },
  { phrase: 'pressure sensor', role: 'input', deviceType: 'Pressure sensor', analog: true },
  { phrase: 'level sensor', role: 'input', deviceType: 'Level sensor', analog: true },
  { phrase: 'flow sensor', role: 'input', deviceType: 'Flow sensor', analog: true },
  { phrase: 'proximity sensor', role: 'input', deviceType: 'Proximity sensor' },
  { phrase: 'photoelectric sensor', role: 'input', deviceType: 'Photoelectric sensor' },
  { phrase: 'photo sensor', role: 'input', deviceType: 'Photoelectric sensor' },
  { phrase: 'photo eye', role: 'input', deviceType: 'Photoelectric sensor' },
  { phrase: 'product sensor', role: 'input', deviceType: 'Photoelectric sensor' },
  { phrase: 'overload', role: 'input', deviceType: 'Overload relay' },
  { phrase: 'thermostat', role: 'input', deviceType: 'Thermostat' },
  { phrase: 'encoder', role: 'input', deviceType: 'Encoder' },
  { phrase: 'detector', role: 'input', deviceType: 'Sensor' },
  { phrase: 'sensor', role: 'input', deviceType: 'Sensor' },
  { phrase: 'button', role: 'input', deviceType: 'Push button' },
  { phrase: 'switch', role: 'input', deviceType: 'Switch' },
  { phrase: 'temperature', role: 'input', deviceType: 'Temperature (analog)', analog: true },
  { phrase: 'pressure', role: 'input', deviceType: 'Pressure (analog)', analog: true },
  { phrase: 'level', role: 'input', deviceType: 'Level (analog)', analog: true },
  { phrase: 'flow', role: 'input', deviceType: 'Flow (analog)', analog: true },
  // ---- outputs
  { phrase: 'motor', role: 'output', deviceType: 'Motor' },
  { phrase: 'conveyor', role: 'output', deviceType: 'Conveyor' },
  { phrase: 'pump', role: 'output', deviceType: 'Pump' },
  { phrase: 'fan', role: 'output', deviceType: 'Fan' },
  { phrase: 'blower', role: 'output', deviceType: 'Fan' },
  { phrase: 'valve', role: 'output', deviceType: 'Valve' },
  { phrase: 'solenoid', role: 'output', deviceType: 'Solenoid' },
  { phrase: 'lamp', role: 'output', deviceType: 'Indicator lamp' },
  { phrase: 'light', role: 'output', deviceType: 'Indicator lamp' },
  { phrase: 'indicator', role: 'output', deviceType: 'Indicator lamp' },
  { phrase: 'beacon', role: 'output', deviceType: 'Indicator lamp' },
  { phrase: 'buzzer', role: 'output', deviceType: 'Buzzer' },
  { phrase: 'horn', role: 'output', deviceType: 'Buzzer' },
  { phrase: 'siren', role: 'output', deviceType: 'Buzzer' },
  { phrase: 'alarm', role: 'output', deviceType: 'Alarm' },
  { phrase: 'heater', role: 'output', deviceType: 'Heater' },
  { phrase: 'compressor', role: 'output', deviceType: 'Compressor' },
  { phrase: 'actuator', role: 'output', deviceType: 'Actuator' },
  { phrase: 'cylinder', role: 'output', deviceType: 'Actuator' },
  { phrase: 'contactor', role: 'output', deviceType: 'Contactor' },
  { phrase: 'relay', role: 'output', deviceType: 'Relay' },
  { phrase: 'mixer', role: 'output', deviceType: 'Mixer' },
  { phrase: 'agitator', role: 'output', deviceType: 'Mixer' },
  { phrase: 'drive', role: 'output', deviceType: 'Drive' },
] as DeviceKeyword[]).sort((a, b) => b.phrase.split(' ').length - a.phrase.split(' ').length || b.phrase.length - a.phrase.length);

/** Words that can qualify a device ("red lamp", "pump 1", "sensor a"). Everything not in STOPWORDS may be a modifier. */
export const STOPWORDS = new Set([
  'the', 'a', 'an', 'is', 'are', 'be', 'been', 'being', 'was', 'were', 'gets', 'get', 'got', 'should', 'must', 'will', 'shall',
  'would', 'can', 'could', 'has', 'have', 'had', 'to', 'of', 'that', 'this', 'it', 'its', 'then', 'please', 'also', 'immediately',
  'automatically', 'just', 'so', 'we', 'i', 'you', 'our', 'my', 'your', 'need', 'needs', 'want', 'like', 'make', 'sure', 'by', 'from',
  'with', 'for', 'at', 'in', 'on', 'off', 'up', 'down', 'and', 'or', 'not', 'no', 'all', 'any', 'every', 'each', 'machine', 'system',
]);

/** State words in conditions → polarity (true = signal TRUE). */
export const POSITIVE_STATES = [
  'pressed', 'pushed', 'activated', 'actuated', 'triggered', 'detected', 'detects', 'detecting', 'on', 'active', 'high', 'true',
  'made', 'tripped', 'trips', 'running', 'runs', 'started', 'starts', 'energized', 'operating', 'closed', 'closes', 'present',
  'blocked', 'healthy', 'ok', 'reached', 'operated', 'engaged', 'sees',
];
export const NEGATIVE_STATES = [
  'released', 'deactivated', 'inactive', 'low', 'false', 'stopped', 'stops', 'opened', 'opens', 'open', 'clear', 'cleared',
  'absent', 'de energized', 'deenergized', 'off',
];

/** Device phrases for which "closed"/"open" is a named contact state (tag gets _CLOSED suffix). */
export const CLOSEABLE_DEVICES = new Set(['guard', 'safety guard', 'door', 'gate', 'guard switch']);

export const ON_VERBS = [
  'turn on', 'switch on', 'start up', 'start', 'run', 'energize', 'activate', 'enable', 'open', 'light up', 'light',
  'illuminate', 'sound', 'operate', 'begin', 'power on', 'engage', 'extend',
];
export const OFF_VERBS = [
  'turn off', 'switch off', 'shut off', 'shut down', 'stop', 'de energize', 'deenergize', 'deactivate', 'disable', 'close',
  'halt', 'extinguish', 'silence', 'power off', 'disengage', 'retract', 'cut off',
];
/** Words after "start"/"stop" that make them a device name rather than a verb. */
export const BUTTON_FOLLOWERS = ['button', 'push button', 'pushbutton', 'pb', 'switch', 'signal', 'command', 'key', 'input', 'is', 'was', 'gets', 'pressed'];

export const CONDITION_MARKERS = [
  'only when', 'only if', 'as soon as', 'as long as', 'provided that', 'provided', 'whenever', 'when', 'if', 'once', 'while',
  'unless', 'until', 'after', 'before',
];

export const TIME_UNITS: Record<string, number> = {
  ms: 1, millisecond: 1, milliseconds: 1,
  s: 1000, sec: 1000, secs: 1000, second: 1000, seconds: 1000,
  min: 60_000, mins: 60_000, minute: 60_000, minutes: 60_000,
  hour: 3_600_000, hours: 3_600_000,
};

export const COUNT_NOUNS = [
  'products', 'product', 'items', 'item', 'pieces', 'piece', 'parts', 'part', 'pulses', 'pulse', 'bottles', 'bottle', 'boxes',
  'box', 'cans', 'can', 'cartons', 'carton', 'cycles', 'cycle', 'counts', 'objects', 'object', 'packages', 'package', 'units',
];

/** Phrases the parser recognises but cannot safely implement. Reported as unsupported, never approximated. */
export const UNSUPPORTED_PATTERNS: Array<{ re: RegExp; feature: string; explanation: string }> = [
  { re: /\b(blink|blinks|blinking|flash|flashes|flashing)\b/, feature: 'Flashing / oscillator output', explanation: 'Flashing needs an oscillator built from two timers. Describe it explicitly or build it in the Ladder Editor.' },
  { re: /\bpid\b|\bclosed loop\b/, feature: 'PID control', explanation: 'PID requires a vendor PID library block, which is not generated.' },
  { re: /\b(modbus|profinet|ethernet ip|ethercat|profibus)\b/, feature: 'Industrial communication', explanation: 'Communication requires platform-specific communication instructions and is not generated.' },
  { re: /\b(speed|rpm|frequency|percent|%)\b.*\b(set|to|at)\b|\b(set|ramp)\b.*\b(speed|rpm|frequency)\b/, feature: 'Analog output / speed reference', explanation: 'Writing analog setpoints is not generated from speech yet. Add a MOVE box in the Ladder Editor.' },
  { re: /\bset\b.*\bto\s+-?\d/, feature: 'Analog setpoint', explanation: 'Writing numeric setpoints is not generated from speech yet. Add a MOVE box in the Ladder Editor.' },
  { re: /\b(position|servo|axis|homing|home position)\b/, feature: 'Motion control', explanation: 'Motion control requires vendor motion instructions and is not generated.' },
  { re: /\bstar delta\b|\bwye delta\b/, feature: 'Star-delta starter', explanation: 'Star-delta sequences are not generated from speech yet. Describe each contactor and its timer explicitly.' },
  { re: /\bsequence\b|\bstep \d+\b/, feature: 'Step sequencer', explanation: 'Step sequencers are not generated yet. Describe each output with its own condition.' },
];
