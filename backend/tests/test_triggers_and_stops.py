"""Four decisions about what begins an operation, and what a stop does to it. From the sentence to the ladder.

1. A delay needs an event that begins it. If none is named, the user is asked, and there is no ladder until it is said.
2. A sensor after a start button is asked about when nothing says whether it belongs to the sequence. "Then" and "independently" say it.
3. After a stop, an output that a sensor runs stays off until the sensor has gone off and come on again.
4. A stop says when an output must be off. It never makes the output go on without its sensor: that has to be said.

The IR says each of these once (`Question`, `RestartInhibit`, `Operation.role`, `State.held`), and every later stage reads it there. The programs
run as equations, rungs and drawing side by side (see `ladder_reader`), scan by scan and in both latch styles. That is a simulation, and no PLC.
"""

import random

import pytest

from plc.boolean_engine import Block, BlockKind, lock_bit
from plc.expressions import FALSE, TRUE, Device
from plc.ir_validator import validate_ir
from plc.pipeline import process_text
from plc.program_ir import ActionType, OperationRole, ProgramIR, QuestionKind, Resolution
from ladder_reader import Program
from test_boolean_logic import checked_equations, on_target
from test_ir import messages
from test_semantic_rules import BOTH, DATASETS, NONE, ONE, ir_of, role, seen, stored, style  # noqa: F401 - `style` is a fixture

STOP = " Stop when the Stop button is pressed."


def asked(text: str, kind: QuestionKind) -> tuple[ProgramIR, dict]:
    """The program has exactly this question, and because of it no ladder at all."""
    result = process_text(text)
    ir = ProgramIR.model_validate(result["ir"])
    question, = ir.questions
    assert question.kind == kind and question.blocking and question.text in messages(result, "error")
    assert not result["program"]["rungs"] and not result["logic"]
    assert not [e for e in result["diagram"]["elements"] if e["type"] in ("coil", "contact", "timer")]
    assert set(result["ir_validation"]["withheld"]) == {o.target for o in ir.operations_of(ActionType.TURN_ON)}
    waiting = [o for o in ir.operations_of(ActionType.TURN_ON) if o.target in question.devices]
    assert waiting and all(o.resolution == Resolution.UNRESOLVED for o in waiting)
    return ir, result


# ── 1. A delay without an event that begins it ──

WITHOUT_EVENT = [
    "Start Motor 2 after 5 seconds.", "After 5 seconds, start Motor 2.", "Wait 5 seconds, then start Motor 2.",
    "Start Motor 2 after five seconds.", "Turn on Motor 2 after a delay of 5 seconds.", "Start Motor 2 5 seconds later.",
    "Start Motor 2 after 5 seconds. Press Stop to stop Motor 2.", "Start Motor 2 after 5 seconds and keep it running until Stop is pressed.",
    "Press Start to run Motor 1. Independently, start Motor 2 after 5 seconds. Press Stop to stop both motors.",
]


@pytest.mark.parametrize("text", WITHOUT_EVENT)
def test_a_delay_that_nothing_begins_is_asked_about(text):
    ir, _ = asked(text, QuestionKind.MISSING_TRIGGER)
    timer, = ir.timers
    assert timer.enabled_by == [], "no event is made up, and power-up is none"
    assert ir.questions[0].text == f"What starts the {timer.text} before MOTOR_2 starts?" and ir.questions[0].devices == ["MOTOR_2"]
    assert timer.text in {s.id: s.text for s in ir.statements}[ir.questions[0].statement], "the instruction is kept with the question"


@pytest.mark.parametrize("text", WITHOUT_EVENT)
def test_each_suggested_answer_begins_the_delay(text, style):
    ir = ir_of(text)
    question, = ir.questions
    replaced = next(o.trace.statements for o in ir.operations_on("MOTOR_2", ActionType.TURN_ON))
    for answer, event in zip(question.answers, ({"START_BUTTON": True}, {"SENSOR_1": True}), strict=True):
        whole = " ".join(answer if s.id == replaced[0] else f"{s.text}." for s in ir.statements if s.id not in replaced[1:])
        plc = Program(whole, style)
        assert not ProgramIR.model_validate(plc.result["ir"]).questions, whole
        assert seen(plc, 12) == NONE, "nothing starts with the PLC"
        assert "MOTOR_2" not in plc.run(4.7, **event) and "MOTOR_2" in plc.run(0.6), whole


@pytest.mark.parametrize("text, event", [
    ("When Sensor 2 becomes active, start Motor 2 after 5 seconds.", "SENSOR_2"),
    ("5 seconds after Sensor 2 turns on, start Motor 2.", "SENSOR_2"),
    ("Start Motor 2 5 seconds after Start is pressed.", "START_BUTTON"),
    ("Start Motor 2 after Sensor 2 has been active for 5 seconds.", "SENSOR_2")])
def test_a_named_event_begins_the_delay_each_time(text, event, style):
    plc = Program(text, style)
    assert seen(plc, 12) == NONE
    assert plc.run(4.7, **{event: True}) == NONE and plc.run(0.6) == {"MOTOR_2"}
    assert not ir_of(text).questions


def test_the_answer_keeps_the_word_that_separates_the_operations():
    question, = ir_of("Press Start to run Motor 1. Independently, start Motor 2 after 5 seconds.").questions
    assert question.answers[1] == "Independently, when Sensor 1 becomes active, start motor 2 after 5 seconds."


def test_a_condition_is_not_the_event_that_begins_a_delay(style):
    """'Sensor 1 is inactive' is already so when the PLC starts. As a condition for a delay that has an event, it is fine."""
    result = process_text("Start Motor 2 after 5 seconds only if Sensor 1 is inactive.")
    assert not result["program"]["rungs"] and "What starts the 5 seconds before MOTOR_2 starts?" in messages(result, "error")
    plc = Program("When Sensor 2 becomes active, start Motor 2 after 5 seconds only if Sensor 1 is inactive.", style)
    assert seen(plc, 12) == NONE and plc.run(4.7, SENSOR_2=True) == NONE and plc.run(0.6) == {"MOTOR_2"}
    assert plc.run(SENSOR_1=True) == NONE


def test_a_delay_in_a_sequence_begins_with_the_step_before(style):
    plc = Program("Press Start to run Motor 1. After 5 seconds, start Motor 2. Press Stop to stop both motors.", style)
    assert seen(plc, 12) == NONE
    assert plc.press("START_BUTTON") == ONE and plc.run(4.7) == ONE and plc.run(0.5) == BOTH


def test_no_delay_of_the_datasets_is_without_a_beginning():
    checked = 0
    for text in DATASETS:
        result = process_text(text)
        if "ir" not in result or not result["program"]["rungs"]:
            continue
        ir = ProgramIR.model_validate(result["ir"])
        for op in ir.operations_of(ActionType.TURN_ON):
            if timer := ir.timer_of(op):
                assert timer.enabled_by and all(timer.enabled_by), text
                checked += 1
    assert checked > 60


def test_a_delay_without_a_beginning_and_without_a_question_is_invalid():
    """If the builder ever forgets to ask, the validator does not let the program through."""
    ir = ir_of("Start Motor 2 after 5 seconds.").model_copy(update={"questions": []})
    report = validate_ir(ir)
    assert not report.structurally_valid and any("Nothing begins the delay" in i.message for i in report.issues)
    assert not report.equations, "so there is nothing to draw"


# ── 2. A sensor that may or may not belong to the sequence ──

UNCLEAR = "Press Start to run Motor 1. When Sensor 1 is active, start Motor 2."


@pytest.mark.parametrize("text", [
    UNCLEAR, UNCLEAR + " Press Stop to stop everything.", UNCLEAR.replace("is active", "turns on"), UNCLEAR.replace("When", "If"),
    "Press Start to run Motor 1. Start Motor 2 when Sensor 1 is active.",
    "Press Start to run Motor 1. When Sensor 1 is active, start Motor 2 after 5 seconds."])
def test_an_unclear_dependency_is_asked_about(text):
    ir, _ = asked(text, QuestionKind.UNCLEAR_DEPENDENCY)
    question, = ir.questions
    assert question.devices == ["MOTOR_2"] and question.between == ["START_BUTTON", "SENSOR_1"], "both readings are kept"
    assert question.text == ("Does MOTOR_2 belong to the sequence that START_BUTTON begins, or does SENSOR_1 start it at any time?")
    statement, = [s for s in ir.statements if s.id == question.statement]
    assert "sensor 1" in statement.text.lower() and "motor 2" in statement.text.lower()
    assert [a.split()[0] for a in question.answers] == ["Then", "Independently,"]
    assert role(ir, "MOTOR_2", ActionType.TURN_ON) == {OperationRole.LEVEL}, "nothing is linked that nobody has linked"


def test_then_connects_the_operations(style):
    text = "Press Start to run Motor 1. Then when Sensor 1 is active, start Motor 2."
    plc = Program(text, style)
    assert not ir_of(text).questions and role(ir_of(text), "MOTOR_2", ActionType.TURN_ON) == {OperationRole.STEP}
    assert seen(plc, 2, SENSOR_1=True) == NONE and plc.run(SENSOR_1=False) == NONE
    assert plc.press("START_BUTTON") == ONE and plc.run(SENSOR_1=True) == BOTH


def test_independently_separates_the_operations(style):
    text = "Press Start to run Motor 1. Independently, when Sensor 1 is active, start Motor 2."
    plc = Program(text, style)
    assert not ir_of(text).questions and role(ir_of(text), "MOTOR_2", ActionType.TURN_ON) == {OperationRole.LEVEL}
    assert plc.run(SENSOR_1=True) == {"MOTOR_2"} and plc.run(SENSOR_1=False) == NONE


def test_while_says_what_the_motor_follows(style):
    """So the ladder does that. The other reading is only pointed out, and nothing is withheld."""
    plc = Program("Press Start to run Motor 1. While Sensor 1 is active, run Motor 2.", style)
    question, = ProgramIR.model_validate(plc.result["ir"]).questions
    assert not question.blocking and question.text in messages(plc.result, "warning") and not plc.result["ir_validation"]["withheld"]
    assert plc.run(SENSOR_1=True) == {"MOTOR_2"} and plc.run(SENSOR_1=False) == NONE


@pytest.mark.parametrize("text", [
    "When Sensor 1 is active, start Motor 2.", "When Sensor 1 is active, start Motor 2. Press Stop to stop Motor 2.",
    "When Sensor 2 is active, start Motor 1. When Sensor 1 is active, start Motor 2.",
    "When Sensor 1 is active, start Motor 2 after 5 seconds.", "When Sensor 1 is active, start Motor 2. Press Start to run Motor 1."])
def test_an_independent_sensor_trigger_needs_no_question(text, style):
    plc = Program(text, style)
    assert not ir_of(text).questions and plc.run(1) == NONE
    assert "MOTOR_2" in plc.run(6, SENSOR_1=True) and "MOTOR_2" not in plc.run(SENSOR_1=False)


# ── 3. No start by a signal that was there before the stop ended ──

FOLLOWS = "When Sensor 2 is active, run Motor 1."
KEPT = "When Sensor 2 is active, run Motor 1 and keep it running even after Sensor 2 turns off."
STOPPED = [
    FOLLOWS + STOP, "Run Motor 1 while Sensor 2 is active. Press Stop to stop Motor 1.", FOLLOWS + " If Stop is pressed, Motor 1 must not run.",
    "When Sensor 2 turns ON, start Motor 1." + STOP, "When Sensor 2 becomes active, start Motor 1. Press Stop to stop everything.",
    KEPT + STOP, "When Sensor 2 is active, start Motor 1 and keep it running until Stop is pressed.",
]


@pytest.mark.parametrize("text", STOPPED)
@pytest.mark.parametrize("held", [1, 2, 60])  # scans
def test_the_sensor_has_to_come_again_after_a_stop(text, held, style):
    plc = Program(text, style)
    for _ in range(3):
        assert plc.scan(0.1, SENSOR_2=True)[1] & ONE == ONE
        for _ in range(held):
            assert plc.scan(0.1, STOP_BUTTON=True)[1] & ONE == NONE, "off in the same scan, and as long as Stop is held"
        assert seen(plc, 30, STOP_BUTTON=False) == NONE, "releasing Stop starts nothing, however long the sensor stays on"
        assert seen(plc, 5, SENSOR_2=False) == NONE
        assert plc.scan(0.1, SENSOR_2=True)[1] & ONE == ONE, "a new signal does"
        plc.run(SENSOR_2=False, STOP_BUTTON=True)
        plc.run(STOP_BUTTON=False)


@pytest.mark.parametrize("text", STOPPED)
def test_a_signal_that_comes_during_the_stop_is_no_new_start(text, style):
    plc = Program(text, style)
    plc.run(1, STOP_BUTTON=True)
    assert plc.run(1, SENSOR_2=True) == NONE
    assert seen(plc, 5, STOP_BUTTON=False) == NONE
    plc.run(SENSOR_2=False)
    assert plc.run(SENSOR_2=True) == ONE


@pytest.mark.parametrize("text", STOPPED)
def test_a_stop_without_the_sensor_leaves_nothing_behind(text, style):
    plc = Program(text, style)
    for _ in range(2):
        assert plc.press("STOP_BUTTON") == NONE
    assert not plc.stored() and plc.run(SENSOR_2=True) == ONE, "the first signal after it starts the motor"


def test_short_signals_of_one_scan_are_seen(style):
    plc = Program(FOLLOWS + STOP, style)
    plc.run(SENSOR_2=True)
    assert plc.scan(0.01, STOP_BUTTON=True)[1] & ONE == NONE and seen(plc, 5, STOP_BUTTON=False) == NONE
    plc.scan(0.01, SENSOR_2=False)
    assert plc.scan(0.01, SENSOR_2=True)[1] & ONE == ONE


@pytest.mark.parametrize("text", ["When Start is pressed or Sensor 2 is active, run Motor 1." + STOP,
                                  "When Start is pressed or Sensor 2 is active, start Motor 1. Press Stop to stop everything."])
def test_a_start_button_is_a_new_start_although_the_sensor_is_still_on(text, style):
    plc = Program(text, style)
    assert plc.run(SENSOR_2=True) == ONE and plc.press("STOP_BUTTON") == NONE and seen(plc, 5) == NONE
    assert plc.press("START_BUTTON") == ONE and plc.run(5) == ONE
    assert plc.press("STOP_BUTTON") == NONE and seen(plc, 5) == NONE, "the next stop counts again"
    assert plc.run(START_BUTTON=True, STOP_BUTTON=True) == NONE, "Stop wins"


@pytest.mark.parametrize("words, on, off, still_on", [
    ("Sensor 2 and Sensor 3 are active", ["SENSOR_2", "SENSOR_3"], ["SENSOR_3"], []),
    ("Sensor 2 or Sensor 3 is active", ["SENSOR_2", "SENSOR_3"], ["SENSOR_2", "SENSOR_3"], ["SENSOR_2"])])
def test_the_whole_condition_has_to_end(words, on, off, still_on, style):
    plc = Program(f"When {words}, run Motor 1." + STOP, style)
    assert plc.run(**dict.fromkeys(on, True)) == ONE and plc.press("STOP_BUTTON") == NONE
    if still_on:  # the other sensor alone would have kept it running
        plc.run(**dict.fromkeys(still_on, False))
        assert seen(plc, 2, **dict.fromkeys(still_on, True)) == NONE
    assert plc.run(**dict.fromkeys(off, False)) == NONE
    assert plc.run(**dict.fromkeys(off, True)) == ONE


@pytest.mark.parametrize("start", ["When Sensor 2 is active, start Motor 1 after 5 seconds.",
                                   "When Sensor 2 has been active for 5 seconds, start Motor 1."])
def test_a_delay_begins_again_with_the_new_signal(start, style):
    plc = Program(start + STOP, style)
    for before in (2, 6):  # stopped during the delay, and after it
        plc.run(before, SENSOR_2=True)
        assert plc.press("STOP_BUTTON") == NONE and seen(plc, 12) == NONE
        plc.run(SENSOR_2=False)
        assert plc.run(4.7, SENSOR_2=True) == NONE and plc.run(0.6) == ONE
        plc.run(SENSOR_2=False)


def test_each_motor_waits_for_its_own_sensor(style):
    plc = Program("When Sensor 1 is active, run Motor 1. When Sensor 2 is active, run Motor 2. Press Stop to stop everything.", style)
    assert plc.run(SENSOR_1=True, SENSOR_2=True) == BOTH and plc.press("STOP_BUTTON") == NONE and seen(plc, 5) == NONE
    plc.run(SENSOR_1=False)
    assert plc.run(SENSOR_1=True) == ONE, "Sensor 2 has been on all the time"
    plc.run(SENSOR_2=False)
    assert plc.run(SENSOR_2=True) == BOTH


@pytest.mark.parametrize("stop, signal", [("When the emergency stop is pressed, stop everything.", "EMERGENCY_STOP"),
                                          ("When Sensor 3 detects an object, stop both motors.", "SENSOR_3")])
def test_every_stop_for_the_whole_process_does_it(stop, signal, style):
    plc = Program("When Sensor 1 is active, run Motor 1. When Sensor 2 is active, run Motor 2. " + stop, style)
    assert plc.run(SENSOR_1=True, SENSOR_2=True) == BOTH and plc.run(**{signal: True}) == NONE
    assert seen(plc, 5, **{signal: False}) == NONE
    plc.run(SENSOR_1=False, SENSOR_2=False)
    assert plc.run(SENSOR_1=True, SENSOR_2=True) == BOTH


@pytest.mark.parametrize("text", [
    "When Sensor 2 is active, start Motor 1. After 5 seconds, stop Motor 1 and start Motor 2.",
    "When Sensor 2 is active, start Motor 1 and keep it running even after Sensor 2 turns off. After 5 seconds, start Motor 2.",
    "When Sensor 2 is active, start Motor 1 and keep it running even after Sensor 2 turns off. When Motor 1 starts, start Motor 2."])
@pytest.mark.parametrize("at", [2, 8])
def test_a_stored_sequence_needs_a_new_signal_as_well(text, at, style):
    plc = Program(text + " Press Stop to stop everything.", style)
    assert plc.run(at, SENSOR_2=True) != NONE and plc.press("STOP_BUTTON") == NONE
    assert seen(plc, 15) == NONE, "Sensor 2 has been on all the time"
    plc.run(SENSOR_2=False)
    assert "MOTOR_1" in plc.run(1, SENSOR_2=True) and plc.run(1, SENSOR_2=False) != NONE, "and it is still stored"


def test_the_ir_says_what_the_lock_waits_for():
    ir = ir_of("When Start is pressed or Sensor 2 is active, run Motor 1." + STOP)
    inhibit, = ir.restart_inhibits
    stop, = ir.operations_on("MOTOR_1", ActionType.TURN_OFF)
    assert (inhibit.device, inhibit.stopped_by, stop.role) == ("MOTOR_1", [stop.id], OperationRole.GLOBAL_STOP)
    assert [[ir.condition(c).source for c in a] for a in inhibit.signal] == [["SENSOR_2"]]
    assert [[ir.condition(c).source for c in a] for a in inhibit.released_by] == [["START_BUTTON"]]
    assert not ir_of(FOLLOWS).restart_inhibits, "without a stop there is nothing to wait for"
    assert not ir_of("Press Start to run Motor 1. Press Stop to stop Motor 1.").restart_inhibits, "a button is pressed anew anyway"


def test_the_lock_has_an_entry_in_the_memory_table():
    lock, = [m for m in process_text(FOLLOWS + STOP)["memory"]["elements"] if m["id"] == lock_bit("MOTOR_1")]
    assert (lock["owner"], lock["set_when"], lock["reset_when"]) == ("MOTOR_1", "STOP_BUTTON", "NOT SENSOR_2")
    assert lock["read_by"] == ["MOTOR_1"] and "was stopped" in lock["purpose"] and not lock["initial"]


LOCK = lock_bit("MOTOR_1")
DAMAGE = {
    "the lock never comes": (on_target(LOCK, start=FALSE), "does not wait for a new start signal"),
    "the lock forgets": (on_target(LOCK, held=False), "does not wait for a new start signal"),
    "the lock never ends": (on_target(LOCK, blocks=()), "does not wait for a new start signal"),
    "the lock ends with the stop": (on_target(LOCK, blocks=(Block(kind=BlockKind.PERMIT, when=Device(id="SENSOR_2")),)),
                                    "does not wait for a new start signal"),
    "the output does not look at the lock": (on_target("MOTOR_1", blocks=lambda e: tuple(b for b in e.blocks if b.kind != BlockKind.RESTART)),
                                             "does not switch it off in every branch"),
    "the lock is always on": (on_target(LOCK, start=TRUE), "does not wait for a new start signal"),
    "the output is stored": (on_target("MOTOR_1", held=True), "without its start condition"),
}


@pytest.mark.parametrize("fault", DAMAGE)
def test_a_damaged_lock_is_rejected(fault):
    change, reason = DAMAGE[fault]
    assert not checked_equations(FOLLOWS + STOP)
    assert reason in " ".join(why for why, _ in checked_equations(FOLLOWS + STOP, change).values())


@pytest.mark.parametrize("change, fault", [
    ({"signal": []}, "which signal has to come again"), ({"stopped_by": []}, "which stop it belongs to"), ({"device": "MOTOR_9"}, "MOTOR_9")])
def test_an_incomplete_restart_inhibit_is_invalid(change, fault):
    ir = ir_of(FOLLOWS + STOP)
    ir.restart_inhibits[0] = ir.restart_inhibits[0].model_copy(update=change)
    report = validate_ir(ir)
    assert not report.structurally_valid and any(fault in i.message for i in report.issues)


def test_no_stop_of_the_datasets_is_followed_by_a_restart():
    """Whatever has run, and whatever is still on: once a stop for the whole process is over, nothing starts until an input changes."""
    checked, r = 0, random.Random(1)
    for text in DATASETS:
        result = process_text(text)
        if "ir" not in result or not result["program"]["rungs"]:
            continue
        ir = ProgramIR.model_validate(result["ir"])
        stops = {c.source: o.target for o in ir.operations_of(ActionType.TURN_OFF) if o.role == OperationRole.GLOBAL_STOP
                 for a in o.trigger for c in map(ir.condition, a) if len(a) == 1 and c.source.startswith(("STOP", "EMERGENCY"))}
        if not stops or any(not o.trigger for o in ir.operations_of(ActionType.TURN_ON)):
            continue  # "Start Motor 1" without any condition is on whenever nothing stops it, and the user is told so
        plc = Program(text)
        inputs = [d.id for d in ir.devices if d.role == "INPUT" and d.id not in stops]
        for stop, device in stops.items():
            for _ in range(4):
                for _ in range(4):
                    plc.run(r.choice([0, 0.5, 3]), **{i: r.random() < 0.6 for i in inputs})
                plc.run(**{i: False for i in inputs if "BUTTON" in i})
                assert device not in plc.run(**{stop: True}), text
                assert device not in seen(plc, 4, **{stop: False}), text
        checked += 1
    assert checked > 60


# ── 4. A stop stores nothing ──

STARTS = ["When Sensor 2 turns ON, start Motor 1", "When Sensor 2 is active, start Motor 1", "When Sensor 2 becomes active, run Motor 1",
          "If Sensor 2 detects an object, turn on Motor 1", "Start Motor 1 when Sensor 2 comes on", "When Sensor 2 is active, start Motor 1 after 3 seconds",
          "When Sensor 2 has been active for 3 seconds, start Motor 1", "When Sensor 2 and Sensor 3 are active, start Motor 1"]
STOPS = [STOP, " Press Stop to stop Motor 1.", " If Stop is pressed, stop Motor 1.", " Press Stop to stop everything.",
         " Stop Motor 1 3 seconds after Stop is pressed."]


@pytest.mark.parametrize("start", STARTS)
@pytest.mark.parametrize("stop", STOPS)
def test_a_stop_does_not_change_what_the_trigger_means(start, stop, style):
    """As long as Stop is not pressed, the program with the stop does exactly what it does without it."""
    without, with_stop = Program(start + ".", style), Program(start + "." + stop, style)
    a, b = ir_of(start + "."), ir_of(start + "." + stop)
    assert role(a, "MOTOR_1", ActionType.TURN_ON) == role(b, "MOTOR_1", ActionType.TURN_ON) == {OperationRole.LEVEL}
    assert not a.on_state("MOTOR_1").held and not b.on_state("MOTOR_1").held
    assert stored(with_stop) == {LOCK} if "3 seconds after Stop" not in stop else LOCK in stored(with_stop)
    r, ran = random.Random(start), 0
    for _ in range(40):
        signals = {s: r.random() < 0.7 for s in ("SENSOR_2", "SENSOR_3")}
        for dt in r.choice([[0.1], [0.1] * 12, [0.1] * 40]):
            on, same = (p.scan(dt, **signals)[1] & ONE for p in (without, with_stop))
            assert on == same, signals
            ran += bool(on)
    assert ran


def test_a_stopped_motor_that_follows_a_sensor_goes_off_with_either(style):
    plc = Program("When Sensor 2 turns ON, start Motor 1." + STOP, style)
    assert plc.run(3, SENSOR_2=True) == ONE and plc.run(SENSOR_2=False) == NONE, "it follows the sensor"
    assert plc.run(3, SENSOR_2=True) == ONE and plc.run(STOP_BUTTON=True) == NONE, "and Stop overrides it"


@pytest.mark.parametrize("text", [
    "When Sensor 2 turns ON, start Motor 1 and keep it running even after Sensor 2 turns OFF.",
    "When Sensor 2 turns ON, start Motor 1 and keep it running until Stop is pressed.",
    "When Sensor 2 turns ON, latch Motor 1 on.",
    "When Sensor 2 turns ON, start Motor 1 after 3 seconds and keep it running even after Sensor 2 turns OFF."])
def test_latching_that_is_asked_for_is_stored(text, style):
    text += "" if "until" in text else STOP
    ir, plc = ir_of(text), Program(text, style)
    assert ir.on_state("MOTOR_1").held and role(ir, "MOTOR_1", ActionType.TURN_ON) == {OperationRole.EVENT}
    assert stored(plc) - {LOCK}, "the memory engine stores it"
    assert plc.run(4, SENSOR_2=True) == ONE and plc.run(20, SENSOR_2=False) == ONE
    assert plc.press("STOP_BUTTON") == NONE and seen(plc, 8) == NONE


def test_a_late_stop_leaves_time_after_the_stop_and_not_after_the_sensor(style):
    plc = Program("When Sensor 2 is active, run Motor 1. Stop Motor 1 3 seconds after Stop is pressed.", style)
    assert plc.run(2, SENSOR_2=True) == ONE and plc.run(SENSOR_2=False) == NONE, "the 3 seconds belong to Stop"
    plc.run(SENSOR_2=True)
    assert plc.press("STOP_BUTTON") == ONE and plc.run(2.7) == ONE and plc.run(0.5) == NONE, "one press is enough"
    assert seen(plc, 10) == NONE
    plc.run(SENSOR_2=False)
    assert plc.run(SENSOR_2=True) == ONE
    assert "no explicit stop condition" not in messages(plc.result, "warning"), "the late stop is one"


@pytest.mark.parametrize("text, end", [
    ("Start Motor 1 when Start is pressed. When Sensor 1 has counted 4 products, wait 3 seconds and then stop Motor 1. "
     "Reset the counter when Reset is pressed.", 4),
    ("When Start is pressed, start Motor 1. Stop Motor 1 3 seconds after Sensor 1 turns on.", 1),
    ("When Start is pressed, start Motor 1. Stop Motor 1 3 seconds after Stop is pressed.", 0)])
def test_what_a_button_starts_goes_on_until_its_late_stop(text, end, style):
    """The counterpart: only the time tells when it ends, so the start has to be stored."""
    plc = Program(text, style)
    assert plc.press("START_BUTTON") == ONE and plc.run(20) == ONE
    for _ in range(end or 1):
        assert plc.press("SENSOR_1" if end else "STOP_BUTTON") == ONE
    assert plc.run(2.7) == ONE and plc.run(0.5) == NONE and seen(plc, 5) == NONE


def test_a_delay_does_not_change_the_reading_and_it_is_said(style):
    """'Detects' with a delay and an end by another sensor used to be stored, although the same sentence without the delay was not."""
    for delay in ("", " after 2 seconds"):
        text = f"When Sensor 1 detects a box, extend the cylinder{delay}. Retract the cylinder when Sensor 2 is active."
        plc = Program(text, style)
        assert plc.run(3, SENSOR_1=True) == {"CYLINDER"} and plc.run(SENSOR_1=False) == NONE
        assert "CYLINDER runs only while SENSOR_1 is true" in messages(plc.result, "warning")
        assert "'keep it running'" in messages(plc.result, "warning")


@pytest.mark.parametrize("text, target, held, reason", [
    ("When Sensor 2 is active, start Motor 1 after 5 seconds." + STOP, "MOTOR_1", None, ""),
    ("When Sensor 2 is active, run Motor 1. Stop Motor 1 3 seconds after Stop is pressed.", "RUN_SEQ", True,
     "would store its start signal, which no instruction asks for"),
    ("When Start is pressed, start Motor 1. Stop Motor 1 3 seconds after Sensor 1 turns on.", "RUN_SEQ", False,
     "stay off although it should be on")])
def test_storing_too_much_or_too_little_is_rejected(text, target, held, reason):
    assert not checked_equations(text)
    if held is not None:
        assert reason in " ".join(why for why, _ in checked_equations(text, on_target(target, held=held)).values())


FOLLOWER = ("Start Motor 1 when Start is pressed. Stop it when Stop is pressed. Start Motor 2 5 seconds after Motor 1 starts. "
            "Stop Motor 2 when Motor 1 stops.")


@pytest.mark.parametrize("more, trip", [("", "STOP_BUTTON"), (" If the overload trips, stop Motor 1.", "OVERLOAD_RELAY")])
def test_a_device_that_stops_together_with_another_one(more, trip, style):
    """What stops Motor 1 cancels the whole sequence, so the last sentence is fulfilled in the same moment."""
    plc = Program(FOLLOWER + more, style)
    assert plc.press("START_BUTTON") == ONE and plc.run(4.8) == ONE and plc.run(0.5) == BOTH
    assert plc.press(trip) == NONE and seen(plc, 12) == NONE
    assert plc.press("START_BUTTON") == ONE and plc.press(trip) == NONE and seen(plc, 12) == NONE  # stopped before Motor 2 came


@pytest.mark.parametrize("last", [
    "Stop Motor 2 5 seconds after Motor 1 stops.", "When Motor 1 stops and Sensor 1 is active, stop Motor 2.", "When Motor 1 stops, start Motor 3."])
def test_what_needs_more_than_the_stop_itself_is_still_refused(last):
    result = process_text(FOLLOWER.replace("Stop Motor 2 when Motor 1 stops.", last))
    assert result["ir_validation"]["status"] != "valid" and "MOTOR_1" in result["ir_validation"]["withheld"]


def test_a_stop_between_steps_still_works_with_a_sensor_sequence(style):
    text = "When Sensor 2 is active, start Motor 1. After 5 seconds, start Motor 2. Press Stop to stop everything."
    plc = Program(text, style)
    assert plc.run(4.8, SENSOR_2=True) == ONE and plc.run(0.5) == BOTH and plc.press("STOP_BUTTON") == NONE and seen(plc, 12) == NONE
    plc.run(SENSOR_2=False)
    assert plc.run(1, SENSOR_2=True) == ONE and plc.run(SENSOR_2=False) == NONE
