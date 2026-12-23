import { describe, it, expect } from 'vitest';
import { parseInstruction, condToText, buildIr, generateStructuredText, wordsToNumbers } from '../src';

const accepted = (r: ReturnType<typeof parseInstruction>) => r.issues.filter((i) => i.level === 'assumption').map((i) => i.id);
const errors = (r: ReturnType<typeof parseInstruction>) => r.issues.filter((i) => i.level === 'error');
const build = (text: string) => {
  const r = parseInstruction(text);
  return { r, b: buildIr(r, { projectName: 'Test', acceptedAssumptions: accepted(r) }) };
};
const st = (text: string) => {
  const { b } = build(text);
  expect(b.ok, JSON.stringify(b.issues)).toBe(true);
  return generateStructuredText(b.ir!, { omitTimestamp: true }).code;
};

describe('normalisation', () => {
  it('converts number words', () => {
    expect(wordsToNumbers('after five seconds')).toBe('after 5 seconds');
    expect(wordsToNumbers('twenty five items')).toBe('25 items');
    expect(wordsToNumbers('one hundred and fifty')).toBe('150');
    expect(wordsToNumbers('two point five')).toBe('2.5');
  });
});

describe('parser – spec examples', () => {
  it('1. motor start: "When START is pressed, turn ON the motor."', () => {
    const r = parseInstruction('When START is pressed, turn ON the motor.');
    expect(errors(r)).toHaveLength(0);
    expect(r.entities.map((e) => e.tag).sort()).toEqual(['MOTOR', 'START_BUTTON']);
    expect(r.statements[0].action).toBe('ON');
    expect(condToText(r.statements[0].trigger)).toBe('START_BUTTON');
  });

  it('2. motor stop: "When STOP is pressed, turn OFF the motor."', () => {
    const r = parseInstruction('When STOP is pressed, turn OFF the motor.');
    expect(r.statements[0].action).toBe('OFF');
    expect(condToText(r.statements[0].trigger)).toBe('STOP_BUTTON');
    // Only an OFF condition: building must refuse (nothing turns it on).
    const b = buildIr(r, { projectName: 'x' });
    expect(b.ok).toBe(false);
    expect(b.issues.some((i) => i.code === 'B_NO_ON_CONDITION')).toBe(true);
  });

  it('3. motor start/stop latch with coreference ("the motor" = conveyor motor)', () => {
    const code = st('When the start button is pressed, the conveyor motor should turn on. When the stop button is pressed, the motor should turn off.');
    expect(code).toContain('CONVEYOR_MOTOR := (START_BUTTON OR CONVEYOR_MOTOR) AND NOT STOP_BUTTON;');
  });

  it('4. AND condition: "Start the motor only when the safety guard is closed."', () => {
    const r = parseInstruction('Start the motor only when the safety guard is closed.');
    expect(r.entities.map((e) => e.tag)).toEqual(expect.arrayContaining(['MOTOR', 'SAFETY_GUARD_CLOSED', 'START_BUTTON']));
    const assumption = r.issues.find((i) => i.code === 'P_ASSUMED_TRIGGER');
    expect(assumption?.level).toBe('assumption');
    // Without accepting the assumption, generation is blocked.
    expect(buildIr(r, { projectName: 'x' }).ok).toBe(false);
    const b = buildIr(r, { projectName: 'x', acceptedAssumptions: [assumption!.id] });
    expect(b.ok).toBe(true);
    expect(generateStructuredText(b.ir!).code).toContain('MOTOR := START_BUTTON AND SAFETY_GUARD_CLOSED;');
  });

  it('5. OR condition: "Turn on the conveyor when sensor A or sensor B is activated."', () => {
    const r = parseInstruction('Turn on the conveyor when sensor A or sensor B is activated.');
    expect(condToText(r.statements[0].trigger)).toBe('SENSOR_A OR SENSOR_B');
    expect(st('Turn on the conveyor when sensor A or sensor B is activated.')).toContain('CONVEYOR := (SENSOR_A OR SENSOR_B);');
  });

  it('6. timer with missing trigger: "Start the pump after five seconds." asks for clarification', () => {
    const r = parseInstruction('Start the pump after five seconds.');
    const e = errors(r);
    expect(e).toHaveLength(1);
    expect(e[0].code).toBe('P_MISSING_CONDITION');
    expect(r.rows).toEqual(expect.arrayContaining([{ element: 'Timer', value: 'TON, preset 5000 ms', sentenceIndex: 0 }, { element: 'Output', value: 'PUMP', sentenceIndex: 0 }]));
  });

  it('7. counter: "Stop the conveyor after ten products." identifies CTU preset 10', () => {
    const r = parseInstruction('Stop the conveyor after ten products.');
    expect(r.statements[0].count?.preset).toBe(10);
    expect(r.issues.filter((i) => i.level === 'assumption').map((i) => i.code).sort()).toEqual(['P_ASSUMED_COUNT_INPUT', 'P_ASSUMED_COUNT_RESET']);
  });
});

describe('parser – logic and structure', () => {
  it('NOT condition', () => {
    const r = parseInstruction('Turn on the alarm lamp when the guard switch is not pressed.');
    expect(condToText(r.statements[0].trigger)).toBe('NOT GUARD_SWITCH');
  });

  it('unless → negated permissive', () => {
    const r = parseInstruction('When the start button is pressed turn on the pump unless the tank is full.');
    expect(condToText(r.statements[0].permissive)).toBe('NOT TANK_FULL');
  });

  it('timer instruction with explicit trigger generates TON', () => {
    const code = st('When the start button is pressed turn on the conveyor. When the stop button is pressed turn off the conveyor. Start the pump 5 seconds after the conveyor starts.');
    expect(code).toContain('T_PUMP_ON(IN := CONVEYOR, PT := T#5S);');
    expect(code).toContain('PUMP := T_PUMP_ON.Q;');
  });

  it('counter with named source and explicit reset', () => {
    const code = st(
      'When the start button is pressed start the conveyor. Stop the conveyor when the stop button is pressed. Stop the conveyor after 10 bottles counted by the photo eye. Reset the counter when the reset button is pressed.',
    );
    expect(code).toContain('C_CONVEYOR(CU := PHOTO_EYE, R := RESET_BUTTON, PV := 10);');
    expect(code).toContain('NOT C_CONVEYOR.Q');
  });

  it('multiple inputs', () => {
    const r = parseInstruction('When the start button is pressed and the guard is closed and the level switch is on, turn on the pump.');
    expect(condToText(r.statements[0].trigger)).toBe('START_BUTTON AND GUARD_CLOSED AND LEVEL_SWITCH');
  });

  it('multiple outputs in one action', () => {
    const r = parseInstruction('When the start button is pressed turn on the motor and the green lamp.');
    expect(r.statements[0].targets).toEqual(['MOTOR', 'GREEN_LAMP']);
  });

  it('compound actions with different verbs', () => {
    const r = parseInstruction('If the overload trips, latch the alarm and stop the motor.');
    expect(r.statements.map((s) => `${s.action}:${(s.targets as string[]).join()}`)).toEqual(['SET:ALARM', 'OFF:MOTOR']);
  });

  it('analog comparison', () => {
    const r = parseInstruction('Turn on the heater when the temperature is below 60 degrees.');
    expect(condToText(r.statements[0].trigger)).toBe('TEMPERATURE < 60');
    expect(r.entities.find((e) => e.tag === 'TEMPERATURE')?.dataType).toBe('REAL');
  });

  it('pulse and off-delay timers', () => {
    const code = st('When the proximity sensor detects a product, turn on the solenoid for 2 seconds. When the start button is pressed turn on the pump. When the stop button is pressed turn off the pump. Keep the fan running for 10 seconds after the pump stops.');
    expect(code).toContain('T_SOLENOID_PULSE(IN := PROXIMITY_SENSOR, PT := T#2S);');
    expect(code).toContain('T_FAN_HOLD(IN := PUMP, PT := T#10S);');
  });

  it('complex sequence across several sentences', () => {
    const code = st(
      'When the start button is pressed turn on the conveyor motor. When the stop button is pressed or the emergency stop is pressed turn off the conveyor motor. When the conveyor motor is running turn on the green lamp. Start the mixer 5 seconds after the conveyor motor starts.',
    );
    expect(code).toContain('CONVEYOR_MOTOR := (START_BUTTON OR CONVEYOR_MOTOR) AND NOT STOP_BUTTON AND NOT EMERGENCY_STOP;');
    expect(code).toContain('GREEN_LAMP := CONVEYOR_MOTOR;');
    expect(code).toContain('T_MIXER_ON(IN := CONVEYOR_MOTOR, PT := T#5S);');
  });
});

describe('parser – safety of interpretation', () => {
  it('missing condition', () => {
    expect(errors(parseInstruction('Turn on the motor.'))[0].code).toBe('P_MISSING_CONDITION');
  });

  it('ambiguous device reference', () => {
    const r = parseInstruction('When start is pressed turn on motor forward. When reverse is pressed turn on motor reverse. When stop is pressed turn off the motor.');
    expect(errors(r).some((e) => e.code === 'P_AMBIGUOUS_DEVICE')).toBe(true);
  });

  it('unsupported instruction', () => {
    const r = parseInstruction('Flash the warning lamp when the door is open.');
    expect(errors(r)[0].code).toBe('P_UNSUPPORTED');
  });

  it('conflicting commands', () => {
    const r = parseInstruction('When the start button is pressed turn on the pump. When the start button is pressed turn off the pump.');
    const b = buildIr(r, { projectName: 'x' });
    expect(b.ok).toBe(false);
    expect(b.issues.some((i) => i.code === 'B_CONFLICTING_COMMANDS')).toBe(true);
  });

  it('refuses to switch an input', () => {
    const r = parseInstruction('When the start button is pressed turn on the level sensor.');
    expect(errors(r)[0].code).toBe('P_WRITE_INPUT');
  });

  it('unknown device is reported, not guessed', () => {
    const r = parseInstruction('When the start button is pressed turn on the gizmo.');
    expect(errors(r)[0].code).toBe('P_UNKNOWN_DEVICE');
  });

  it('empty instruction', () => {
    expect(errors(parseInstruction('   '))[0].code).toBe('P_EMPTY');
  });

  it('preserves the original instruction and records decisions', () => {
    const text = 'When the start button is pressed, the conveyor motor should turn on. When the stop button is pressed, the motor should turn off.';
    const r = parseInstruction(text);
    expect(r.original).toBe(text);
    expect(r.decisions.some((d) => d.rule === 'coreference')).toBe(true);
  });

  it('tag overrides from the analysis table are applied', () => {
    const r = parseInstruction('When the start button is pressed turn on the motor. When the stop button is pressed turn off the motor.');
    const b = buildIr(r, { projectName: 'x', tagOverrides: { MOTOR: 'M1_CONVEYOR' } });
    expect(b.ok).toBe(true);
    expect(generateStructuredText(b.ir!).code).toContain('M1_CONVEYOR := (START_BUTTON OR M1_CONVEYOR) AND NOT STOP_BUTTON;');
  });

  it('is deterministic', () => {
    const t = 'When the start button is pressed turn on the pump. When the tank is full turn off the pump.';
    const a = buildIr(parseInstruction(t), { projectName: 'x' });
    const b = buildIr(parseInstruction(t), { projectName: 'x' });
    expect(generateStructuredText(a.ir!, { omitTimestamp: true }).code).toBe(generateStructuredText(b.ir!, { omitTimestamp: true }).code);
  });
});

describe('parser – unpunctuated speech (speech recognisers emit no punctuation)', () => {
  it('splits "when A turn on B when C turn off B" into two clauses', () => {
    const r = parseInstruction('when the start button is pressed turn on the conveyor motor when the stop button is pressed turn off the conveyor motor');
    expect(r.sentences).toEqual(['when the start button is pressed turn on the conveyor motor', 'when the stop button is pressed turn off the conveyor motor']);
    expect(r.decisions.some((d) => d.rule === 'clause-split')).toBe(true);
    expect(st('when the start button is pressed turn on the conveyor motor when the stop button is pressed turn off the conveyor motor')).toContain(
      'CONVEYOR_MOTOR := (START_BUTTON OR CONVEYOR_MOTOR) AND NOT STOP_BUTTON;',
    );
  });

  it('splits action-first clauses', () => {
    const r = parseInstruction('turn on the motor when start is pressed turn off the motor when stop is pressed');
    expect(r.sentences).toEqual(['turn on the motor when start is pressed', 'turn off the motor when stop is pressed']);
  });

  it('keeps permissives with their clause', () => {
    const r = parseInstruction('start the motor when the start button is pressed only when the guard is closed and stop it when the stop button is pressed');
    expect(r.sentences).toHaveLength(2);
    expect(condToText(r.statements[0].permissive)).toBe('GUARD_CLOSED');
    expect(r.statements[1].targets).toEqual(['MOTOR']);
  });

  it('never turns a run-on phrase into a tag', () => {
    // Even if clauses could not be split, a device name containing clause words is refused.
    const r = parseInstruction('when the stop button is pressed turn off the conveyor motor, the start button is pressed turn on the conveyor motor');
    for (const e of r.entities) expect(e.tag).not.toMatch(/TURN|PRESSED/);
  });
});

describe('parser – engineering interpretations', () => {
  it('"level is low" without a number becomes a discrete switch with a warning', () => {
    const r = parseInstruction('When the level is low open the inlet valve. When the tank is full close the inlet valve.');
    expect(condToText(r.statements[0].trigger)).toBe('LEVEL_LOW');
    expect(r.issues.find((i) => i.code === 'P_DISCRETE_LEVEL')?.level).toBe('warning');
  });

  it('stop condition equal to the inverse of the start condition gives a direct coil', () => {
    const code = st('When the motor starts turn on the fan. When the motor stops turn off the fan.');
    expect(code).toContain('FAN := MOTOR;');
  });
});
