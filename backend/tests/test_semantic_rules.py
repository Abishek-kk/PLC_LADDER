"""Five rules about what an instruction means, from the sentence to the ladder.

1. A stop for the whole process acts at any moment, whatever gives its signal.
2. "Only if" has to stay true while the output runs, "if" is looked at once, "while" is said to last. With and without a delay.
3. An output that a sensor runs follows the sensor. It is only stored when the instruction says so.
4. What follows a step is linked to it, what has a trigger of its own is not, and what could be either is asked before there is a ladder.
5. A delay begins with an event. A condition that is already true when the PLC starts is none.

What a stop does to a sensor that stays on, and what it must not do, is in `test_triggers_and_stops.py`.

The IR says each of these once (`Operation.role`), and every later stage reads it there. The programs run as equations, rungs and drawing
side by side (see `ladder_reader`), in both latch styles.
"""

import random
from pathlib import Path

import pytest

from plc.boolean_engine import BlockKind, build_equations
from plc.boolean_validator import check_equations
from plc.ir import LatchStyle
from plc.ir_validator import validate_ir
from plc.memory_engine import check_memory
from plc.pipeline import process_text
from plc.program_ir import ActionType, OperationRole, ProgramIR
from ladder_reader import Program
from test_ir import messages

BOTH, ONE, NONE = {"MOTOR_1", "MOTOR_2"}, {"MOTOR_1"}, set()


@pytest.fixture(params=[s.value for s in LatchStyle])
def style(request):
    return request.param


def seen(plc: Program, seconds: float, **signals: bool) -> set[str]:
    """Every output that was on at some moment, scan by scan."""
    on: set[str] = set()
    for _ in range(round(seconds * 20)):
        on |= plc.scan(0.05, **signals)[1] & plc.outputs
    return on


def ir_of(text: str) -> ProgramIR:
    return ProgramIR.model_validate(process_text(text)["ir"])


def role(ir: ProgramIR, target: str, *actions: ActionType) -> set[OperationRole]:
    return {o.role for o in ir.operations_on(target, *actions)}


def stored(plc: Program) -> set[str]:
    """What keeps a state of its own. A lock only remembers that the output was stopped, see `RestartInhibit`."""
    return {e["target"] for e in plc.result["logic"] if e["held"]}


def refused(text: str) -> tuple[set[str], str]:
    """The outputs without a rung, and what is said about them."""
    result = process_text(text)
    return set(result["ir_validation"]["withheld"]), messages(result, "error")


# ── 1. A stop for everything ──

TIMED = "Press Start to run Motor 1. After 5 seconds, start Motor 2. "
STOP = " Press Stop to stop everything."
GLOBAL = [
    TIMED + "When Sensor 3 detects an object, stop both Motor 1 and Motor 2.",
    TIMED + "When Sensor 3 detects an object, stop both motors." + STOP,
    TIMED + "If Sensor 3 is active, stop Motor 1 and Motor 2." + STOP,
    TIMED + "Stop everything when Sensor 3 is active.",
    "When Sensor 3 detects an object, stop both Motor 1 and Motor 2. " + TIMED + STOP,
    TIMED[:-2] + " only if Sensor 1 is inactive. When Sensor 3 detects an object, stop both Motor 1 and Motor 2." + STOP,
]


@pytest.mark.parametrize("text", GLOBAL)
def test_sensor_stops_both_running_motors_at_once_and_for_good(text, style):
    plc = Program(text, style)
    assert plc.press("START_BUTTON") == ONE and plc.run(6) == BOTH
    assert plc.scan(0.01, SENSOR_3=True)[1] & BOTH == NONE, "in the same scan"
    assert seen(plc, 8) == NONE
    assert seen(plc, 12, SENSOR_3=False) == NONE, "nothing starts again by itself"


@pytest.mark.parametrize("text", GLOBAL)
@pytest.mark.parametrize("at", [0.0, 0.05, 2.5, 4.9])
def test_sensor_stops_the_sequence_during_the_delay(text, at, style):
    plc = Program(text, style)
    plc.press("START_BUTTON")
    assert seen(plc, at) <= ONE
    plc.scan(0.05, SENSOR_3=True)  # one single scan
    assert seen(plc, 12, SENSOR_3=False) == NONE, "the delay does not go on"
    assert plc.press("START_BUTTON") == ONE
    assert seen(plc, 4.8) == ONE, "a new start waits the whole time again"
    assert plc.run(0.4) == BOTH


@pytest.mark.parametrize("text", GLOBAL)
def test_no_start_while_the_stop_signal_is_there(text, style):
    plc = Program(text, style)
    plc.run(SENSOR_3=True)
    plc.press("START_BUTTON")
    assert seen(plc, 8) == NONE
    assert seen(plc, 8, SENSOR_3=False) == NONE
    assert plc.press("START_BUTTON") == ONE and plc.run(5.2) == BOTH


WAITING = "Press Start to run Motor 1. Then start Motor 2 when Sensor 1 is active. When Sensor 3 detects an object, stop both motors."


@pytest.mark.parametrize("text", [WAITING, WAITING + STOP])
def test_sensor_stops_a_sequence_that_waits_for_another_sensor(text, style):
    plc = Program(text, style)
    assert plc.press("START_BUTTON") == ONE
    assert plc.run(SENSOR_3=True) == NONE
    plc.run(SENSOR_3=False)
    assert seen(plc, 3, SENSOR_1=True) == NONE, "the pending step is gone"
    plc.run(SENSOR_1=False)
    assert plc.press("START_BUTTON") == ONE and plc.run(SENSOR_1=True) == BOTH
    assert plc.run(SENSOR_3=True) == NONE


BY_SENSOR = "When Sensor 2 is active, start Motor 1. After 5 seconds, start Motor 2. "


@pytest.mark.parametrize("stop, signal", [("When Sensor 3 detects an object, stop both motors.", "SENSOR_3"),
                                          ("Press Stop to stop everything.", "STOP_BUTTON")])
@pytest.mark.parametrize("at", [2, 6])
def test_after_a_stop_the_starting_sensor_has_to_come_again(stop, signal, at, style):
    plc = Program(BY_SENSOR + stop, style)
    assert plc.run(at, SENSOR_2=True) == (BOTH if at > 5 else ONE)
    assert plc.scan(0.01, **{signal: True})[1] & BOTH == NONE
    assert seen(plc, 12, **{signal: False}) == NONE, "Sensor 2 was on all the time, which is no new event"
    plc.run(SENSOR_2=False)
    assert plc.run(4.8, SENSOR_2=True) == ONE and plc.run(0.4) == BOTH


@pytest.mark.parametrize("stop, signal", [("When Sensor 3 detects an object, stop both motors.", "SENSOR_3"),
                                          ("Press Stop to stop everything.", "STOP_BUTTON")])
@pytest.mark.parametrize("start", ["When Sensor 2 is active, start Motor 1 and keep it running", "When Sensor 2 is active, set Motor 1",
                                   "When Start is pressed or Sensor 2 is active, start Motor 1"])
@pytest.mark.parametrize("rest", ["When Motor 1 starts, start Motor 2.", "After Motor 1 starts, start Motor 2 if Sensor 1 is inactive.",
                                  "After 5 seconds, start Motor 2."])
def test_a_stored_sequence_needs_the_sensor_again_as_well(start, rest, stop, signal, style):
    """The motors go on without the sensor, but a sensor that is still active after the stop is no new start."""
    plc = Program(f"{start}. {rest} {stop}", style)
    assert plc.run(6, SENSOR_2=True) == BOTH and plc.run(1, SENSOR_2=False) == BOTH
    plc.run(SENSOR_2=True)
    assert plc.run(**{signal: True}) == NONE and seen(plc, 8, **{signal: False}) == NONE
    plc.run(SENSOR_2=False)
    assert plc.run(6, SENSOR_2=True) == BOTH


def test_sensor_that_comes_during_the_stop_does_not_count_afterwards(style):
    plc = Program(BY_SENSOR + "When Sensor 3 detects an object, stop both motors.", style)
    plc.run(SENSOR_3=True)
    plc.run(SENSOR_2=True)
    assert seen(plc, 8, SENSOR_3=False) == NONE


@pytest.mark.parametrize("text", [*GLOBAL, WAITING, BY_SENSOR + "When Sensor 3 detects an object, stop both motors."])
def test_the_ir_the_plan_and_the_equations_know_the_global_stop(text):
    result = process_text(text)
    ir = ProgramIR.model_validate(result["ir"])
    ends = [o for o in ir.operations if o.action == ActionType.TURN_OFF]
    assert {o.target for o in ends} == BOTH and {o.role for o in ends} == {OperationRole.GLOBAL_STOP}
    plan, = validate_ir(ir).sequences.plans
    stops = {ir.condition(c).source for a in plan.stop for c in a}
    assert "SENSOR_3" in stops
    assert not any("SENSOR_3" in {ir.condition(c).source for a in t.trigger for c in a} for s in plan.steps for t in s.transitions)
    equations = {e.target: e for e in build_equations(ir, (), [plan])}
    assert any(b.kind == BlockKind.STOP and "SENSOR_3" in str(b.when) for b in equations["SEQ1_RUN"].blocks)
    assert not messages(result, "error")


@pytest.mark.parametrize("text, target, wanted", [
    # It has a place in the order: something starts with it, follows it, or it is said to come next.
    ("Press Start to run Motor 1. When Sensor 3 detects an object, stop Motor 1 and start Motor 2." + STOP, "MOTOR_1", "STOP"),
    ("Press Start to run Motor 1 and Motor 2. When Sensor 3 is active, stop both motors. After 5 seconds, start Motor 3." + STOP, "MOTOR_1",
     "STOP"),
    ("Press Start to run Motor 1. After 5 seconds, start Motor 2. Then when Sensor 3 is active, stop both motors." + STOP, "MOTOR_1", "STOP"),
    # It is about one of several outputs.
    ("Press Start to run Motor 1. After 5 seconds, start Motor 2. When Sensor 3 is active, stop Motor 2." + STOP, "MOTOR_2", "STOP")])
def test_a_stop_with_a_place_in_the_order_is_no_global_stop(text, target, wanted):
    ir = ir_of(text)
    by_sensor = [o for o in ir.operations_on(target, ActionType.TURN_OFF) if "SENSOR_3" in o.trace.devices]
    assert [o.role for o in by_sensor] == [OperationRole(wanted)]


@pytest.mark.parametrize("words", ["and then start Motor 2 only if Sensor 1 is active.", "and then start Motor 2 if Sensor 1 is active.",
                                   "and then start Motor 2. Motor 2 must only run if Sensor 1 is active."])
def test_a_stop_of_one_motor_that_has_to_wait_for_a_step_is_reported(words):
    text = f"Press Start to run Motor 1 {words} When Sensor 5 is active, stop {{}}." + STOP
    said = "SENSOR_5 is only checked after the step for MOTOR_2"
    assert said in messages(process_text(text.format("Motor 1")), "warning")
    assert said not in messages(process_text(text.format("both motors")), "warning")


def test_validators_find_a_way_round_the_global_stop():
    ir = ir_of(GLOBAL[0])
    plans = validate_ir(ir).sequences.plans
    equations = build_equations(ir, (), plans)
    assert not check_equations(ir, equations, plans).failures and not check_memory(ir, equations, plans).failures
    changed = [e.model_copy(update={"blocks": tuple(b for b in e.blocks if "SENSOR_3" not in str(b.when))}) if e.target == "SEQ1_RUN"
               else e for e in equations]
    assert set(check_equations(ir, changed, plans).failures) == set(check_memory(ir, changed, plans).failures) == BOTH


# ── 2. If, only if, while ──

NOW = "Press Start to run Motor 1. Then start Motor 2 {} Sensor 1 is {}." + STOP
LATER = "Press Start to run Motor 1. After 5 seconds, start Motor 2 {} Sensor 1 is {}." + STOP
ONLY_IF = [("only if", "inactive"), ("only when", "not active"), ("unless", "active"), ("provided that", "inactive")]


@pytest.mark.parametrize("words", ONLY_IF)
@pytest.mark.parametrize("sentence, delay", [(NOW, 0.2), (LATER, 5.2)])
def test_only_if_counts_as_long_as_the_motor_runs(sentence, delay, words, style):
    plc = Program(sentence.format(*words), style)
    plc.press("START_BUTTON")
    assert plc.run(delay) == BOTH, "the condition is satisfied from the beginning"
    assert plc.scan(0.01, SENSOR_1=True)[1] & BOTH == ONE, "it is not satisfied any more"
    assert seen(plc, 8) == ONE
    assert plc.run(SENSOR_1=False) == BOTH, "the sequence is still active"
    plc.run(SENSOR_1=True)
    plc.press("STOP_BUTTON")
    assert seen(plc, 8, SENSOR_1=False) == NONE, "without the sequence nothing resumes"


@pytest.mark.parametrize("words", ONLY_IF)
@pytest.mark.parametrize("sentence, delay", [(NOW, 0.2), (LATER, 5.2)])
def test_only_if_holds_the_motor_back_but_not_the_time(sentence, delay, words, style):
    plc = Program(sentence.format(*words), style)
    plc.run(SENSOR_1=True)
    plc.press("START_BUTTON")
    assert seen(plc, delay + 3) == ONE
    assert plc.run(SENSOR_1=False) == BOTH, "the time was counted from Motor 1, not from the sensor"


@pytest.mark.parametrize("sentence, delay", [(NOW, 0.2), (LATER, 5.2)])
def test_if_is_looked_at_once(sentence, delay, style):
    plc = Program(sentence.format("if", "inactive"), style)
    plc.run(SENSOR_1=True)
    plc.press("START_BUTTON")
    assert seen(plc, delay + 3) == ONE
    assert plc.run(SENSOR_1=False) == BOTH
    assert seen(plc, 3, SENSOR_1=True) == BOTH and plc.run() == BOTH


@pytest.mark.parametrize("words", ONLY_IF)
def test_only_if_beside_the_start_button(words, style):
    """A latched output has no sequence that goes on without it: it needs a new start."""
    plc = Program(f"When Start is pressed, start Motor 1 {words[0]} Sensor 1 is {words[1]}. Press Stop to stop Motor 1.", style)
    plc.run(SENSOR_1=True)
    assert plc.press("START_BUTTON") == NONE
    assert plc.run(1, SENSOR_1=False) == NONE
    assert plc.press("START_BUTTON") == ONE
    assert plc.run(SENSOR_1=True) == NONE and seen(plc, 2, SENSOR_1=False) == NONE
    assert plc.press("START_BUTTON") == ONE


def test_if_beside_the_start_button_only_matters_then(style):
    plc = Program("When Start is pressed, start Motor 1 if Sensor 1 is inactive. Press Stop to stop Motor 1.", style)
    assert plc.press("START_BUTTON") == ONE and plc.run(2, SENSOR_1=True) == ONE


def test_only_if_after_a_motor_that_a_sensor_runs(style):
    plc = Program(BY_SENSOR[:-2] + " only if Sensor 1 is inactive.", style)
    plc.run(3, SENSOR_2=True, SENSOR_1=True)
    assert plc.run(4) == ONE
    assert plc.run(SENSOR_1=False) == BOTH, "the time counts from Motor 1, whatever Sensor 1 does"
    assert plc.run(SENSOR_1=True) == ONE and plc.run(SENSOR_1=False) == BOTH
    assert plc.run(SENSOR_2=False) == NONE


@pytest.mark.parametrize("stop", ["", STOP])
def test_if_after_a_motor_that_a_sensor_runs(stop, style):
    plc = Program(BY_SENSOR[:-2] + " if Sensor 1 is inactive." + stop, style)
    assert plc.run(5.2, SENSOR_2=True) == BOTH
    assert plc.run(3, SENSOR_1=True) == BOTH, "it was looked at when the 5 seconds were over"
    assert plc.run(SENSOR_2=False) == NONE, "but both follow Sensor 2"


@pytest.mark.parametrize("word, only", [("only if", True), ("if", False)])
@pytest.mark.parametrize("sentence", [NOW, LATER])
def test_the_difference_is_in_the_ir(sentence, word, only):
    ir = ir_of(sentence.format(word, "inactive"))
    needed = ir.operations_on("MOTOR_2", ActionType.INHIBIT)
    assert [o.role for o in needed] == [OperationRole.REQUIREMENT] * only
    start, = ir.operations_on("MOTOR_2", ActionType.TURN_ON)
    awaited = {ir.condition(c).source for a in ir.signal_trigger(start) + ir.gate_of(start) for c in a}
    assert ("SENSOR_1" in awaited) == (not only)
    if only:
        said, = needed[0].required
        assert [(ir.condition(c).source, ir.condition(c).state.value) for c in said] == [("SENSOR_1", "OFF")]


def test_what_the_first_motor_needs_is_also_needed_for_the_start(style):
    plc = Program(TIMED + "Motor 1 must only run if Sensor 1 is active." + STOP, style)
    plc.press("START_BUTTON")
    assert seen(plc, 8) == NONE and seen(plc, 8, SENSOR_1=True) == NONE, "a press without the sensor starts nothing"
    assert plc.press("START_BUTTON") == ONE and plc.run(6) == BOTH
    ready, = [r["when"] for r in plc.result["sequences"][0]["states"] if r["state"] == "READY"]
    assert ready == [["/SEQ1_RUN", "SENSOR_1"]], "it is only shown as ready when a press would start it"


def test_a_stop_button_is_a_stop_however_it_is_said(style):
    """"Must not start" is a requirement for a sensor. Said of Stop, it also ends the delay."""
    text = "When Start is pressed, start Motor 1 after 5 seconds. If {} is {}, Motor 1 must not start."
    stopped, held_off = (text.format(*w) for w in (("Stop", "pressed"), ("Sensor 1", "active")))
    assert role(ir_of(stopped), "MOTOR_1", ActionType.INHIBIT) == {OperationRole.GLOBAL_STOP}
    assert role(ir_of(held_off), "MOTOR_1", ActionType.INHIBIT) == {OperationRole.REQUIREMENT}
    plc = Program(stopped, style)
    plc.press("START_BUTTON")
    plc.run(3)
    plc.press("STOP_BUTTON")
    assert seen(plc, 8) == NONE


@pytest.mark.parametrize("words", [*ONLY_IF, ("if", "inactive")])
def test_the_reading_of_only_if_is_said_where_it_matters(words):
    said = "Say 'if' instead of 'only if' when it only matters at the start"
    assert (said in messages(process_text(LATER.format(*words)), "warning")) == (words[0] != "if")
    assert said not in messages(process_text("Run Motor 1 when Sensor 2 is active, unless Sensor 1 is active."), "warning"), "no difference there"


def test_a_start_must_have_a_role_and_only_one_that_fits():
    ir = ir_of(TIMED + STOP)
    assert validate_ir(ir).status == "valid"
    for wrong in (None, OperationRole.STOP):
        damaged = ir.model_copy(deep=True)
        damaged.operations[0].role = wrong
        report = validate_ir(damaged)
        assert report.status == "invalid" and "does not say how its trigger acts" in str(report.issues)


def test_a_button_can_still_be_an_only_condition(style):
    """Nobody keeps a button pressed for a running motor, so here the button is what starts it."""
    plc = Program("Start Motor 1 only when Start is pressed and Sensor 1 is active. Press Stop to stop Motor 1.", style)
    plc.run(SENSOR_1=True)
    assert plc.run(START_BUTTON=True) == ONE and plc.run(START_BUTTON=False) == NONE


@pytest.mark.parametrize("sentence, delay", [(NOW, 0), (LATER, 5)])
def test_validators_find_a_motor_that_ignores_its_requirement(sentence, delay):
    ir = ir_of(sentence.format("only if", "inactive"))
    plans = validate_ir(ir).sequences.plans
    equations = build_equations(ir, (), plans)
    changed = [e.model_copy(update={"blocks": tuple(b for b in e.blocks if b.kind != BlockKind.INHIBIT)}) for e in equations]
    assert changed != equations and not check_equations(ir, equations, plans).failures
    assert "MOTOR_2" in check_equations(ir, changed, plans).failures


# ── 3. Following a sensor, or being stored ──

@pytest.mark.parametrize("text", [
    "When Sensor 2 is active, run Motor 1.", "Run Motor 1 while Sensor 2 is active.", "When Sensor 2 detects an object, run Motor 1.",
    "When Sensor 2 is active, run Motor 1. Press Stop to stop Motor 1."])
def test_motor_follows_the_sensor(text, style):
    plc = Program(text, style)
    assert plc.run(3) == NONE
    for _ in range(3):
        assert plc.run(2, SENSOR_2=True) == ONE and plc.run(2, SENSOR_2=False) == NONE
    assert role(ir_of(text), "MOTOR_1", ActionType.TURN_ON) == {OperationRole.LEVEL}
    assert stored(plc) <= {"MOTOR_1_LOCK"}


KEPT = [
    "When Sensor 2 is active, run Motor 1 and keep Motor 1 running even after Sensor 2 becomes inactive. Press Stop to stop Motor 1.",
    "When Sensor 2 is active, run Motor 1. Keep Motor 1 running even after Sensor 2 becomes inactive. Press Stop to stop Motor 1.",
    "When Sensor 2 is active, run Motor 1 and keep it running even after Sensor 2 turns off. Press Stop to stop Motor 1.",
    "When Sensor 2 is active, run Motor 1. Motor 1 continues running even if Sensor 2 is no longer active. Press Stop to stop Motor 1.",
    "When Sensor 2 is active, start Motor 1 and keep it running until Stop is pressed.",
    "When Sensor 2 is active, latch Motor 1 on. Press Stop to stop Motor 1.",
]


@pytest.mark.parametrize("text", KEPT)
def test_motor_is_stored_when_that_is_said(text, style):
    plc = Program(text, style)
    assert plc.run(3) == NONE, "not before the sensor"
    assert plc.run(1, SENSOR_2=True) == ONE and plc.run(5, SENSOR_2=False) == ONE
    assert plc.press("STOP_BUTTON") == NONE and plc.run(3) == NONE
    assert plc.run(SENSOR_2=True) == ONE
    ir = ir_of(text)
    assert ir.on_state("MOTOR_1").held and role(ir, "MOTOR_1", ActionType.TURN_ON) == {OperationRole.EVENT}


def test_stored_motor_without_a_stop_is_reported():
    result = process_text("When Sensor 2 is active, run Motor 1. Keep Motor 1 running even after Sensor 2 becomes inactive.")
    assert ProgramIR.model_validate(result["ir"]).on_state("MOTOR_1").held
    assert "MOTOR_1" in messages(result, "warning") and "no explicit stop condition" in messages(result, "warning")


def test_what_follows_a_sensor_is_not_stored_by_a_delay_and_a_stop(style):
    plc = Program("When Sensor 2 is active, start Motor 1 after 5 seconds. Press Stop to stop Motor 1.", style)
    assert plc.run(4.8, SENSOR_2=True) == NONE and plc.run(0.4) == ONE
    assert plc.run(SENSOR_2=False) == NONE
    plc.run(2, SENSOR_2=True)
    assert seen(plc, 8, SENSOR_2=False) == NONE, "the delay needs the sensor as well"
    assert stored(plc) == {"MOTOR_1_LOCK"}


@pytest.mark.parametrize("first", ["Run Motor 1 while Sensor 2 is active", "When Sensor 2 is active, run Motor 1"])
@pytest.mark.parametrize("rest", [
    "After 5 seconds, start Motor 2.", "After 5 seconds, start Motor 2." + STOP, "After Motor 1 starts, start Motor 2 after 5 seconds." + STOP,
    "After 5 seconds, start Motor 2. After 10 seconds, stop Motor 2." + STOP, "After 5 seconds, start Motor 2. Press Stop to stop both motors."])
def test_a_sequence_that_a_sensor_runs_ends_with_the_sensor(first, rest, style):
    text = f"{first}. {rest}"
    plc = Program(text, style)
    assert plc.run(4.8, SENSOR_2=True) == ONE and plc.run(0.4) == BOTH
    assert plc.run(SENSOR_2=False) == NONE
    plc.run(2, SENSOR_2=True)
    assert seen(plc, 12, SENSOR_2=False) == NONE, "the delay does not go on without the sensor"
    assert plc.run(4.8, SENSOR_2=True) == ONE and plc.run(0.4) == BOTH, "a new signal begins again"
    assert role(ir_of(text), "MOTOR_1", ActionType.TURN_ON) == {OperationRole.LEVEL}


@pytest.mark.parametrize("second", ["While Motor 1 is running, run Motor 2.", "Run Motor 2 when Motor 1 is running."])
def test_what_runs_with_a_motor_that_follows_a_sensor_is_not_stored(second, style):
    """The common stop does not mean that Motor 2 goes on without Motor 1."""
    plc = Program(f"Run Motor 1 while Sensor 2 is active. {second} Press Stop to stop both motors.", style)
    assert plc.run(1, SENSOR_2=True) == BOTH and plc.run(SENSOR_2=False) == NONE
    assert stored(plc) <= {"MOTOR_1_LOCK"}


def test_motor_that_starts_with_a_motor_that_follows_a_sensor(style):
    plc = Program("When Sensor 2 is active, start Motor 1. After Motor 1 starts, start Motor 2." + STOP, style)
    assert plc.run(1, SENSOR_2=True) == BOTH and plc.run(SENSOR_2=False) == NONE


def test_time_that_ends_a_motor_started_by_a_sensor_is_reported_as_stored(style):
    """The time says how long it runs, so it cannot follow the sensor alone. That is a reading, and it is said."""
    text = "When Sensor 2 is active, start Motor 1. After 10 seconds, stop Motor 1."
    plc = Program(text, style)
    assert plc.run(2, SENSOR_2=True) == ONE and plc.run(7, SENSOR_2=False) == ONE and plc.run(1.5) == NONE
    assert role(ir_of(text), "MOTOR_1", ActionType.TURN_ON) == {OperationRole.EVENT}
    assert "MOTOR_1 keeps running after SENSOR_2 is no longer on" in messages(plc.result, "warning")
    plc = Program(text.replace("When Sensor 2 is active, start Motor 1", "Run Motor 1 while Sensor 2 is active"), style)
    assert plc.run(2, SENSOR_2=True) == ONE and plc.run(SENSOR_2=False) == NONE
    assert plc.run(9.8, SENSOR_2=True) == ONE and plc.run(0.4) == NONE


# ── 4. Own trigger or next step ──

def test_a_then_belongs_to_the_sequence(style):
    text = "Press Start to run Motor 1. Then when Sensor 1 is active, start Motor 2."
    for ending in ("", STOP):
        plc = Program(text + ending, style)
        assert plc.run(3, SENSOR_1=True) == NONE, "not without Start"
        plc.run(SENSOR_1=False)
        assert plc.press("START_BUTTON") == ONE and plc.run(SENSOR_1=True) == BOTH
        assert "?" not in messages(plc.result, "warning")
        assert role(ir_of(text + ending), "MOTOR_2", ActionType.TURN_ON) == {OperationRole.STEP}


@pytest.mark.parametrize("text, target", [
    ("Press Start to run Motor 1. When Sensor 1 is active, stop Motor 1 and start Motor 2." + STOP, "MOTOR_2"),
    ("When Sensor 2 turns on, start Motor 1. When Sensor 1 is active, stop Motor 1 and start Motor 2." + STOP, "MOTOR_2"),
    ("When Sensor 1 is active, stop Motor 1 and start Motor 2. Press Start to run Motor 1." + STOP, "MOTOR_2"),
    ("Press Start to extend the cylinder. When Sensor 1 is active, start Motor 1. After 8 seconds, stop Motor 1 and retract the cylinder." + STOP,
     "MOTOR_1"),
    ("Press Start to run the pump. Once Sensor 1 is active, start Motor 1. Stop the pump 5 seconds after Motor 1 starts." + STOP, "MOTOR_1")])
def test_what_shares_an_instruction_with_the_sequence_is_a_step_of_it(text, target, style):
    """Decided in the IR, so the plan, the ladder and the questions cannot disagree about it."""
    ir = ir_of(text)
    assert role(ir, target, ActionType.TURN_ON) == {OperationRole.STEP} and not ir.questions
    plc = Program(text, style)
    assert plc.run(1, SENSOR_1=True) == NONE and plc.run(SENSOR_1=False) == NONE, "not before the sequence has begun"
    plc.run(SENSOR_2=True) if "Sensor 2" in text else plc.press("START_BUTTON")
    assert target in plc.run(1, SENSOR_1=True) and target in plc.run(1, SENSOR_1=False), "it goes on until its own end"
    assert plc.run(STOP_BUTTON=True) == NONE


DATASETS = [l.split("=>")[0].strip() for n in ("boolean", "timer", "sequence")
            for l in (Path(__file__).parent / f"{n}_dataset.txt").read_text(encoding="utf-8").splitlines() if l.strip() and l[0] != "#"]


def test_every_plan_agrees_with_the_roles_in_the_ir():
    """What the IR calls a signal that has to last is never stored as a step, unless the whole sequence ends with a signal."""
    checked = 0
    for text in DATASETS:
        result = process_text(text)
        if "ir" not in result:
            continue
        ir = ProgramIR.model_validate(result["ir"])
        roles = {o.id: o.role for o in ir.operations if o.action == ActionType.TURN_ON}
        for plan in validate_ir(ir).sequences.plans:
            steps = [[roles[o] for o in s.operations if o in roles] for s in plan.steps if s.operations]
            checked += len(steps)
            assert plan.runs_while or not any(OperationRole.LEVEL in s for s in steps[1:]), text
    assert checked > 100


@pytest.mark.parametrize("words", ["Press Start to run Motor 1. Wait until Sensor 1 is on, then start Motor 2.",
                                   "Press Start to run Motor 1, wait until Sensor 1 is on and then start Motor 2."])
def test_a_wait_belongs_to_the_sequence(words, style):
    plc = Program(words + STOP, style)
    assert plc.run(3, SENSOR_1=True) == NONE, "not without Start"
    plc.run(SENSOR_1=False)
    assert plc.press("START_BUTTON") == ONE and plc.run(SENSOR_1=True) == BOTH and plc.run(SENSOR_1=False) == BOTH
    assert role(ir_of(words + STOP), "MOTOR_2", ActionType.TURN_ON) == {OperationRole.STEP}


def test_a_wait_for_a_sensor_does_not_store_the_motor(style):
    """Until the final decisions the stop made it run on. Now it has to be said, as with every other sensor."""
    text = "Wait until Sensor 1 is on, then wait another 2 seconds and start Motor 1{}. Stop Motor 1 with Stop."
    plc = Program(text.format(""), style)
    assert plc.run(1.8, SENSOR_1=True) == NONE and plc.run(0.5) == ONE and plc.run(SENSOR_1=False) == NONE
    plc = Program(text.format(" and keep it running even after Sensor 1 turns off"), style)
    assert plc.run(2.3, SENSOR_1=True) == ONE and plc.run(20, SENSOR_1=False) == ONE and plc.run(STOP_BUTTON=True) == NONE


@pytest.mark.parametrize("rest", ["5 seconds after Motor 1 stops, start Motor 2.", "When Motor 1 stops, start Motor 2 for 5 seconds.",
                                  "5 seconds after Motor 1 stops, start Motor 2 only if Sensor 1 is inactive."])
def test_the_end_of_a_motor_that_a_sensor_runs_is_no_step(rest, style):
    """Motor 1 is also off before Sensor 2 has ever come. A rung cannot tell that from a stop, so only Motor 1 gets one."""
    text = "Run Motor 1 while Sensor 2 is active. " + rest
    without, why = refused(text)
    assert without == {"MOTOR_2"} and "it could switch on although SENSOR_2 has never been true" in why
    plc = Program(text, style)
    assert plc.run(1, SENSOR_2=True) == ONE and seen(plc, 12, SENSOR_2=False) == NONE


UNCLEAR = "Press Start to run Motor 1. When Sensor 1 is active, start Motor 2."


@pytest.mark.parametrize("text", [UNCLEAR, UNCLEAR + STOP, UNCLEAR.replace("When", "If"), UNCLEAR.replace("start Motor 2", "run the pump")])
def test_b_is_asked_and_nothing_is_invented(text):
    result = process_text(text)
    other = "PUMP" if "pump" in text else "MOTOR_2"
    said = messages(result, "error")
    assert f"Does {other} belong to the sequence that START_BUTTON begins, or does SENSOR_1 start it at any time?" in said
    assert not result["program"]["rungs"] and set(result["ir_validation"]["withheld"]) == {"MOTOR_1", other}
    ir = ProgramIR.model_validate(result["ir"])
    question, = ir.questions
    assert question.devices == [other] and len(question.answers) == 2
    start, = ir.operations_on(other, ActionType.TURN_ON)
    assert {ir.condition(c).source for a in start.trigger for c in a} == {"SENSOR_1"}, "no dependency is made up"
    assert role(ir, other, ActionType.TURN_ON) == {OperationRole.LEVEL}


def test_b_every_answer_is_understood_and_ends_the_question(style):
    question, = ir_of(UNCLEAR + STOP).questions
    linked, independent = [UNCLEAR.replace("When Sensor 1 is active, start Motor 2.", a) + STOP for a in question.answers]
    plc = Program(linked, style)
    assert plc.run(1, SENSOR_1=True) == NONE and plc.press("START_BUTTON") == BOTH
    plc = Program(independent, style)
    assert plc.run(1, SENSOR_1=True) == {"MOTOR_2"} and plc.run(SENSOR_1=False) == NONE
    assert not ir_of(linked).questions and not ir_of(independent).questions


@pytest.mark.parametrize("text", [
    "When Sensor 1 is active, start Motor 2.",
    "When Sensor 1 is active, start Motor 2. Press Stop to stop Motor 2.",
    "Start Motor 1 when Sensor 1 is active. Start Motor 2 when Sensor 2 is active.",
    "Press Start to run Motor 1. When Sensor 1 is active, turn on the alarm.",
    "Press Start to run Motor 1. When Sensor 1 is active, stop Motor 1 and start Motor 2." + STOP,
    "Press Start to run Motor 1. When Motor 1 is running and Sensor 1 is active, start Motor 2.",
    "Press Start to run Motor 1. After 5 seconds, start Motor 2 only if Sensor 1 is inactive."])
def test_c_clear_triggers_are_not_asked_about(text):
    assert not ir_of(text).questions and "Does " not in messages(process_text(text), "warning")


def test_c_sensor_alone_needs_no_start_button(style):
    plc = Program("When Sensor 1 is active, start Motor 2.", style)
    assert plc.run(1, SENSOR_1=True) == {"MOTOR_2"} and plc.run(SENSOR_1=False) == NONE
    assert "START_BUTTON" not in str(plc.result["program"]["rungs"])


# ── 5. What a delay counts from ──

@pytest.mark.parametrize("text", [
    "If Sensor 1 is not active, start Motor 2 after 5 seconds.",
    "When Sensor 1 is not active, start Motor 2 after 5 seconds.",
    "If Sensor 1 is inactive, start Motor 2 after 5 seconds. Press Stop to stop Motor 2.",
    "While Sensor 1 is off, start Motor 2 after 5 seconds.",
    "Start Motor 2 after 5 seconds if Sensor 1 is not active."])
def test_delay_after_a_mere_condition_is_asked_about(text):
    devices, said = refused(text)
    assert devices == {"MOTOR_2"}
    assert "What starts the 5 seconds" in said or "Nothing says what '5 seconds' counts from" in said
    result = process_text(text)
    assert not result["program"]["rungs"], "no timer that runs from power-up"
    question, = ProgramIR.model_validate(result["ir"]).questions
    assert question.devices == ["MOTOR_2"] and "5 seconds" in question.text


@pytest.mark.parametrize("text", [
    "When Sensor 2 becomes active, start Motor 1 after 5 seconds.",
    "When Sensor 2 is active, start Motor 1 after 5 seconds.",
    "When Sensor 2 detects an object, start Motor 1 after 5 seconds.",
    "Start Motor 1 5 seconds after Sensor 2 turns on."])
def test_sensor_event_starts_the_delay(text, style):
    plc = Program(text, style)
    assert not messages(plc.result, "error") and not ir_of(text).questions
    assert seen(plc, 12) == NONE, "the PLC runs, but the sensor has not come"
    assert plc.run(4.8, SENSOR_2=True) == NONE and plc.run(0.4) == ONE
    assert plc.run(SENSOR_2=False) == NONE


@pytest.mark.parametrize("text", [
    "When Sensor 1 becomes inactive, start Motor 1 after 5 seconds.",
    "When Sensor 1 turns off, start Motor 1 after 5 seconds.",
    "Start Motor 1 5 seconds after Sensor 1 turns off."])
def test_sensor_that_turns_off_is_an_event_and_not_the_state_at_power_up(text, style):
    plc = Program(text, style)
    assert not messages(plc.result, "error")
    assert seen(plc, 12) == NONE, "Sensor 1 is off since power-up, but it has not turned off"
    assert plc.run(2, SENSOR_1=True) == NONE
    assert plc.run(4.8, SENSOR_1=False) == NONE and plc.run(0.4) == ONE
    assert plc.run(SENSOR_1=True) == NONE, "it runs as long as its signal lasts, like a motor that a sensor switches on"
    assert plc.run(3, SENSOR_1=False) == NONE
    plc.run(SENSOR_1=True)
    assert seen(plc, 4.5, SENSOR_1=False) == NONE, "a new event counts from the beginning"


def test_event_with_a_stop_still_follows_its_sensor(style):
    """Until the final decisions the stop made the motor go on without its sensor."""
    plc = Program("When Sensor 2 becomes active, start Motor 1 after 5 seconds. Press Stop to stop Motor 1.", style)
    plc.run(1, SENSOR_2=True)
    assert seen(plc, 8, SENSOR_2=False) == NONE
    assert plc.run(5.2, SENSOR_2=True) == ONE and plc.press("STOP_BUTTON") == NONE and seen(plc, 8) == NONE
    assert "keeps running after" not in messages(plc.result, "warning")


def test_condition_after_a_step_counts_from_the_step(style):
    plc = Program("Press Start to run Motor 1. If Sensor 1 is not active, start Motor 2 after 5 seconds." + STOP, style)
    assert seen(plc, 8) == NONE and plc.press("START_BUTTON") == ONE and plc.run(5.2) == BOTH


# ── Stop, and start again ──

@pytest.mark.parametrize("text, start", [(TIMED + STOP[1:], "START_BUTTON"), *((t, "START_BUTTON") for t in GLOBAL if "Press Stop" in t)])
def test_stop_and_a_new_start(text, start, style):
    plc = Program(text, style)
    for at in (0, 2, 4.9, 5.2, 9):
        plc.press(start)
        plc.run(at)
        assert plc.press("STOP_BUTTON") == NONE and seen(plc, 7) == NONE
        assert plc.press(start) == ONE and seen(plc, 4.8) == ONE and plc.run(0.4) == BOTH
        plc.press("STOP_BUTTON")


# ── Everything at once, against a model that knows nothing about rungs ──

class Model:
    """What the sentence says: a start, 5 seconds, Sensor 1 needed for Motor 2, and stops that end everything."""

    def __init__(self, by_sensor: bool, only_if: bool):
        self.by_sensor, self.only_if = by_sensor, only_if
        self.running, self.used, self.time = False, False, 0.0

    def scan(self, dt: float, start: bool, needed: bool, stop: bool) -> set[str]:
        if stop:
            self.running = False
        elif start and not self.used and not self.running:
            self.running, self.time = True, -dt
        self.used = start and (self.used or self.running or stop)
        if self.by_sensor and not start:
            self.running = False
        if not self.running:
            return NONE
        self.time += dt
        return ONE | ({"MOTOR_2"} if self.time > 4.999 and (needed or not self.only_if) else set())


@pytest.mark.parametrize("by_sensor", [False, True])
@pytest.mark.parametrize("only_if", [False, True])
@pytest.mark.parametrize("seed", range(3))
def test_random_signals_against_the_meaning(by_sensor, only_if, seed, style):
    begin, start = (("When Sensor 2 is active, start Motor 1", "SENSOR_2") if by_sensor else ("Press Start to run Motor 1", "START_BUTTON"))
    text = (f"{begin}. After 5 seconds, start Motor 2{' only if Sensor 1 is inactive' if only_if else ''}. "
            "When Sensor 3 detects an object, stop both Motor 1 and Motor 2." + STOP)
    plc, model, rng = Program(text, style), Model(by_sensor, only_if), random.Random(seed)
    signals = dict.fromkeys((start, "SENSOR_1", "SENSOR_3", "STOP_BUTTON"), False)
    on_for = 0
    for n in range(500):
        if rng.random() < 0.25:
            name = rng.choices(list(signals), (4, 4, 1, 1))[0]
            signals[name] = not signals[name] if name in (start, "SENSOR_1") else rng.random() < 0.4
        elif signals["SENSOR_3"] or signals["STOP_BUTTON"]:
            signals["SENSOR_3"] = signals["STOP_BUTTON"] = False
        wanted = model.scan(0.5, signals[start], not signals["SENSOR_1"], signals["SENSOR_3"] or signals["STOP_BUTTON"])
        got = plc.scan(0.5, **signals)[1] & BOTH
        late = abs(model.time - 5) < 0.6 and model.running and got == wanted - {"MOTOR_2"}  # a step bit is one scan later
        assert got == wanted or late, (n, signals, got, wanted, model.time)
        on_for += "MOTOR_2" in got
    assert on_for > 5, "the case was really exercised"
