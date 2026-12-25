"""No output of a sequence may start without the start command of that sequence.

"After 5 seconds, start Motor 2 only if Sensor 1 is not active": the 5 seconds and the sensor say when Motor 2 may start. They never
replace the Start command. Every program runs as equations, rungs and drawing side by side (see `ladder_reader`), in both latch styles.
"""

import random
from itertools import product

import pytest

from plc.boolean_engine import build_equations
from plc.boolean_validator import check_equations
from plc.expressions import Device, Not, Or, StepActive, TimerDone, any_of
from plc.ir import LatchStyle
from plc.ir_validator import validate_ir
from plc.pipeline import process_text
from plc.program_ir import ProgramIR
from ladder_reader import Program, conducts
from test_ir import messages

STYLES = [s.value for s in LatchStyle]
TASK = "Press Start to run Motor 1. After 5 seconds, start Motor 2 only if Sensor 1 is not active. Press Stop to stop everything."

# The sensor is needed all the time: Motor 2 is off whenever Sensor 1 is active.
NEEDED = [
    TASK,
    "Press Start to run Motor 1. After 5 seconds, start Motor 2 only if Sensor 1 is not active and keep it running. Press Stop to stop "
    "everything.",
    "Press Start to run Motor 1. After 5 seconds, start Motor 2 unless Sensor 1 is active. Press Stop to stop everything.",
    "Press Start to run Motor 1. Only if Sensor 1 is not active, start Motor 2 after 5 seconds. Press Stop to stop everything.",
    "Press Start to run Motor 1. Start Motor 2 5 seconds after Motor 1 starts, only if Sensor 1 is not active. Press Stop to stop everything.",
    "When Start is pressed, start Motor 1 and after 5 seconds start Motor 2 only if Sensor 1 is not active. Press Stop to stop everything.",
    "Press Stop to stop everything. When Start is pressed, start Motor 1. After 5 seconds, start Motor 2 only if Sensor 1 is not active.",
    "Press Start to begin. After 5 seconds, start Motor 2 only if Sensor 1 is not active. Press Stop to stop Motor 2.",
    "When Start is pressed, start Motor 2 after 5 seconds only if Sensor 1 is not active. Press Stop to stop Motor 2.",
    "5 seconds after Start is pressed, start Motor 2 only if Sensor 1 is not active. Press Stop to stop Motor 2.",
    "Start Motor 2 5 seconds after Start is pressed, only if Sensor 1 is not active. Press Stop to stop Motor 2.",
    "Start Motor 2 only if Sensor 1 is not active, 5 seconds after Start is pressed. Press Stop to stop Motor 2.",
]
# The sensor only decides whether Motor 2 may start.
AT_START = [
    "Press Start to run Motor 1. After 5 seconds, start Motor 2 if Sensor 1 is not active. Press Stop to stop everything.",
    "Press Start to run Motor 1. If Sensor 1 is not active, start Motor 2 after 5 seconds. Press Stop to stop everything.",
    "Press Start to run Motor 1. If Sensor 1 is still inactive after 5 seconds, start Motor 2. Press Stop to stop everything.",
    "Start Motor 2 5 seconds after Start is pressed if Sensor 1 is not active. Press Stop to stop Motor 2.",
]
ALL = NEEDED + AT_START


@pytest.fixture(params=STYLES)
def style(request):
    return request.param


def seen(plc: Program, seconds: float, output: str = "MOTOR_2", **signals: bool) -> bool:
    """Whether the output is on after at least one scan of 50 ms."""
    return any([output in plc.scan(0.05, **signals)[1] for _ in range(round(seconds * 20))])


def running(text: str, style: str) -> Program:
    """The program with Motor 2 on, 6 seconds after Start."""
    plc = Program(text, style)
    plc.press("START_BUTTON")
    assert "MOTOR_2" in plc.run(6), messages(plc.result, "error")
    return plc


# ── The ten required cases ──

@pytest.mark.parametrize("text", ALL)
def test_1_timer_without_start_never_starts_motor_2(text, style):
    plc = Program(text, style)
    assert plc.outputs >= {"MOTOR_2"}
    for active in (False, True, False, True, False):
        assert not seen(plc, 7, SENSOR_1=active)
    assert plc.run(0, STOP_BUTTON=True) == set() and not seen(plc, 7, STOP_BUTTON=False)


@pytest.mark.parametrize("text", ALL)
def test_2_start_and_a_finished_timer_start_motor_2(text, style):
    plc = Program(text, style)
    plc.press("START_BUTTON")
    assert not seen(plc, 4.8)
    assert "MOTOR_2" in plc.run(0.4)
    assert "MOTOR_2" in plc.run(60)


@pytest.mark.parametrize("text", ALL)
def test_3_active_sensor_keeps_motor_2_off(text, style):
    plc = Program(text, style)
    plc.run(SENSOR_1=True)
    plc.press("START_BUTTON")
    assert not seen(plc, 20)
    # The start is still wanted: it was not cancelled, it only waits for the sensor.
    assert "MOTOR_2" in plc.run(0.2, SENSOR_1=False)


@pytest.mark.parametrize("text", ALL)
def test_3_only_the_sensor_at_the_end_of_the_delay_counts(text, style):
    plc = Program(text, style)
    plc.press("START_BUTTON")
    plc.run(2, SENSOR_1=True)  # a part passes by during the 5 seconds, which go on
    assert not seen(plc, 2.8, SENSOR_1=False)
    assert "MOTOR_2" in plc.run(0.4)

    plc = Program(text, style)
    plc.press("START_BUTTON")
    plc.run(4)
    assert not seen(plc, 5, SENSOR_1=True)


@pytest.mark.parametrize("text", NEEDED)
def test_4_sensor_stops_the_running_motor_2(text, style):
    plc = running(text, style)
    others = plc.run() - {"MOTOR_2"}
    assert "MOTOR_2" not in plc.scan(0.01, SENSOR_1=True)[1]
    assert plc.run(10) == others, "the other motors go on"
    assert plc.run(SENSOR_1=False) == others | {"MOTOR_2"}


@pytest.mark.parametrize("text", NEEDED)
def test_4_motor_2_running_again_is_announced(text):
    said = messages(process_text(text), "warning")
    assert "MOTOR_2 is off whenever SENSOR_1 is true" in said


@pytest.mark.parametrize("text", AT_START)
def test_4_with_a_plain_if_the_sensor_only_matters_at_the_start(text, style):
    assert "MOTOR_2" in running(text, style).run(10, SENSOR_1=True)


@pytest.mark.parametrize("text", ALL)
@pytest.mark.parametrize("at", [0.0, 2.5, 4.9])
def test_5_stop_during_the_timer(text, at, style):
    plc = Program(text, style)
    plc.press("START_BUTTON")
    plc.run(at)
    assert plc.scan(0.01, STOP_BUTTON=True)[1] & plc.outputs == set()
    assert not seen(plc, 12, STOP_BUTTON=False)
    assert plc.run() == set()


@pytest.mark.parametrize("text", ALL)
def test_6_stop_after_the_timer(text, style):
    plc = running(text, style)
    assert plc.scan(0.01, STOP_BUTTON=True)[1] & plc.outputs == set(), "Stop must act in the same scan"
    for active in (False, True, False):  # neither the old timer nor the sensor may start it again
        assert not seen(plc, 7, STOP_BUTTON=False, SENSOR_1=active)


@pytest.mark.parametrize("text", ALL)
def test_7_a_new_start_begins_from_the_beginning(text, style):
    plc = running(text, style)
    for _ in range(2):
        plc.press("STOP_BUTTON")
        plc.press("START_BUTTON")
        assert not seen(plc, 4.8), "the full 5 seconds must pass again"
        assert "MOTOR_2" in plc.run(0.4)


INDEPENDENT = [
    # one start, two motors with a condition each
    ("Press Start to run Motor 1. After 5 seconds, start Motor 2 only if Sensor 1 is not active and start Motor 3 only if Sensor 2 is not "
     "active. Press Stop to stop everything.", 5, 5, False),
    ("Press Start to run Motor 1. 5 seconds after Motor 1 starts, start Motor 2 only if Sensor 1 is not active. 8 seconds after Motor 1 "
     "starts, start Motor 3 only if Sensor 2 is active. Press Stop to stop everything.", 5, 8, True),
]


@pytest.mark.parametrize("text, second, third, needs", INDEPENDENT)
@pytest.mark.parametrize("one, two", product((False, True), repeat=2))
def test_8_motors_with_conditions_of_their_own(text, second, third, needs, one, two, style):
    plc = Program(text, style)
    plc.run(SENSOR_1=one, SENSOR_2=two)
    assert not seen(plc, 10, "MOTOR_2") and not seen(plc, 10, "MOTOR_3")
    plc.press("START_BUTTON")
    expected = {"MOTOR_1"} | ({"MOTOR_2"} if not one else set()) | ({"MOTOR_3"} if two == needs else set())
    assert plc.run(min(second, third) - 0.2) == {"MOTOR_1"}
    assert plc.run(abs(third - second) + 0.4) == expected
    assert plc.run(0, STOP_BUTTON=True) == set()
    assert plc.run(20, STOP_BUTTON=False) == set()


def test_8_motors_with_start_buttons_of_their_own(style):
    plc = Program("Press Start 1 to run Motor 1. After 5 seconds, start Motor 2 only if Sensor 1 is not active. Press Start 2 to run Motor 3. "
                  "After 3 seconds, start Motor 4 only if Sensor 2 is not active. Press Stop to stop everything.", style)
    plc.press("START_BUTTON_1")
    assert plc.run(10) == {"MOTOR_1", "MOTOR_2"}, "Start 1 must not start the other sequence"
    plc.press("START_BUTTON_2")
    assert plc.run(4, SENSOR_1=True) == {"MOTOR_1", "MOTOR_3", "MOTOR_4"}
    assert plc.run(0, STOP_BUTTON=True) == set()
    assert plc.run(20, STOP_BUTTON=False, SENSOR_1=False) == set()
    plc.press("START_BUTTON_2")
    assert plc.run(10) == {"MOTOR_3", "MOTOR_4"}


# Each of these is a parallel branch that goes round the Start command.
BYPASS = {
    "the timer, beside the step": ("SEQ1_STEP2", TimerDone(id="TMR1")),
    "the sensor, beside the step": ("SEQ1_STEP2", Not(arg=Device(id="SENSOR_1"))),
    "the sensor, beside the motor": ("MOTOR_2", Not(arg=Device(id="SENSOR_1"))),
    "the sensor, beside the sequence": ("SEQ1_RUN", Not(arg=Device(id="SENSOR_1"))),
    "the first step without its bit": ("SEQ1_STEP2", StepActive(id="SEQ1_STEP1")),
}


@pytest.mark.parametrize("target, branch", BYPASS.values(), ids=BYPASS)
def test_9_a_parallel_branch_round_start_is_refused(target, branch):
    ir = ProgramIR.model_validate(process_text(TASK)["ir"])
    plans = validate_ir(ir).sequences.plans
    equations = build_equations(ir, (), plans)
    assert not check_equations(ir, equations, plans).failures
    found, = [e for e in equations if e.target == target]
    damaged = [e.model_copy(update={"start": any_of([e.start, branch])}) if e is found else e for e in equations]
    assert "MOTOR_2" in check_equations(ir, damaged, plans).failures


@pytest.mark.parametrize("text, start", [
    ("Motor 1 runs while Sensor 1 is active. When Motor 1 stops, start Motor 2.", "SENSOR_1"),
    ("Motor 1 runs while Sensor 2 is active. 5 seconds after Motor 1 stops, start Motor 2 only if Sensor 1 is not active.", "SENSOR_2")])
def test_9_follow_on_that_would_not_need_the_first_step_is_refused(text, start):
    """Motor 1 is off before it has ever run as well, so a rung cannot tell that it has stopped."""
    result = process_text(text)
    assert "MOTOR_2" not in {o["name"] for r in result["program"]["rungs"] for o in r["outputs"]}
    assert f"it could switch on although {start} has never been true" in messages(result, "error")


@pytest.mark.parametrize("text", ALL)
def test_9_no_branch_of_any_rung_goes_round_start(text, style):
    """Reads the finished rungs, not the equations: with everything off except the inputs, no path may reach an output."""
    result = process_text(text, style)
    rungs = result["program"]["rungs"]
    names = {n for r in rungs for n in contacts(r["network"])}
    inputs = sorted(d["id"] for d in result["ir"]["devices"] if d["role"] == "INPUT" and d["id"] != "START_BUTTON")
    for states in product((False, True), repeat=len(inputs)):
        on = {**dict.fromkeys(names, False), **dict(zip(inputs, states))}
        for _ in range(4):  # what comes on in one scan may close a contact in the next one; every timer is over at once
            for r in rungs:
                if r["outputs"][0]["coil"] != "RESET" and conducts(r["network"], on):
                    on[r["outputs"][0]["name"]] = True
        assert not {n for n in on if on[n]} & {o["name"] for o in result["program"]["all_outputs"]}, states


def contacts(network: dict) -> list[str]:
    if network["kind"] == "CONTACT":
        return [network["name"]]
    return [n for part in network.get("items", network.get("branches")) for n in contacts(part)]


@pytest.mark.parametrize("text", ALL)
def test_10_a_timer_of_the_run_before_does_not_count(text, style):
    plc = Program(text, style)
    plc.press("START_BUTTON")
    plc.run(4.7)
    plc.press("STOP_BUTTON")
    plc.press("START_BUTTON")
    assert not seen(plc, 4.7)
    assert "MOTOR_2" in plc.run(0.5)


@pytest.mark.parametrize("text", ALL)
def test_10_a_finished_delay_that_waited_for_the_sensor_ends_with_stop(text, style):
    plc = Program(text, style)
    plc.run(SENSOR_1=True)
    plc.press("START_BUTTON")
    plc.run(10)  # the 5 seconds are over, only the sensor is in the way
    plc.press("STOP_BUTTON")
    assert not seen(plc, 12, SENSOR_1=False)
    plc.press("START_BUTTON")
    assert not seen(plc, 4.7)
    assert "MOTOR_2" in plc.run(0.5)


# ── The same rule for any signals, devices and programs ──

@pytest.mark.parametrize("text", ALL)
def test_any_operation_respects_start_stop_delay_and_sensor(text, style):
    rng, plc = random.Random(5), Program(text, style)
    since = None  # seconds since Start; None: not started
    on = dict.fromkeys(("START_BUTTON", "STOP_BUTTON", "SENSOR_1"), False)
    started = 0
    for _ in range(700):
        name = rng.choice(["START_BUTTON", "SENSOR_1", "SENSOR_1", *["STOP_BUTTON"] * (rng.random() < 0.5)])
        pressed = name == "START_BUTTON" and not on[name]
        on[name] = not on[name]
        if on["STOP_BUTTON"]:
            since = None
        elif pressed and since is None:
            since = 0.0
        for dt in rng.choice([[0.01], [0.01] * 3, [0.5] * 4]):
            now = plc.scan(dt, **on)[1]
            since = since + dt if since is not None else None
            if "MOTOR_2" in now:
                started += 1
                assert since is not None, "on without Start"
                assert since >= 4.9, "on before the delay was over"
                assert text in AT_START or not on["SENSOR_1"], "on although the sensor forbids it"
        if on["STOP_BUTTON"]:
            on["STOP_BUTTON"] = rng.random() < 0.3
    assert started, "the random run must reach Motor 2"


@pytest.mark.parametrize("text", [TASK, AT_START[0]])
def test_power_failure_needs_a_new_start(text, style):
    plc = running(text, style)
    plc.power_cycle()
    assert not seen(plc, 12)


OTHERS = [
    ("Press Start to run the conveyor. After 3 seconds, turn on the pump only if Sensor 2 is active. Press Stop to stop everything.",
     "PUMP", 3, "SENSOR_2", True),
    ("When Start is pressed, start the fan. If Sensor 3 is not active, open the valve after 10 seconds. When Stop is pressed, stop "
     "everything.", "SOLENOID", 10, "SENSOR_3", False),
    ("Press Start to run Motor 1. When Sensor 1 turns off, start Motor 2 after 5 seconds. Press Stop to stop everything.",
     "MOTOR_2", 5, "SENSOR_1", False),
]


@pytest.mark.parametrize("text, output, delay, sensor, state", OTHERS)
def test_other_outputs_and_sensors(text, output, delay, sensor, state, style):
    plc = Program(text, style)
    for level in (state, not state, state):
        assert not seen(plc, delay + 2, output, **{sensor: level})
    plc.press("START_BUTTON")
    assert not seen(plc, delay - 0.2, output)
    assert output in plc.run(0.4)
    plc.press("STOP_BUTTON")
    assert not seen(plc, delay + 2, output)


def test_name_of_a_device_is_not_read_as_an_event(style):
    """"limit switch" contains "switch", but nothing switches: its state counts when the 5 seconds are over."""
    plc = Program("Press Start to run Motor 1. If the limit switch is not active, start Motor 2 after 5 seconds. Press Stop to stop "
                  "everything.", style)
    plc.press("START_BUTTON")
    plc.run(3)
    assert plc.run(10, LIMIT_SWITCH=True) == {"MOTOR_1"}
    assert plc.run(LIMIT_SWITCH=False) == {"MOTOR_1", "MOTOR_2"}


@pytest.mark.parametrize("text", [
    "When Start is pressed, start Motor 1 and then start Motor 2 only if Sensor 1 is not active. Press Stop to stop everything.",
    "Press Start to run Motor 1. Then start Motor 2 if Sensor 1 is not active. Press Stop to stop everything."])
def test_follow_on_without_a_delay(text, style):
    plc = Program(text, style)
    for active in (False, True, False):
        assert not seen(plc, 2, SENSOR_1=active)
    plc.run(SENSOR_1=True)
    plc.press("START_BUTTON")
    assert plc.run(3) == {"MOTOR_1"}
    assert plc.run(SENSOR_1=False) == {"MOTOR_1", "MOTOR_2"}
    plc.press("STOP_BUTTON")
    assert not seen(plc, 3)


def test_delayed_stop_waits_for_its_condition_too(style):
    plc = Program("Press Start to run Motor 1. After 5 seconds, stop Motor 1 if Sensor 1 is active. Press Stop to stop Motor 1.", style)
    plc.run(20, SENSOR_1=True)  # the sensor alone must not run the time down
    plc.press("START_BUTTON")
    assert plc.run(4.7) == {"MOTOR_1"}
    assert plc.run(0.5) == set()
    plc.run(SENSOR_1=False)
    plc.press("START_BUTTON")
    assert plc.run(20) == {"MOTOR_1"}
    assert plc.run(0.1, SENSOR_1=True) == set()


# ── What must not change, and what cannot be decided ──

@pytest.mark.parametrize("text", [
    "After 5 seconds, start Motor 2 only if Sensor 1 is not active.",
    "After 5 seconds, start Motor 2 if Sensor 1 is not active. Press Stop to stop Motor 2."])
def test_delay_that_counts_from_nothing_is_refused(text):
    result = process_text(text)
    assert "MOTOR_2" not in {o["name"] for r in result["program"]["rungs"] for o in r["outputs"]}
    assert "Nothing says what '5 seconds' counts from" in messages(result, "error")


@pytest.mark.parametrize("text, runs_on", [
    ("Motor 1 runs while Sensor 2 is active. After 5 seconds, start Motor 2 only if Sensor 1 is not active.", False),
    ("Motor 1 runs while Sensor 2 is active. If Sensor 1 is not active, start Motor 2 after 5 seconds.", True)])
def test_motor_that_follows_a_sensor_still_does(text, runs_on, style):
    """Sensor 2 is the start command here, and it has to last. "Only if" counts as long as Motor 2 runs, "if" when it is due."""
    plc = Program(text, style)
    assert plc.run(12) == set()
    assert plc.run(4.8, SENSOR_2=True) == {"MOTOR_1"}
    assert plc.run(0.4) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(SENSOR_1=True) == ({"MOTOR_1", "MOTOR_2"} if runs_on else {"MOTOR_1"})
    assert plc.run(SENSOR_2=False, SENSOR_1=False) == set()


def test_motor_that_follows_a_sensor_does_not_become_a_step(style):
    plc = Program("Run the fan while Sensor 2 is active. 5 seconds after the fan starts, start the pump only if Sensor 1 is not active and "
                  "stop the pump when Stop is pressed.", style)
    assert plc.run(6, SENSOR_2=True) == {"FAN", "PUMP"}
    assert plc.run(1, SENSOR_2=False) == set(), "the fan follows its sensor and the pump the fan; its stop does not store it"
    assert plc.run(6, SENSOR_2=True) == {"FAN", "PUMP"}
    assert plc.run(STOP_BUTTON=True) == {"FAN"}, "the stop was only given for the pump"
    assert plc.run(12, STOP_BUTTON=False) == {"FAN"}, "and the pump needs a new start of the fan"


def test_sensor_named_as_the_start_is_one(style):
    plc = Program("Press Start to run Motor 1. Independently, when Sensor 2 is active, start Motor 2 after 5 seconds. Press Stop to stop "
                  "everything.", style)
    assert not seen(plc, 12)
    assert plc.run(5.2, SENSOR_2=True) == {"MOTOR_2"}


def test_motor_without_any_start_is_reported():
    text = "Press Start to run Motor 1. {} Motor 2 only if Sensor 1 is not active. Press Stop to stop everything."
    assert "Does MOTOR_2 belong to the sequence that START_BUTTON begins" in messages(process_text(text.format("Start")), "error")
    assert "MOTOR_2 does not wait for START_BUTTON" in messages(process_text(text.format("Independently, start")), "warning")
    assert "does not wait for" not in messages(process_text(TASK), "warning")


@pytest.mark.parametrize("text", ["Start Motor 2 only if Sensor 1 is not active.", "Run Motor 2 unless Sensor 1 is active.",
                                  "Start Motor 2 provided that Sensor 1 is not active."])
def test_motor_that_waits_for_nothing_is_reported_without_a_start_button_as_well(text):
    assert "Nothing says what starts MOTOR_2" in messages(process_text(text), "warning")


@pytest.mark.parametrize("text", ["Start Motor 2 when Sensor 1 is not active.", "When Sensor 1 is active, start Motor 2.",
                                  "Start Motor 2 only if Sensor 1 is active.", "If Sensor 1 is active, run Motor 1, otherwise run Motor 2.",
                                  "When Sensor 2 is active, start Motor 1. After 5 seconds, start Motor 2 only if Sensor 1 is not active."])
def test_motor_that_is_started_by_a_sensor_is_not_reported(text):
    result = process_text(text)
    assert not messages(result, "error") and "Nothing says what starts" not in messages(result, "warning")


# ── What the condition of Motor 2 must not change ──

FOLLOWING = "Run Motor 1 while Sensor 2 is active. After 5 seconds, start Motor 2{}. {}"


@pytest.mark.parametrize("stop", ["Press Stop to stop everything.", "Press Stop to stop both motors.", "Press Stop to stop Motor 1."])
@pytest.mark.parametrize("condition", [" only if Sensor 1 is not active", " if Sensor 1 is not active", " unless Sensor 1 is active"])
def test_motor_1_follows_its_sensor_whatever_motor_2_waits_for(condition, stop, style):
    """Sensor 2 starts the sequence. After a stop that needs a new start: Sensor 2 has to go off and come again."""
    plain, plc = Program(FOLLOWING.format("", stop), style), Program(FOLLOWING.format(condition, stop), style)
    rng = random.Random(1)
    signals = {"SENSOR_1": False, "SENSOR_2": False, "STOP_BUTTON": False}
    stopped = False
    for _ in range(300):
        name = rng.choice(list(signals))
        signals[name] = not signals[name]
        on = plc.scan(0.5, **signals)[1]
        stopped = signals["SENSOR_2"] and (stopped or signals["STOP_BUTTON"])
        assert ("MOTOR_1" in on) == (signals["SENSOR_2"] and not stopped), signals
        same = plain.scan(0.5, SENSOR_2=signals["SENSOR_2"], STOP_BUTTON=signals["STOP_BUTTON"])[1]
        assert ("MOTOR_1" in same) == ("MOTOR_1" in on)


@pytest.mark.parametrize("condition", ["", " only if Sensor 1 is not active", " if Sensor 1 is not active"])
def test_sensor_that_stops_everything_is_not_ignored_during_the_delay(condition, style):
    """Sensor 5 is no step that has to come first. It stops everything whenever it comes, and nothing goes on afterwards."""
    plc = Program(f"Press Start to run Motor 1. After 5 seconds, start Motor 2{condition}. When Sensor 5 is active, stop both motors.", style)
    for moment in (0, 2, 4.9, 8):
        plc.press("START_BUTTON")
        assert "MOTOR_1" in plc.run(moment)
        assert plc.scan(0.05, SENSOR_5=True)[1].isdisjoint({"MOTOR_1", "MOTOR_2"})
        assert not seen(plc, 7) and not seen(plc, 7, SENSOR_5=False)


@pytest.mark.parametrize("condition", ["", " only if Sensor 1 is not active", " if Sensor 1 is not active"])
def test_sensor_that_stops_one_motor_during_the_delay_is_refused(condition):
    """This stop is a step, and the steps look at Sensor 5 only when its step has come. During the 5 seconds it would do nothing."""
    result = process_text(f"Press Start to run Motor 1. After 5 seconds, start Motor 2{condition}. When Sensor 5 is active, stop Motor 1.")
    assert "the timed step for MOTOR_2 and the signal from SENSOR_5 can come in either order" in messages(result, "error")
    assert not result["program"]["rungs"]


@pytest.mark.parametrize("start, begin", [("Press Start to run Motor 1", "START_BUTTON"), ("When Sensor 2 is active, start Motor 1", "SENSOR_2")])
@pytest.mark.parametrize("condition", ["only if Sensor 1 is not active", "if Sensor 1 is not active"])
def test_stop_in_every_scan_around_the_end_of_the_delay(start, begin, condition, style):
    """A Stop of one scan, up to 3 scans before and after Motor 2 is due, leaves nothing pending. A new start waits 5 seconds again."""
    text = f"{start}. After 5 seconds, start Motor 2 {condition}. Press Stop to stop everything."
    plc = Program(text, style)
    due = next(n for n in range(200) if "MOTOR_2" in plc.scan(0.05, **{begin: True})[1])
    assert 5 <= due * 0.05 <= 5.2
    for stop in range(due - 3, due + 4):
        plc = Program(text, style)
        for _ in range(stop):
            plc.scan(0.05, **{begin: True})
        assert plc.scan(0.05, **{begin: False}, STOP_BUTTON=True)[1].isdisjoint({"MOTOR_1", "MOTOR_2"})
        assert not seen(plc, 12, STOP_BUTTON=False)
        assert not seen(plc, 4.9, **{begin: True}) and seen(plc, 0.4)


@pytest.mark.parametrize("target, branch", [
    ("MOTOR_2", Not(arg=Device(id="SENSOR_1"))), ("SEQ1_START", Not(arg=Device(id="SENSOR_1"))), ("MOTOR_1", Not(arg=Device(id="SENSOR_1")))])
def test_9_a_branch_round_the_starting_sensor_is_refused(target, branch):
    """The validators know a sensor as the initiating event: the program passes, and a branch round the sensor is found."""
    ir = ProgramIR.model_validate(process_text(TASK.replace("Press Start to run", "When Sensor 2 is active, start"))["ir"])
    plans = validate_ir(ir).sequences.plans
    equations = build_equations(ir, (), plans)
    assert target in {e.target for e in equations}
    assert not check_equations(ir, equations, plans).failures
    damaged = [e.model_copy(update={"start": any_of([e.start, branch])}) if e.target == target else e for e in equations]
    assert "MOTOR_2" in check_equations(ir, damaged, plans).failures
