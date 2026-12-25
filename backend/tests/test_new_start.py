"""'A new Start press is required before the sequence can run again': a rule about the whole process, and no command.

It names nothing that should be switched, so it was not understood, and because of that the complete sequence was withheld. Now it is read as a
`MemoryRule` of the kind NEW_START, the IR says which outputs it is about, and the ladder has to follow it: also a start button that is still
pressed when the stop ends starts nothing. What contradicts the rule is refused with the reason. All of this is simulated, and no PLC.
"""

import pytest

from plc.boolean_engine import BlockKind, lock_bit
from plc.ir_validator import validate_ir
from plc.memory_grammar import read_rule
from plc.pipeline import process_text
from plc.program_ir import MemoryRuleKind, ProgramIR
from ladder_reader import Program
from test_boolean_logic import checked_equations, on_target
from test_ir import messages
from test_semantic_rules import BOTH, NONE, ONE, ir_of, seen, style  # noqa: F401 - `style` is a fixture

REPORTED = ("When the Start button is pressed, turn ON Motor 1. After 4 seconds, start Motor 2 while keeping Motor 1 running. When Sensor 1 "
            "detects an object, stop Motor 2 but keep Motor 1 running. When the Stop button is pressed, turn OFF both motors and reset the timer.")
RULE = "A new Start press should be required before the sequence can run again"

WITH_BUTTON = [
    RULE,
    "A new Start press is required to run the sequence again.",
    "A new press of the Start button is needed before the motors can start again.",
    "Another Start press is necessary to restart the sequence.",
    "A new start command must be given before the process can begin again.",
    "Require a new Start press before the sequence can run again.",
    "Require Start to be pressed again before the motors can restart.",
    "Start must be pressed again to restart the sequence.",
    "The Start button must be pressed again before the motors can run.",
    "The operator must press Start again to run the sequence again.",
    "The sequence must not restart until Start is pressed again.",
    "The sequence should not run again until the Start button is pressed again.",
    "The motors must not start again until Start is pressed.",
    "The sequence must not start again unless Start is pressed.",
    "Do not restart the sequence until Start is pressed again.",
    "Never restart the motors without a new Start press.",
    "The sequence can run again only after Start is pressed again.",
    "The sequence may only restart when Start is pressed again.",
    "It should only start again when the Start button is pressed again.",
    "The motors must stay off until Start is pressed again.",
    "Keep both motors off until Start is pressed again.",
    "After Stop is pressed, a new Start press is required to run the sequence again.",
    "After a stop, the system must wait for a new Start press.",
    "Wait for a new Start press before running the sequence again.",
]
WITHOUT_BUTTON = [
    "A new Start is required after every stop.",
    "The sequence must not restart automatically.",
    "The motors should not restart by themselves after Stop is released.",
    "The motors must not start again when Stop is released.",
    "No automatic restart is allowed.",
    "Automatic restart must be prevented.",
]
WORDINGS = WITH_BUTTON + WITHOUT_BUTTON


def logic(text: str) -> list[str]:
    return [e["text"] for e in process_text(text)["logic"]]


# ── The reported instruction ──

def test_the_reported_instruction_gives_a_ladder(style):
    plc = Program(f"{REPORTED} {RULE}", style)
    assert plc.result["program"]["rungs"] and not messages(plc.result, "error") and "Could not interpret" not in messages(plc.result, "warning")
    assert plc.press("START_BUTTON") == ONE and plc.run(3.8) == ONE and plc.run(0.4) == BOTH
    assert plc.run(SENSOR_1=True) == ONE and plc.run(10, SENSOR_1=False) == ONE
    assert plc.run(STOP_BUTTON=True) == NONE and seen(plc, 15, STOP_BUTTON=False) == NONE
    assert plc.press("START_BUTTON") == ONE and plc.run(3.8) == ONE and plc.run(0.4) == BOTH, "the whole time begins again"


@pytest.mark.parametrize("words", WORDINGS)
def test_every_wording_is_the_same_rule(words):
    """The sequence starts only with a press anyway, so the ladder is the one without the sentence: nothing is added and nothing lost."""
    text = f"{REPORTED} {words}"
    result = process_text(text)
    rule, = ProgramIR.model_validate(result["ir"]).memory_rules
    assert rule.kind == MemoryRuleKind.NEW_START and rule.devices == ["MOTOR_1", "MOTOR_2"]
    assert rule.button == ("" if words in WITHOUT_BUTTON else "START_BUTTON")
    assert logic(text) == logic(REPORTED) and not messages(result, "error")


@pytest.mark.parametrize("words", [RULE + ".", "The motors must not restart until Start is pressed again.", "The sequence must not restart automatically."])
def test_the_place_of_the_sentence_does_not_matter(words):
    sentences = [s + "." for s in REPORTED.rstrip(".").split(". ")]
    for at in range(len(sentences) + 1):
        text = " ".join([*sentences[:at], words, *sentences[at:]])
        assert logic(text) == logic(REPORTED), text


@pytest.mark.parametrize("joined", [
    " and a new Start press should be required before the sequence can run again.", ", and keep them off until Start is pressed again.",
    ", and they must not restart until Start is pressed again.", ", but the sequence must not restart automatically."])
def test_the_rule_can_be_part_of_the_stop_sentence(joined):
    base = "Press Start to run Motor 1. After 4 seconds, start Motor 2. When Stop is pressed, turn off both motors"
    assert len(ir_of(base + joined).memory_rules) == 1
    assert logic(base + joined) == logic(f"{base}. {RULE}") != logic(base + ".")


# ── A start button that is still pressed is no new press ──

SIMPLE = "When Start is pressed, start Motor 1. Press Stop to stop Motor 1."
AGAIN = " A new Start press is required before Motor 1 can run again."


@pytest.mark.parametrize("rule", [AGAIN, " Motor 1 must not restart until Start is pressed again.", " Motor 1 must not restart automatically."])
@pytest.mark.parametrize("held", [1, 30])
def test_a_held_start_button_is_no_new_press(rule, held, style):
    plc = Program(SIMPLE + rule, style)
    assert plc.run(1, START_BUTTON=True) == ONE
    for _ in range(held):
        assert plc.scan(0.1, STOP_BUTTON=True)[1] & ONE == NONE
    assert seen(plc, 20, STOP_BUTTON=False) == NONE, "Start is still pressed, but it was not pressed anew"
    assert plc.run(1, START_BUTTON=False) == NONE
    assert plc.press("START_BUTTON") == ONE and plc.run(5) == ONE, "one press starts it, and it is stored as before"


def test_start_pressed_during_the_stop_is_no_new_press(style):
    plc = Program(SIMPLE + AGAIN, style)
    plc.run(STOP_BUTTON=True)
    assert plc.run(START_BUTTON=True) == NONE and seen(plc, 5, STOP_BUTTON=False) == NONE
    plc.run(START_BUTTON=False)
    assert plc.press("START_BUTTON") == ONE


def test_without_the_rule_the_ladder_stays_as_it_was(style):
    """The usual seal-in circuit: nobody has asked for more."""
    plc = Program(SIMPLE, style)
    assert not ir_of(SIMPLE).restart_inhibits
    plc.run(START_BUTTON=True)
    plc.run(STOP_BUTTON=True)
    assert plc.run(STOP_BUTTON=False) == ONE


@pytest.mark.parametrize("text, end", [
    ("When Start is pressed, start Motor 1. When Sensor 1 is active, stop Motor 1.", "SENSOR_1"),
    ("When Start is pressed, start Motor 1 after 2 seconds. Press Stop to stop Motor 1.", "STOP_BUTTON"),
    ("When Start is pressed and Sensor 3 is active, start Motor 1. Press Stop to stop Motor 1.", "STOP_BUTTON"),
    ("When Start is pressed and Stop is not pressed, start Motor 1. Press Stop to stop Motor 1.", "STOP_BUTTON"),
    ("When Start is pressed, start Motor 1. Stop Motor 1 3 seconds after Stop is pressed.", "STOP_BUTTON"),
    ("Press Start to run Motor 1. When the emergency stop is pressed, stop everything.", "EMERGENCY_STOP")])
def test_it_holds_for_every_end_and_every_start_with_the_button(text, end, style):
    plc = Program(text + AGAIN, style)
    plc.run(SENSOR_3=True)
    assert plc.run(4, START_BUTTON=True) == ONE
    plc.press(end)
    plc.run(4)
    assert seen(plc, 10) == NONE, "Start is still pressed"
    plc.run(SENSOR_3=False)
    assert seen(plc, 5, SENSOR_3=True) == NONE, "another signal is no press"
    plc.run(START_BUTTON=False)
    assert "MOTOR_1" in seen(plc, 4, START_BUTTON=True)


def test_a_timed_run_needs_a_new_press_as_well(style):
    plc = Program("When Start is pressed, run Motor 1 for 3 seconds." + AGAIN, style)
    assert plc.run(2, START_BUTTON=True) == ONE and plc.run(2) == NONE and seen(plc, 10) == NONE
    plc.run(START_BUTTON=False)
    assert plc.press("START_BUTTON") == ONE


def test_only_what_the_button_starts_is_meant(style):
    text = ("When Start is pressed, start Motor 1. Independently, when Sensor 2 is active, run the fan. Press Stop to stop everything. "
            "A new Start press is required before the sequence can run again.")
    ir, plc = ir_of(text), Program(text, style)
    assert ir.memory_rules[0].devices == ["MOTOR_1"]
    assert plc.run(SENSOR_2=True) == {"FAN"} and plc.run(START_BUTTON=True) == {"FAN", "MOTOR_1"} and plc.press("STOP_BUTTON") == NONE
    assert seen(plc, 5) == NONE
    plc.run(SENSOR_2=False)
    assert plc.run(SENSOR_2=True) == {"FAN"}, "the fan has nothing to do with Start"


def test_a_count_in_between_belongs_to_the_sequence(style):
    text = "Press Start to run the conveyor. After 3 boxes pass Sensor 1, stop the conveyor and turn on the lamp. Press Stop to stop everything. "
    plc = Program(text + RULE, style)
    assert ir_of(text + RULE).memory_rules[0].devices == ["CONVEYOR", "INDICATOR_LAMP"]
    assert plc.run(START_BUTTON=True) == {"CONVEYOR"}
    for _ in range(3):
        plc.press("SENSOR_1")
    assert plc.run() == {"INDICATOR_LAMP"} and plc.press("STOP_BUTTON") == NONE and seen(plc, 5) == NONE
    plc.run(START_BUTTON=False)
    assert plc.press("START_BUTTON") == {"CONVEYOR"}


@pytest.mark.parametrize("text, off, on", [
    ("Set Motor 1 when Start is pressed. Reset Motor 1 when Stop is pressed or the overload trips.", {"OVERLOAD_RELAY": True}, {"OVERLOAD_RELAY": False}),
    ("Start Motor 1 when Start is pressed, provided that the emergency stop is not active.", {"EMERGENCY_STOP": True}, {"EMERGENCY_STOP": False}),
    ("Press Start to run Motor 1. Motor 1 must only run while the safety door is closed. Press Stop to stop Motor 1.",
     {"SAFETY_DOOR": False}, {"SAFETY_DOOR": True}),
    ("Press Start to turn on Motor 1 after 2 seconds. If Stop is pressed, reset the timer.", {"STOP_BUTTON": True}, {"STOP_BUTTON": False})])
def test_whatever_ends_it_the_held_button_does_not_start_it_again(text, off, on, style):
    plc = Program(text + AGAIN, style)
    plc.run(**on)
    assert plc.run(4, START_BUTTON=True) == ONE and plc.run(**off) == NONE
    assert seen(plc, 10, **on) == NONE, "Start was not released"
    plc.run(START_BUTTON=False)
    assert plc.run(4, START_BUTTON=True) == ONE


def test_a_stop_by_releasing_the_button_needs_nothing_more(style):
    """Whoever starts it again has pressed the button anew, there is no other way."""
    text = "When Start is pressed, start Motor 1. When Start is released, stop Motor 1." + AGAIN
    plc = Program(text, style)
    assert not messages(plc.result, "error") and logic(text) == logic(text.removesuffix(AGAIN))
    assert plc.run(START_BUTTON=True) == ONE and plc.run(START_BUTTON=False) == NONE and plc.run(START_BUTTON=True) == ONE


def test_a_pause_of_a_running_sequence_is_reported(style):
    """The door is no stop: the time before the start goes on, and Motor 1 comes back with the door. That is said and not hidden."""
    text = "Press Start to start Motor 1 after 2 seconds. Motor 1 must only run while the safety door is closed. Press Stop to stop Motor 1."
    plc = Program(text + AGAIN, style)
    plc.run(SAFETY_DOOR=True)
    plc.press("START_BUTTON")
    assert plc.run(4) == ONE and plc.run(SAFETY_DOOR=False) == NONE and plc.run(SAFETY_DOOR=True) == ONE
    assert "MOTOR_1 is off while NOT SAFETY_DOOR is true and runs again by itself" in messages(plc.result, "warning")
    assert "runs again by itself" not in messages(process_text(SIMPLE + " Motor 1 must only run while the safety door is closed." + AGAIN), "warning")


def test_a_reset_that_clears_the_count_as_well_needs_no_lock(style):
    """The count begins at zero again, so the signal is gone with the reset."""
    plc = Program("Turn on the lamp after Sensor 1 has counted 2 parts. Pressing Reset turns the lamp off and clears the counter. "
                  "The lamp must not restart automatically.", style)
    assert plc.press("SENSOR_1") == NONE and plc.press("SENSOR_1") == {"INDICATOR_LAMP"}
    assert plc.press("RESET_BUTTON") == NONE and seen(plc, 5) == NONE
    assert plc.press("SENSOR_1") == NONE and plc.press("SENSOR_1") == {"INDICATOR_LAMP"}


@pytest.mark.parametrize("text", [
    "Press Start to run Motor 1. Press Stop to stop Motor 1. Turn on the lamp when Motor 1 is off. ",
    "Start Motor 1 when Start is pressed, stop it when Stop is pressed, and turn on the lamp when Motor 1 is off. ",
    "Turn on the lamp when Motor 1 is off. Start Motor 1 when Start is pressed and keep it running until Stop is pressed. "])
def test_a_lamp_for_a_motor_that_is_off_is_not_part_of_the_sequence(text, style):
    text += RULE
    assert ir_of(text).memory_rules[0].devices == ["MOTOR_1"]
    plc = Program(text, style)
    assert plc.press("START_BUTTON") == ONE and plc.run(STOP_BUTTON=True) == {"INDICATOR_LAMP"}


FOLLOWS = "Press Start to run Motor 1. When Motor 1 is running, run Motor 2. When Sensor 1 is active, stop Motor 2. Press Stop to stop everything. "


def test_an_output_that_follows_another_one_goes_on_following_it(style):
    """The sequence does not begin again when Motor 2 comes back: Motor 1 was never off."""
    plc = Program(FOLLOWS + RULE, style)
    plc.run(START_BUTTON=True)
    assert plc.run(SENSOR_1=True) == ONE and plc.run(SENSOR_1=False) == BOTH
    assert plc.press("STOP_BUTTON") == NONE and seen(plc, 5) == NONE, "but both wait for the new press"
    plc.run(START_BUTTON=False)
    assert plc.press("START_BUTTON") == BOTH


def test_unless_the_rule_names_it(style):
    plc = Program(FOLLOWS + "Motor 2 must not restart until Start is pressed again.", style)
    plc.press("START_BUTTON")
    assert plc.run(SENSOR_1=True) == ONE and seen(plc, 5, SENSOR_1=False) == ONE
    assert plc.press("STOP_BUTTON") == NONE and plc.press("START_BUTTON") == BOTH


def test_no_automatic_restart_with_a_button_and_a_sensor(style):
    """Both are new signals when they come again, and neither is while it is still there."""
    plc = Program("When Start is pressed or Sensor 2 is active, run Motor 1. Press Stop to stop Motor 1. Motor 1 must not restart automatically.", style)
    assert plc.run(START_BUTTON=True, SENSOR_2=True) == ONE and plc.press("STOP_BUTTON") == NONE and seen(plc, 5) == NONE
    assert plc.run(1, START_BUTTON=False) == NONE
    assert plc.run(1, START_BUTTON=True) == ONE, "a new press"
    assert plc.press("STOP_BUTTON") == NONE
    plc.run(START_BUTTON=False, SENSOR_2=False)
    assert plc.run(1, SENSOR_2=True) == ONE, "a new signal"


# ── What contradicts the rule ──

@pytest.mark.parametrize("text, reason", [
    ("When Start is pressed or Sensor 2 is active, run Motor 1. Press Stop to stop Motor 1." + AGAIN, "SENSOR_2 starts MOTOR_1 as well"),
    ("When Sensor 2 is active, run Motor 1. Press Stop to stop Motor 1." + AGAIN, "SENSOR_2 starts MOTOR_1"),
    ("When Sensor 2 is active, start Motor 1. After 5 seconds, start Motor 2. Press Stop to stop everything. " + RULE, "No other instruction starts anything with START_BUTTON"),
    ("Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start Motor 2. After 5 seconds, stop Motor 2. Repeat the cycle. "
     "Press Stop to stop everything. " + RULE, "repeats by itself"),
    ("Start Motor 1. Press Stop to stop Motor 1. Motor 1 must not restart automatically.", "Nothing says what starts MOTOR_1"),
    ("Start Motor 1. Press Stop to stop Motor 1. Motor 1 must not restart until Start is pressed again.", "Nothing says what starts MOTOR_1"),
    ("Start Motor 1. Press Stop to stop Motor 1. Turn on the lamp when Motor 1 is off. Motor 1 must not restart automatically.",
     "Nothing says what starts MOTOR_1"),
    ("Start Motor 1 when Start is released. Press Stop to stop Motor 1. Motor 1 must not restart until Start is pressed again.",
     "NOT START_BUTTON starts MOTOR_1"),
    ("Start Motor 1 when Start is pressed and the safety door is closed." + AGAIN, "No instruction stops MOTOR_1"),
    ("When Start is held for 3 seconds, start Motor 1. 5 seconds later start Motor 2. Stop everything when Stop is pressed. " + RULE,
     "the press from before the stop")])
def test_a_contradiction_is_refused_with_its_reason(text, reason):
    result = process_text(text)
    assert not result["program"]["rungs"] and reason in messages(result, "error")


def test_a_repeated_cycle_with_a_new_start_after_the_stop_is_no_contradiction(style):
    text = ("Press Start to run Motor 1. After 2 seconds, stop Motor 1 and start Motor 2. After 2 seconds, stop Motor 2. Repeat the cycle. "
            "Press Stop to stop everything. After Stop is pressed, a new Start press is required to run the sequence again.")
    plc = Program(text, style)
    plc.run(START_BUTTON=True)
    assert seen(plc, 12) == BOTH and plc.press("STOP_BUTTON") == NONE and seen(plc, 12) == NONE
    plc.run(START_BUTTON=False)
    assert plc.press("START_BUTTON") == ONE


@pytest.mark.parametrize("sentence", [
    "A new Start press is required before the gizmo can run again.", "A new Start press is required before the sequence can run again at half speed.",
    "A new Start press is required before the sequence can run again if Sensor 4 is active.",
    "A new Start press is required before the sequence can continue where it stopped."])
def test_a_sentence_that_says_more_is_not_read_as_the_rule(sentence):
    result = process_text(f"{REPORTED} {sentence}")
    assert not result["program"]["rungs"], "nothing is left out silently"


@pytest.mark.parametrize("sentence, signals", [
    ("press start to run motor 1", ["START_BUTTON"]), ("start motor 1 only when start is pressed", ["START_BUTTON"]),
    ("start must be pressed to run the motor", []), ("after 3 seconds, start the conveyor again", []),
    ("when sensor 1 is active, start the motor again", ["SENSOR_1"]), ("the motor must not start until sensor 1 is active", ["SENSOR_1"]),
    ("press start again to restart the sequence", ["START_BUTTON"]), ("when stop is pressed, stop the motor", ["STOP_BUTTON"]),
    ("the motor must not run when stop is pressed", ["STOP_BUTTON"]), ("start motor 2 after a new start press", ["START_BUTTON"]),
    ("wait for a new start press", ["START_BUTTON"]), ("the system must wait for a new start press", ["START_BUTTON"]),
    ("a new start press is required before motor 2 can start", ["START_BUTTON"]), ("start must be pressed again to run motor 2", []),
    ("motor 2 must stay off until start is pressed", ["START_BUTTON"]), ("the motors must not start until start is pressed", ["START_BUTTON"])])
def test_commands_are_not_taken_for_the_rule(sentence, signals):
    assert read_rule(sentence, signals) is None


# ── The checks behind it ──

@pytest.mark.parametrize("change, reason", [
    (on_target(lock_bit("MOTOR_1"), held=False), "does not wait for a new start signal"),
    (on_target("MOTOR_1", blocks=lambda e: tuple(b for b in e.blocks if b.kind != BlockKind.RESTART)), "does not switch it off in every branch")])
def test_a_ladder_that_breaks_the_rule_is_rejected(change, reason):
    assert not checked_equations(SIMPLE + AGAIN)
    assert reason in " ".join(why for why, _ in checked_equations(SIMPLE + AGAIN, change).values())


TWO = "Press Start 1 to run Motor 1. Press Start 2 to run Motor 2. Press Stop to stop everything. "


@pytest.mark.parametrize("rule, button, devices", [
    ("A new press of Start 1 is required before the sequence can run again.", "START_BUTTON_1", ["MOTOR_1"]),
    ("Motor 2 must not restart until Start 2 is pressed again.", "START_BUTTON_2", ["MOTOR_2"]),
    (RULE + ".", "START_BUTTON", ["MOTOR_1", "MOTOR_2"])])
def test_each_start_button_has_its_own_outputs(rule, button, devices, style):
    ir, plc = ir_of(TWO + rule), Program(TWO + rule, style)
    assert (ir.memory_rules[0].button, ir.memory_rules[0].devices) == (button, devices)
    assert "mention a sequence" not in messages(plc.result, "warning"), "the word is part of the rule, nobody asked for an order"
    plc.run(START_BUTTON_1=True, START_BUTTON_2=True)
    plc.run(STOP_BUTTON=True)
    assert plc.run(STOP_BUTTON=False) == BOTH - set(devices)


@pytest.mark.parametrize("rule, reason", [
    ("Motor 1 must not restart until Start 2 is pressed again.", "START_BUTTON_1 starts MOTOR_1"),
    ("Motor 3 must not restart until Start 1 is pressed again.", "No other instruction starts MOTOR_3")])
def test_the_wrong_button_or_motor_is_refused_with_the_reason(rule, reason):
    result = process_text(TWO + rule)
    assert any(i["message"].startswith("Could not interpret") and reason in i["suggestion"] for i in result["program"]["issues"])
    assert result["ir_validation"]["status"] == "incomplete"


def test_only_the_rule_lets_every_end_wait_for_a_new_start():
    ir = ir_of("When Start is pressed, start Motor 1. When Sensor 1 is active, stop Motor 1." + AGAIN)
    assert validate_ir(ir).structurally_valid
    report = validate_ir(ir.model_copy(update={"memory_rules": []}))
    assert not report.structurally_valid and any("which stop it belongs to" in i.message for i in report.issues)


def test_a_rule_without_its_inhibit_is_invalid():
    ir = ir_of(SIMPLE + AGAIN)
    assert [i.device for i in ir.restart_inhibits] == ["MOTOR_1"]
    report = validate_ir(ir.model_copy(update={"restart_inhibits": []}))
    assert not report.structurally_valid and any("needs a new press" in i.message for i in report.issues)
