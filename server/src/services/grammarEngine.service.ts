/**
 * Grammar rules recognised by the parser, documented for users.
 * The executable grammar lives in core/src/parser/parser.ts.
 */
export const GRAMMAR_RULES = [
  { pattern: 'When/If/Once <condition>, <action>', example: 'When the start button is pressed, turn on the conveyor motor.' },
  { pattern: '<action> when/if <condition>', example: 'Turn on the conveyor when sensor A or sensor B is activated.' },
  { pattern: '<action> only when/only if/while/provided <condition>', example: 'Start the motor only when the safety guard is closed.' },
  { pattern: '<action> unless <condition>', example: 'Turn on the pump when the start button is pressed unless the tank is full.' },
  { pattern: '<action> until <condition>', example: 'When the start button is pressed run the pump until the tank is full.' },
  { pattern: '<action> N seconds after <condition>', example: 'Start the mixer 5 seconds after the pump starts.' },
  { pattern: 'When <condition>, <action> after N seconds', example: 'When the conveyor is running, turn on the fan after 10 seconds.' },
  { pattern: '<action> for N seconds (pulse)', example: 'When the proximity sensor detects a product, turn on the solenoid for 2 seconds.' },
  { pattern: 'Keep <output> on for N seconds after <condition> (off-delay)', example: 'Keep the fan running for 10 seconds after the pump stops.' },
  { pattern: '<action> after N <items> [counted by <sensor>]', example: 'Stop the conveyor after 10 products counted by the photo eye.' },
  { pattern: 'Reset the counter when <condition>', example: 'Reset the counter when the reset button is pressed.' },
  { pattern: 'Latch/unlatch <output> when <condition>', example: 'If the overload trips, latch the alarm and stop the motor.' },
  { pattern: '<measurement> is above/below/at least N', example: 'Turn on the heater when the temperature is below 60 degrees.' },
  { pattern: 'Stop everything / all motors when <condition>', example: 'Stop everything when the emergency stop is pressed.' },
];
