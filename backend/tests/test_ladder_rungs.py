"""Ladder rung tests: every drawing must show what its Boolean equation says, and a wrong one must not get through.

`ladder_reader` reads the equations, the rungs, the drawing and the SVG independently of the code under test.
"""

import json
import pathlib
import random
import re
import shutil
import subprocess
from itertools import product

import pytest

from plc import pipeline
from plc.boolean_validator import check_equations
from plc.expressions import And, Device, Not, Or, equivalent, from_paths, paths
from plc.ir import Coil, CoilType, ComponentType, Contact, ContactType, LadderProgram, LatchStyle, Parallel, Series, TimerType
from plc.ir_validator import validate_ir
from plc.ladder_generator import generate_diagram, time_literal
from plc.ladder_validator import _seconds, check_diagram, check_ladder, check_rungs
from plc.logic_engine import draw_rungs
from plc.pipeline import process_text
from plc.program_ir import ProgramIR
from evaluate_boolean import load
from evaluate_sequences import load as load_sequences
from ladder_reader import Program, from_drawing, from_equations, from_rungs, from_svg, notation
from test_ir import messages

STYLES = [s.value for s in LatchStyle]
SCENARIO = (
    "Press Start to activate Motor 1. After 5 seconds, activate Motor 2 while keeping Motor 1 running. When Sensor 1 "
    "detects an object, turn OFF Motor 2 but keep Motor 1 running until Stop is pressed. Pressing Stop must immediately "
    "turn OFF both motors and reset the timer.")
START_STOP = "Start the motor when Start is pressed and keep it running until Stop is pressed."
LATCHED = "Start Motor 1 when Start is pressed or Sensor 1 is active and keep it running until Stop is pressed."
TWO_BUTTONS = "Start Motor 1 when Start is pressed or the push button is pressed and keep it running until Stop is pressed."
DELAYED = "Start the motor 5 seconds after Start is pressed. Reset the timer when Stop is pressed."
COUNTED = "Count 3 pieces with Sensor 1 then turn on the lamp. Reset the counter when Reset is pressed or Sensor 2 is active."
SEQUENCE = (
    "Press Start to run the conveyor. When Sensor 1 detects a part, stop the conveyor and activate the cylinder. After 2 "
    "seconds, release the cylinder and start the pump. After 3 seconds, stop the pump. Press Stop to stop everything.")


def rungs_of(result: dict) -> dict[str, str]:
    return {r["outputs"][0]["name"]: notation(r["network"]) for r in result["program"]["rungs"]}


def outputs_on_rungs(result: dict) -> list[str]:
    return [r["outputs"][0]["name"] for r in result["program"]["rungs"]]


# ── The rungs themselves: `A [B | /C D]` is A in series with B parallel to /C and D ──

RUNGS = {
    "1 start/stop": (START_STOP, {"MOTOR": "/STOP_BUTTON [START_BUTTON | MOTOR]"}),
    "2 two independent motors": (
        "Start Motor 1 when Start is pressed and keep it running until Stop is pressed. "
        "Independently, start Motor 2 when Sensor 1 is active and keep it running until Sensor 2 is active.",
        {"MOTOR_1": "/STOP_BUTTON [START_BUTTON | MOTOR_1]", "MOTOR_2": "/SENSOR_2 [SENSOR_1 | MOTOR_2]"}),
    "3 series": (
        "Start Motor 1 when Start is pressed and Sensor 1 is active and the safety door is closed.",
        {"MOTOR_1": "START_BUTTON SENSOR_1 SAFETY_DOOR"}),
    "4 parallel": (
        "Turn on the fan when Sensor 1 is active or Sensor 2 is active or Sensor 3 is active.",
        {"FAN": "[SENSOR_1 | SENSOR_2 | SENSOR_3]"}),
    "5 a series branch beside a contact": (
        "Start Motor 1 when (Start is pressed and Sensor 1 is active) or Sensor 2 is active.",
        {"MOTOR_1": "[START_BUTTON SENSOR_1 | SENSOR_2]"}),
    "5 brackets in series": (
        "Turn on the fan when (Sensor 1 or Sensor 2 is active) and (Sensor 3 or Sensor 4 is active) and "
        "(Sensor 5 or Sensor 6 is active).",
        {"FAN": "[SENSOR_1 | SENSOR_2] [SENSOR_3 | SENSOR_4] [SENSOR_5 | SENSOR_6]"}),
    "5 brackets in brackets": (
        "Turn on the fan when Sensor 1 is active and (Sensor 2 is active or (Sensor 3 is active and "
        "(Sensor 4 is not active or Sensor 5 is active))).",
        {"FAN": "SENSOR_1 [SENSOR_2 | SENSOR_3 [/SENSOR_4 | SENSOR_5]]"}),
    "5 brackets in the first branch": (
        "Turn on the fan when (Sensor 1 is active and (Sensor 2 or Sensor 3 is active)) or Sensor 4 is active.",
        {"FAN": "[SENSOR_1 [SENSOR_2 | SENSOR_3] | SENSOR_4]"}),
    "6 a closed contact asked for twice": (
        "Start Motor 1 when Sensor 2 is active and Sensor 1 is not active. Stop Motor 1 when Sensor 1 is active.",
        {"MOTOR_1": "/SENSOR_1 SENSOR_2"}),
    "6 open and closed contacts": (
        "Start Motor 1 when Start is pressed and Sensor 1 is not active.",
        {"MOTOR_1": "START_BUTTON /SENSOR_1"}),
    "6 one signal both ways": (
        "Turn on the fan when exactly one of Sensor 1 and Sensor 2 is active.",
        {"FAN": "[SENSOR_1 /SENSOR_2 | /SENSOR_1 SENSOR_2]"}),
    "7 rising edge with latch": (
        "Start the pump on the rising edge of Sensor 1 and keep it running until Stop is pressed.",
        {"PUMP": "/STOP_BUTTON [SENSOR_1 SENSOR_1_WAS_OFF | PUMP]", "SENSOR_1_WAS_OFF": "/SENSOR_1"}),
    "11 every stop in series": (
        "Start Motor 1 when Start is pressed or Sensor 1 is active and keep it running until Stop is pressed or the "
        "emergency stop is pressed.",
        {"MOTOR_1_LOCK": "SENSOR_1 /START_BUTTON [STOP_BUTTON | EMERGENCY_STOP | MOTOR_1_LOCK]",
         "MOTOR_1": "/STOP_BUTTON /EMERGENCY_STOP /MOTOR_1_LOCK [START_BUTTON | SENSOR_1 | MOTOR_1]"}),
    "11 a stop that needs two signals": (
        "Start Motor 1 when Start is pressed and keep it running. Stop Motor 1 when Sensor 1 and Sensor 2 are active. "
        "Stop Motor 1 when Sensor 3 and Sensor 4 are active.",
        {"MOTOR_1": "[/SENSOR_1 | /SENSOR_2] [/SENSOR_3 | /SENSOR_4] [START_BUTTON | MOTOR_1]"}),
}


@pytest.mark.parametrize("text, expected", RUNGS.values(), ids=RUNGS)
def test_contacts_and_branches(text, expected):
    result = process_text(text)
    assert rungs_of(result) == expected
    assert [r["id"] for r in result["program"]["rungs"]] == [f"R{i + 1}" for i in range(len(expected))]


def test_rung_carries_its_origin():
    rung, = process_text(START_STOP)["program"]["rungs"]
    assert rung["expression"] == "MOTOR = (START_BUTTON OR MOTOR) AND NOT STOP_BUTTON"
    assert [i["text"] for i in rung["instructions"]] == [START_STOP.lower().rstrip(".")]
    assert "Start/Stop control for MOTOR" in rung["description"]
    contacts = {c["name"]: (c["type"].value, c["address"]) for c in rung["network"]["items"][1]["branches"]}
    assert contacts == {"START_BUTTON": ("DIGITAL_INPUT", "I0"), "MOTOR": ("DIGITAL_OUTPUT", "Q0")}
    assert rung["network"]["items"][0]["address"] == "I1"


def test_brackets_come_back_exactly_as_written():
    """A condition travels as an OR of ANDs. If no signal is used twice, no bracket may get lost on the way."""
    def condition(names, op):
        if len(names) == 1:
            return Device(id=names[0]) if random_.random() < 0.7 else Not(arg=Device(id=names[0]))
        cuts = sorted(random_.sample(range(1, len(names)), random_.randint(1, len(names) - 1)))
        return op(args=tuple(condition(names[a:b], Or if op is And else And)
                             for a, b in zip([0, *cuts], [*cuts, len(names)])))

    def shape(e):
        return frozenset(map(shape, e.args)) if hasattr(e, "args") else repr(e)

    random_ = random.Random(7)
    for _ in range(400):
        e = condition([f"S{i}" for i in range(random_.randint(2, 7))], random_.choice([And, Or]))
        again = from_paths(paths(e))
        assert equivalent(again, e)
        if "EQUAL" not in repr(again):  # (A AND B) OR (NOT A AND NOT B) is written as A = B
            assert shape(again) == shape(e)


# ── Coils ──

def test_two_motors_keep_their_own_coil():
    result = process_text(RUNGS["2 two independent motors"][0])
    coils = [r["outputs"][0] for r in result["program"]["rungs"]]
    assert [(c["name"], c["address"], c["type"].value, c["coil"].value) for c in coils] == [
        ("MOTOR_1", "Q0", "DIGITAL_OUTPUT", "NORMAL"), ("MOTOR_2", "Q1", "DIGITAL_OUTPUT", "NORMAL")]


def test_memory_bits_are_not_physical_outputs():
    result = process_text(SCENARIO)
    outputs = {"MOTOR_1", "MOTOR_2"}
    for rung in result["program"]["rungs"]:
        coil, = rung["outputs"]
        assert (coil["type"].value, coil["address"][0]) == (
            ("DIGITAL_OUTPUT", "Q") if coil["name"] in outputs else ("MEMORY", "M"))
    assert {o["name"] for o in result["program"]["all_outputs"]} == outputs


def test_set_and_reset_coils():
    result = process_text(LATCHED, "SET_RESET")
    assert [(r["outputs"][0]["coil"].value, r["outputs"][0]["name"], notation(r["network"]), r["expression"])
            for r in result["program"]["rungs"]] == [
        ("SET", "MOTOR_1_LOCK", "STOP_BUTTON", "SET MOTOR_1_LOCK WHEN STOP_BUTTON"),
        ("RESET", "MOTOR_1_LOCK", "[/SENSOR_1 | START_BUTTON]", "RESET MOTOR_1_LOCK WHEN NOT SENSOR_1 OR START_BUTTON"),
        ("SET", "MOTOR_1", "[START_BUTTON | SENSOR_1]", "SET MOTOR_1 WHEN START_BUTTON OR SENSOR_1"),
        ("RESET", "MOTOR_1", "[STOP_BUTTON | MOTOR_1_LOCK]", "RESET MOTOR_1 WHEN STOP_BUTTON OR MOTOR_1_LOCK")]
    assert "controlled by both" not in messages(result, "warning")


@pytest.mark.parametrize("style", STYLES)
def test_latch_holds_and_stop_wins(style):
    plc = Program(LATCHED, style)
    assert plc.run() == set()
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert plc.run(3) == {"MOTOR_1"}
    assert plc.press("STOP_BUTTON") == set()
    assert plc.run(SENSOR_1=True) == {"MOTOR_1"}
    assert plc.run(STOP_BUTTON=True) == set(), "Stop has to win over a start signal that is still there"


# ── Timers and counters ──

BLOCKS = {
    "on-delay": (DELAYED, "MOTOR", ("TON", 5.0, "TMR1", "T0"), "RUN_SEQ", None),
    "off-delay": ("Turn on the fan with an off-delay of 90 seconds when Sensor 1 is active.",
                  "FAN", ("TOF", 90.0, "TMR1", "T0"), "SENSOR_1", None),
    "off-delay after a sensor": ("Turn off the fan 10 seconds after Sensor 1 becomes inactive.",
                                 "FAN", ("TOF", 10.0, "TMR1", "T0"), "SENSOR_1", None),
    "pulse": ("Turn on the alarm with a 500 ms pulse when Sensor 1 is active.",
              "ALARM", ("TP", 0.5, "TMR1", "T0"), "SENSOR_1", None),
    "counter": (COUNTED, "INDICATOR_LAMP", ("CTU", 3, "CTR1", "C0"), "SENSOR_1", "[RESET_BUTTON | SENSOR_2]"),
}


@pytest.mark.parametrize("text, coil, block, network, reset", BLOCKS.values(), ids=BLOCKS)
def test_timer_and_counter_blocks(text, coil, block, network, reset):
    result = process_text(text)
    rung = next(r for r in result["program"]["rungs"] if r["outputs"][0]["name"] == coil)
    config = rung["logic"]["timer"] or rung["logic"]["counter"]
    assert (config["type"].value, config["preset"], config["id"], config["name"]) == block
    assert notation(rung["network"]) == network
    assert (notation(config["reset"]) if config.get("reset") else None) == reset

    drawn, = [e for e in result["diagram"]["elements"] if e["type"] in ("timer", "counter")]
    pins = {p["name"]: p["value"] or p["wired"] for p in drawn["pins"]}
    assert pins == ({"IN": True, "PT": time_literal(block[1]), "Q": True, "ET": False} if rung["logic"]["timer"]
                    else {"CU": True, "R": True, "PV": "3", "Q": True, "CV": False})


@pytest.mark.parametrize("seconds, text", [
    (5, "T#5s"), (0.5, "T#500ms"), (1.5, "T#1s500ms"), (90, "T#1m30s"), (300, "T#5m"), (7200, "T#2h"), (90061, "T#1d1h1m1s")])
def test_times_are_iec_literals(seconds, text):
    assert time_literal(seconds) == text
    assert _seconds(text) == seconds


def test_off_delay_and_pulse_run_on_after_their_input():
    fan = Program(BLOCKS["off-delay after a sensor"][0])
    assert fan.run(20, SENSOR_1=True) == {"FAN"}
    assert fan.run(9, SENSOR_1=False) == {"FAN"}
    assert fan.run(1.2) == set()
    alarm = Program(BLOCKS["pulse"][0])
    assert alarm.run(0.3, SENSOR_1=True) == {"ALARM"}
    assert alarm.run(0.3) == set(), "a pulse ends although its input stays on"


def test_counter_counts_edges_until_it_is_reset():
    plc = Program(COUNTED)
    for expected in (set(), set(), {"INDICATOR_LAMP"}, {"INDICATOR_LAMP"}):
        plc.run(1, SENSOR_1=True)
        assert plc.run(SENSOR_1=False) == expected
    assert plc.press("RESET_BUTTON") == set()
    assert plc.press("SENSOR_1") == plc.press("SENSOR_1") == set(), "the count has to start again from zero"
    assert plc.press("SENSOR_1") == {"INDICATOR_LAMP"}


def test_timer_reset_starts_the_delay_again():
    plc = Program(DELAYED)
    plc.press("START_BUTTON")
    assert plc.run(4) == set()
    plc.press("STOP_BUTTON")
    assert plc.run(10) == set()
    plc.press("START_BUTTON")
    assert plc.run(4) == set()
    assert plc.run(1.2) == {"MOTOR"}


def test_counter_without_reset_is_reported():
    assert "never reset" in messages(process_text("Count 10 pieces with Sensor 1 then turn on the lamp."), "warning")
    assert "never reset" not in messages(process_text(COUNTED), "warning")


def test_counter_without_the_reset_that_was_asked_for_is_refused():
    ir, (lamp,), _ = ladder(COUNTED)
    assert check_equations(ir, [lamp], []).failures == {}
    lamp = lamp.model_copy(update={"counter": lamp.counter.model_copy(update={"reset": Device(id="SENSOR_2")})})
    assert "does not set its counter back" in check_equations(ir, [lamp], []).failures["INDICATOR_LAMP"][0]


def test_pulse_can_outlast_its_input():
    plc = Program("Turn on the alarm with a 2 second pulse when Sensor 1 is active. Turn on the fan when the alarm is on and "
                  "Sensor 1 is not active.")
    assert plc.run(1, SENSOR_1=True) == {"ALARM"}
    assert plc.run(0.5, SENSOR_1=False) == {"ALARM", "FAN"}
    assert plc.run(0.6) == set()


def test_counter_output_can_be_used_by_another_rung():
    """The lamp stays on after the last piece, so waiting for the sensor to clear is no contradiction."""
    plc = Program("Count 2 pieces with Sensor 1 then turn on the lamp. Turn on the fan when the lamp is on and Sensor 1 is "
                  "not active.")
    plc.press("SENSOR_1")
    assert plc.run(SENSOR_1=True) == {"INDICATOR_LAMP"}
    assert plc.run(SENSOR_1=False) == {"INDICATOR_LAMP", "FAN"}


REFUSED = {
    "up/down counter": ("Count up with Sensor 1 and count down with Sensor 2. Turn on the lamp when the count reaches 10.",
                        {"INDICATOR_LAMP"}, "needs an up/down counter (CTUD)"),
    "counter reset without a condition": ("Count 5 pieces with Sensor 1 then turn on the lamp. Reset the counter.",
                                          {"INDICATOR_LAMP"}, "counter reset does not say when"),
    "two late stops": (
        "Start the fan when Start is pressed and keep it running. Stop the fan 5 seconds after Sensor 1 is active. "
        "Stop the fan 9 seconds after Sensor 2 is active.",
        {"FAN"}, "more than one delayed stop"),
    "reset during an off-delay": (
        "Turn on the fan with an off-delay of 5 seconds when Sensor 1 is active. Reset the timer when Stop is pressed.",
        {"FAN"}, "TOF timer keeps its output on"),
}


@pytest.mark.parametrize("text, withheld, reason", REFUSED.values(), ids=REFUSED)
def test_what_a_block_cannot_do_is_refused(text, withheld, reason):
    result = process_text(text)
    assert set(result["ir_validation"]["withheld"]) == withheld
    assert result["program"]["rungs"] == [] and reason in messages(result, "error")


# ── Behaviour of equations, rungs and drawing, side by side ──

@pytest.mark.parametrize("style", STYLES)
def test_scenario(style):
    plc = Program(SCENARIO, style)
    assert plc.run() == set()
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert plc.run(4.8) == {"MOTOR_1"}
    assert plc.run(0.4) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(30) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(SENSOR_1=True) == {"MOTOR_1"}
    assert plc.run(30, SENSOR_1=False) == {"MOTOR_1"}, "Motor 2 must not come back after the object has left"
    assert plc.press("STOP_BUTTON") == set()
    assert plc.run(30) == set()

    # Stop during the delay: the timer starts again from zero, and only after a new Start.
    plc.press("START_BUTTON")
    assert plc.run(4) == {"MOTOR_1"}
    assert plc.press("STOP_BUTTON") == set()
    assert plc.run(30) == set()
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert plc.run(4) == {"MOTOR_1"}
    assert plc.run(1.2) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(10, STOP_BUTTON=True, START_BUTTON=True) == set(), "Stop has to win over Start"


def test_scenario_rungs():
    rungs = rungs_of(process_text(SCENARIO))
    assert rungs["SEQ1_RUN"] == "/STOP_BUTTON [SEQ1_START | SEQ1_RUN]"
    assert rungs["SEQ1_STEP1_TIME"] == "SEQ1_STEP1 MOTOR_1"
    assert rungs["SEQ1_STEP2"] == "SEQ1_RUN /SEQ1_STEP3 [SEQ1_STEP1 SEQ1_STEP1_TIME | SEQ1_STEP2]"
    assert (rungs["MOTOR_1"], rungs["MOTOR_2"]) == ("SEQ1_RUN", "SEQ1_STEP2 /SENSOR_1")


def test_scenario_tables_use_the_names_on_the_rungs():
    result = process_text(SCENARIO)
    timer, = result["timers_counters"]
    assert timer["outputs"] == ["MOTOR_2"], "a later Start switches Motor 1 on again, not the timer"
    memory = {m["id"]: m["set_when"] for m in result["memory"]["elements"]}
    assert memory["SEQ1_STEP2"] == "SEQ1_STEP1 AND SEQ1_STEP1_TIME"
    assert memory["SEQ1_STEP1_TIME"] == "TMR1.DONE"


def test_what_the_sequence_switches_itself_is_no_signal_that_is_already_there():
    rungs = rungs_of(process_text("Press Start to run Motor 1. After 5 seconds, start Motor 2. When Motor 2 starts, stop Motor 1. "
                                  "Press Stop to stop both motors."))
    assert rungs["MOTOR_1"] == "[SEQ1_STEP1 | SEQ1_STEP2]"


# A device that starts after a delay, and the signal that stops it: how the signal is given and cleared, and what keeps running.
STOPPED_BY = {
    "a sensor": (SCENARIO, {"SENSOR_1": True}, {"SENSOR_1": False}, "MOTOR_2", {"MOTOR_1"}),
    "other devices and words": (
        "Press Start to turn on the fan. After 4 seconds, switch on the pump. When the level sensor is high, switch off the "
        "pump. Press Stop to stop everything.", {"LEVEL_HIGH": True}, {"LEVEL_HIGH": False}, "PUMP", {"FAN"}),
    "a sensor that goes off": (
        "Press Start to run Motor 1. After 5 seconds, start Motor 2. When Sensor 1 is not active, stop Motor 2. Press Stop to "
        "stop everything.", {"SENSOR_1": False}, {"SENSOR_1": True}, "MOTOR_2", {"MOTOR_1"}),
    "either of two sensors": (
        "Press Start to run Motor 1. After 5 seconds, start Motor 2. When Sensor 1 or Sensor 2 is active, stop Motor 2. Press "
        "Stop to stop everything.", {"SENSOR_2": True}, {"SENSOR_2": False}, "MOTOR_2", {"MOTOR_1"}),
    "a sensor while another motor runs": (
        "Press Start to run Motor 1. After 5 seconds, start Motor 2. Stop Motor 2 when Sensor 1 is active and Motor 1 is "
        "running. Press Stop to stop everything.", {"SENSOR_1": True}, {"SENSOR_1": False}, "MOTOR_2", {"MOTOR_1"}),
    "a sensor that has been on for some time": (
        "Press Start to run Motor 1. After 5 seconds, start Motor 2. After Sensor 1 has been active for 2 seconds, stop Motor 2. "
        "Press Stop to stop everything.", {"SENSOR_1": True}, {"SENSOR_1": False}, "MOTOR_2", {"MOTOR_1"}),
}


def on_in_any_scan(plc: Program, seconds: float, **signals: bool) -> set[str]:
    """The outputs that are on after at least one scan of 10 ms. A pulse of a single scan counts."""
    seen = set()
    for _ in range(round(seconds * 100)):
        seen |= plc.scan(0.01, **signals)[1] & plc.outputs
    return seen


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("case", STOPPED_BY)
def test_stop_signal_that_is_already_there_keeps_the_device_off(case, style):
    text, given, cleared, device, others = STOPPED_BY[case]
    plc = Program(text, style)
    plc.run(**cleared)
    plc.press("START_BUTTON")
    assert plc.run(1) == others
    assert on_in_any_scan(plc, 9, **given) == others, f"{device} must not switch on, not even for one scan"
    assert on_in_any_scan(plc, 9, **cleared) == others, f"{device} must not come on later by itself"
    assert plc.run(STOP_BUTTON=True) == set()
    assert on_in_any_scan(plc, 9, STOP_BUTTON=False) == set()


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("case", STOPPED_BY)
def test_stop_signal_that_comes_later_switches_the_device_off(case, style):
    text, given, cleared, device, others = STOPPED_BY[case]
    plc = Program(text, style)
    plc.run(**cleared)
    plc.press("START_BUTTON")
    assert plc.run(8) == others | {device}
    assert plc.run(2.5, **given) == others
    assert on_in_any_scan(plc, 9, **cleared) == others
    assert plc.run(STOP_BUTTON=True) == set()


@pytest.mark.parametrize("style", STYLES)
def test_what_starts_with_the_stop_signal_still_starts(style):
    plc = Program(SEQUENCE, style)
    plc.run(SENSOR_1=True)
    assert "CONVEYOR" not in on_in_any_scan(plc, 0.1, START_BUTTON=True), "the part is already there"
    assert plc.run(1) == {"CYLINDER"}
    plc = Program("Press Start to run Motor 1 for 3 seconds. Then run Motor 2 until Sensor 1 is active. Then run Motor 3 for 4 "
                  "seconds. Press Stop to stop everything.", style)
    plc.run(SENSOR_1=True)
    plc.press("START_BUTTON")
    assert on_in_any_scan(plc, 6) == {"MOTOR_1", "MOTOR_3"}, "Motor 2 has nothing to do, Motor 3 follows at once"


@pytest.mark.parametrize("style", STYLES)
def test_only_a_state_can_be_there_already(style):
    """An edge or a count needs something to happen while the device runs. A sensor that is simply on does not stop it."""
    text = "Press Start to run Motor 1. After 5 seconds, start Motor 2. {} stop Motor 2. Press Stop to stop everything."
    for stop, events in (("On the rising edge of Sensor 1,", 1), ("When 2 boxes are counted by Sensor 1,", 2)):
        plc = Program(text.format(stop), style)
        plc.run(SENSOR_1=True)
        plc.press("START_BUTTON")
        assert plc.run(8) == {"MOTOR_1", "MOTOR_2"}, stop
        for _ in range(events):
            plc.run(0.2, SENSOR_1=False)
            plc.run(0.2, SENSOR_1=True)
        assert plc.run(1) == {"MOTOR_1"}, stop


@pytest.mark.parametrize("style", STYLES)
def test_stop_resets_the_timer_and_a_new_start_begins_again(style):
    """Stop in every phase: during the delay, with both motors on, and after the sensor has stopped Motor 2."""
    plc = Program(SCENARIO, style)
    for phase in (("wait", 3), ("both", 6), ("stopped by the sensor", 6)):
        plc.press("START_BUTTON")
        plc.run(phase[1])
        if phase[0].startswith("stopped"):
            assert plc.press("SENSOR_1") == {"MOTOR_1"}
        assert not plc.scan(0.01, STOP_BUTTON=True)[1] & plc.outputs, phase
        plc.scan(0.01)
        assert plc.pins("TMR1")["ET"] == 0 and not plc.pins("TMR1")["Q"], phase
        assert plc.run(9, STOP_BUTTON=False) == set()
        assert plc.press("START_BUTTON") == {"MOTOR_1"}
        assert plc.run(4.7) == {"MOTOR_1"}, "the whole 5 s count again"
        assert plc.run(0.6) == {"MOTOR_1", "MOTOR_2"}
        plc.press("STOP_BUTTON")


@pytest.mark.parametrize("style", STYLES)
def test_sequence_with_several_steps(style):
    plc = Program(SEQUENCE, style)
    assert plc.press("START_BUTTON") == {"CONVEYOR"}
    assert plc.run(SENSOR_1=True) == {"CYLINDER"}
    assert plc.run(1.8, SENSOR_1=False) == {"CYLINDER"}
    assert plc.run(0.4) == {"PUMP"}
    assert plc.run(2.6) == {"PUMP"}
    assert plc.run(0.6) == set()
    for seconds in (0, 1, 3):  # Stop in every step
        plc.press("STOP_BUTTON")
        plc.press("START_BUTTON")
        plc.press("SENSOR_1") if seconds else None
        assert plc.run(seconds) != set()
        assert plc.run(STOP_BUTTON=True) == set()
        assert plc.run(10, STOP_BUTTON=False) == set()


SENTENCES = [text for text, _ in load() + load_sequences()] + [t for t, _ in RUNGS.values()] + [
    t for t, *_ in BLOCKS.values()] + [SCENARIO, SEQUENCE, LATCHED]


@pytest.fixture(scope="module", params=STYLES)
def results(request):
    return {text: process_text(text, request.param) for text in SENTENCES}


def rows(names: set[str]):
    """Every combination of up to nine signals; a random choice of 512 when there are more."""
    names = sorted(names)
    if len(names) <= 9:
        return [dict(zip(names, bits)) for bits in product((False, True), repeat=len(names))]
    random_ = random.Random(len(names))
    return [{n: random_.random() < 0.5 for n in names} for _ in range(512)]


def signals_of(network: dict) -> set[str]:
    return set(re.findall(r"\w+", notation(network)))


def test_drawing_conducts_exactly_when_its_equation_is_true(results):
    compared = 0
    for text, result in results.items():
        assert "fault in the ladder generator" not in str(result["program"]["issues"]), text
        equations = {e.coil: e for e in from_equations(result)}
        rungs, drawn = from_rungs(result), from_drawing(result["diagram"])
        shown = [(r["outputs"][0]["name"], r["logic"]["counter"]) for r in result["program"]["rungs"]]
        assert [(d.coil, d.kind, d.block) for d in drawn] == [(r.coil, r.kind, r.block) for r in rungs], text
        assert [name for name, _ in dict.fromkeys((r.coil, None) for r in rungs)] == list(equations), text
        for i, (rung, drawing) in enumerate(zip(rungs, drawn)):
            equation = equations[rung.coil]
            assert rung.block == equation.block, text
            second = drawn[i + 1] if drawing.kind == "SET" and i + 1 < len(drawn) and drawn[i + 1].kind == "RESET" else None
            if drawing.kind == "RESET":
                continue  # compared together with its (S) coil
            network = result["program"]["rungs"][i]["network"]
            names = signals_of(network) | {rung.coil}
            names |= signals_of(result["program"]["rungs"][i + 1]["network"]) if second else set()
            names |= signals_of(shown[i][1]["reset"]) if shown[i][1] and shown[i][1]["reset"] else set()
            timers = {e["timer"]["id"] for e in result["logic"] if e["timer"]}
            for on in rows(names - timers):
                got = [f(on) for f in drawing.feeds]
                if drawing.kind == "SET":
                    got = [(got[0] or on[rung.coil]) and not (second and second.feeds[0](on))]
                assert got == [f(on) for f in equation.feeds], (text, result["program"]["rungs"][i]["expression"], on)
                compared += 1
    assert compared > 8000


def test_every_path_to_a_stopped_output_passes_the_stop(results):
    """STOP across parallel branches: with Stop pressed there is no way through any rung that it stops."""
    checked = 0
    for text, result in results.items():
        drawn = {}
        for rung in from_drawing(result["diagram"]):
            drawn.setdefault(rung.coil, []).append(rung)
        for e in result["logic"]:
            stops = [b["when"] for b in e["blocks"] if b["kind"] == "STOP"]
            if {"op": "DEVICE", "id": "STOP_BUTTON"} not in stops or not result["program"]["rungs"]:
                continue
            names = {n for r in result["program"]["rungs"] if r["outputs"][0]["name"] == e["target"]
                     for n in signals_of(r["network"])} | {e["target"]}
            for on in rows(names - {"STOP_BUTTON"}):
                on["STOP_BUTTON"] = True
                last = drawn[e["target"]][-1]
                assert last.feeds[0](on) == (last.kind == "RESET"), (text, e["text"], on)
                checked += 1
    assert checked > 500


def test_no_rung_repeats_contacts_to_express_its_brackets(results):
    """Multiplying brackets out is logically the same, but it hides the grouping the technician asked for."""
    for text, result in results.items():
        for rung in result["program"]["rungs"]:
            used = len(re.findall(r"\w+", notation(rung["network"])))
            asked = len(set(re.findall(r"[A-Z][A-Z0-9_]*\w", rung["expression"])) - {"AND", "OR", "NOT"})
            assert used <= 3 * asked, (text, rung["expression"])


# ── The checker must reject wrong rungs ──

def ladder(text: str, style: str = "SEAL_IN"):
    ir = ProgramIR.model_validate(process_text(text)["ir"])
    equations = validate_ir(ir).equations
    return ir, equations, draw_rungs(ir, equations, LatchStyle(style))


def stop_in_one_branch_only(rungs):
    stop, starts = rungs[0].network.items
    rungs[0].network = Parallel(branches=[Series(items=[stop, starts.branches[0]]), *starts.branches[1:]])


def without(name):
    def change(rungs):
        for network in [r.network for r in rungs]:
            network.items = [i for i in network.items if getattr(i, "name", "") != name]
    return change


def contact(rungs, name) -> Contact:
    return next(c for r in rungs for c in r.contacts if c.name == name)


def change_contact(name, /, **new):
    def change(rungs):
        changed = contact(rungs, name)
        for key, value in new.items():
            setattr(changed, key, value)
    return change


def multiplied_out(rungs):
    stop, starts = rungs[0].network.items
    rungs[0].network = Parallel(branches=[Series(items=[stop, b]) for b in starts.branches])


WRONG_RUNGS = {
    "missing contact": (START_STOP, without("STOP_BUTTON"), "an NC contact of STOP_BUTTON is missing"),
    "missing branch": (TWO_BUTTONS, lambda r: r[0].network.items[1].branches.pop(0), "an NO contact of START_BUTTON is missing"),
    "open instead of closed": (START_STOP, change_contact("STOP_BUTTON", contact=ContactType.NO),
                               "the contact of STOP_BUTTON is NO instead of NC"),
    "contact of another device": (LATCHED, change_contact("SENSOR_1", name="START_BUTTON", address="I0"),
                                  "an NO contact of SENSOR_1 is missing"),
    "contact nobody asked for": (
        "Start Motor 1 when Sensor 1 is active. Start Motor 2 when Sensor 2 is active.",
        lambda r: setattr(r[0], "network", Series(items=[r[0].network, r[1].network])),
        "an NO contact of SENSOR_2 that its equation does not ask for"),
    "stop bypassed by a branch": (START_STOP, stop_in_one_branch_only, "a branch bypasses a condition"),
    "parallel instead of series": (
        "Start Motor 1 when Start is pressed and Sensor 1 is active.",
        lambda r: setattr(r[0], "network", Parallel(branches=r[0].network.items)), "a branch bypasses a condition"),
    "series instead of parallel": (
        "Start Motor 1 when Start is pressed or Sensor 1 is active.",
        lambda r: setattr(r[0], "network", Series(items=r[0].network.branches)), "it would stay off although"),
    "brackets multiplied out": (START_STOP, multiplied_out, "not grouped like the brackets"),
    "device that does not exist": (START_STOP, change_contact("START_BUTTON", name="SENSOR_9", address="I9"),
                                   "it refers to SENSOR_9, which does not exist"),
    "address of another device": (START_STOP, change_contact("START_BUTTON", address="I1"), "share the address I1"),
    "second address": (START_STOP, change_contact("MOTOR", address="Q5"), "MOTOR has two addresses"),
    "memory shown as output": (DELAYED, change_contact("RUN_SEQ", type=ComponentType.DIGITAL_OUTPUT), "RUN_SEQ is shown as"),
    "missing rung": (DELAYED, lambda r: r.pop(0), "its coil is missing"),
    "missing coil": (START_STOP, lambda r: r[0].outputs.clear(), "its coil is missing"),
    "coil of another device": (
        "Start Motor 1 when Sensor 1 is active. Start Motor 2 when Sensor 2 is active.",
        lambda r: setattr(r[1], "outputs", r[0].outputs), "2 rungs switch it against each other"),
    "coil on an input": (START_STOP, lambda r: r[0].outputs.append(Coil(**r[0].contacts[0].model_dump(exclude={"kind"}))),
                         "STOP_BUTTON is an input"),
    "same rung id twice": (DELAYED, lambda r: setattr(r[1], "id", "R1"), "the rung id R1 is used more than once"),
    "rungs in another order": (DELAYED, lambda r: (r.reverse(), [setattr(x, "number", i) for i, x in enumerate(r)]),
                               "not at the place where its logic was checked"),
    "other preset": (DELAYED, lambda r: setattr(r[1].logic.timer, "preset", 50.0), "TMR1 (TON, preset 50) instead of"),
    "other timer": (DELAYED, lambda r: setattr(r[1].logic.timer, "type", TimerType.TOF), "TMR1 (TOF, preset 5) instead of"),
    "timer turned into a contact": (DELAYED, lambda r: setattr(r[1].logic, "timer", None), "its timer is missing"),
    "other count": (COUNTED, lambda r: setattr(r[0].logic.counter, "preset", 4), "CTR1 (CTU, preset 4) instead of"),
    "counter without its reset": (COUNTED, lambda r: setattr(r[0].logic.counter, "reset", None),
                                  "the reset of CTR1 is missing"),
    "counter reset in series": (
        COUNTED, lambda r: setattr(r[0].logic.counter, "reset", Series(items=r[0].logic.counter.reset.branches)),
        "the reset of CTR1 is wrong"),
    "logic of another rung above it": (START_STOP, lambda r: setattr(r[0], "expression", "MOTOR = START_BUTTON"),
                                       "is not its own"),
}
WRONG_PAIRS = {
    "reset before set": (lambda r: (r.reverse(), [setattr(x, "number", i) for i, x in enumerate(r)]), "against each other"),
    "reset turned into a second set": (lambda r: setattr(r[1].outputs[0], "coil", CoilType.SET), "against each other"),
    "missing reset": (lambda r: r.pop(1), "an NC contact of STOP_BUTTON is missing"),
    "reset by the wrong state": (lambda r: setattr(r[1].contacts[0], "contact", ContactType.NC), "STOP_BUTTON is NO instead"),
    "reset further down": (lambda r: setattr(r[1], "number", 5), "does not come directly after its set"),
}


@pytest.mark.parametrize("text, change, reason", WRONG_RUNGS.values(), ids=WRONG_RUNGS)
def test_checker_rejects_a_wrong_rung(text, change, reason):
    ir, equations, rungs = ladder(text)
    assert check_rungs(ir, equations, rungs) == []
    rungs = [r.model_copy(deep=True) for r in rungs]
    change(rungs)
    assert reason in " / ".join(f.reason for f in check_rungs(ir, equations, rungs))


def test_checker_rejects_a_coil_that_no_equation_asks_for():
    ir, equations, rungs = ladder(RUNGS["2 two independent motors"][0])
    fault, = check_rungs(ir, equations[:1], rungs)
    assert fault.target == "MOTOR_2" and "no equation asks for" in fault.reason


@pytest.mark.parametrize("change, reason", WRONG_PAIRS.values(), ids=WRONG_PAIRS)
def test_checker_rejects_a_wrong_set_reset_pair(change, reason):
    ir, equations, rungs = ladder(START_STOP, "SET_RESET")
    assert check_rungs(ir, equations, rungs) == []
    rungs = [r.model_copy(deep=True) for r in rungs]
    change(rungs)
    assert reason in " / ".join(f.reason for f in check_rungs(ir, equations, rungs))


# ── The checker must reject wrong drawings ──

def find(elements, kind, **values):
    return next(e for e in elements if e["type"] == kind and all(e[k] == v for k, v in values.items()))


def move(kind, by_x=0.0, by_y=0.0, **values):
    def change(elements):
        e = find(elements, kind, **values)
        e["x"] += by_x
        for key in ("y", "lineY") if by_y else ():
            e[key] += by_y
    return change


def put(kind, new, **values):
    return lambda elements: find(elements, kind, **values).update(new)


def wire(elements, x1, y1, x2, y2, rung=1):
    elements.append({"type": "wire", "rung": rung, "x1": x1, "y1": y1, "x2": x2, "y2": y2})


def bridge(kind, name, below=0.0):
    """A wire around a symbol in the first row, or straight through it."""
    def change(elements):
        e = find(elements, kind, name=name)
        rung, left, right = e["rung"], e["x"], e["x"] + e["width"]
        y = find(elements, "coil", rung=rung)["lineY"]
        if below:
            wire(elements, left, y, left, y + below, rung)
            wire(elements, right, y, right, y + below, rung)
        wire(elements, left, y + below, right, y + below, rung)
    return change


def cut_wire_to_coil(elements):
    elements.remove(find(elements, "wire", x2=find(elements, "coil")["x"]))


def cross(elements):
    c = find(elements, "coil")
    wire(elements, c["x"] - 40, c["lineY"] - 10, c["x"] - 40, c["lineY"] + 10)


def pin(name, /, **new):
    return lambda elements: next(p for e in elements for p in e.get("pins", []) if p["name"] == name).update(new)


WRONG_DRAWINGS = {
    "wire through a contact": (START_STOP, bridge("contact", "STOP_BUTTON"), "a wire bridges the contact of STOP_BUTTON"),
    "wire around a contact": (START_STOP, bridge("contact", "STOP_BUTTON", below=50), "connected differently from the rung"),
    "no wire to the coil": (START_STOP, cut_wire_to_coil, "do not form a circuit"),
    "wire through a timer": (DELAYED, bridge("timer", "TMR1"), "a wire runs through TMR1"),
    "wire around a timer": (DELAYED, bridge("timer", "TMR1", below=64), "a wire bridges TMR1"),
    "contact that leads nowhere": (START_STOP, lambda e: e.append(find(e, "contact", name="MOTOR") | {"x": 400}),
                                   "the contact of MOTOR leads nowhere"),
    "open branch": (START_STOP, lambda e: e.remove(find(e, "wire", x1=find(e, "contact", name="MOTOR")["x"] - 10)),
                    "do not form a circuit"),
    "contact beside the wire": (START_STOP, move("contact", by_y=3, name="STOP_BUTTON"), ""),
    "crossing wires": (START_STOP, cross, "two wires cross each other"),
    "closed drawn as open": (START_STOP, put("contact", {"contactType": "NO"}, name="STOP_BUTTON"),
                             "connected differently from the rung"),
    "two contacts exchanged": (
        TWO_BUTTONS, lambda e: (put("contact", {"name": "?"}, name="STOP_BUTTON")(e),
                            put("contact", {"name": "STOP_BUTTON", "address": "I2"}, name="MOTOR_1")(e),
                            put("contact", {"name": "MOTOR_1", "address": "Q0"}, name="?")(e)), "connected differently"),
    "other name": (START_STOP, put("contact", {"name": "SENSOR_1"}, name="START_BUTTON"), "names or addresses"),
    "other address": (START_STOP, put("contact", {"address": "I7"}, name="START_BUTTON"), "names or addresses"),
    "no coil": (START_STOP, lambda e: e.remove(find(e, "coil")), "the coil of MOTOR is missing"),
    "coil shown as set coil": (START_STOP, put("coil", {"coilType": "SET"}), "the coil of MOTOR is missing or wrong"),
    "coil off the right rail": (START_STOP, move("coil", by_x=4), "outside the space"),
    "coil that ends before the right rail": (START_STOP, put("coil", {"width": 80}), "not connected to the right rail"),
    "contact left out": (START_STOP, lambda e: e.remove(find(e, "contact", name="MOTOR")), "names or addresses"),
    "contact drawn twice": (START_STOP, lambda e: e.append(dict(find(e, "contact", name="MOTOR"))), "overlap"),
    "contacts on top of each other": (TWO_BUTTONS, move("contact", by_x=30, name="STOP_BUTTON"), "overlap"),
    "outside the rails": (START_STOP, move("contact", by_x=-60, name="STOP_BUTTON"), "outside the space"),
    "name longer than its symbol": (START_STOP, put("contact", {"width": 40}, name="STOP_BUTTON"), "does not fit"),
    "logic cut off": (START_STOP, lambda e: e.remove(find(e, "text", role="expression")), "logic written above"),
    "other time": (DELAYED, pin("PT", value="T#50s"), "the preset of TMR1 is T#50s instead of 5"),
    "timer output not connected": (DELAYED, pin("Q", y=0), "does not drive the coil"),
    "other kind of timer": (DELAYED, put("timer", {"timerType": "TOF"}), "not the one of the rung"),
    "no timer block": (DELAYED, lambda e: e.remove(find(e, "timer")), "missing or not asked for"),
    "reset not connected": (COUNTED, pin("R", wired=False), "wrong pins of CTR1"),
    "count input and reset exchanged": (
        COUNTED, lambda e: (pin("CU", name="?")(e), pin("R", name="CU")(e), pin("?", name="R")(e)), "connected differently"),
}


@pytest.mark.parametrize("text, change, reason", WRONG_DRAWINGS.values(), ids=WRONG_DRAWINGS)
def test_checker_rejects_a_wrong_drawing(text, change, reason):
    _, _, rungs = ladder(text)
    diagram = generate_diagram(LadderProgram(rungs=rungs))
    assert check_diagram(rungs, diagram) == []
    change(diagram["elements"])
    faults = check_diagram(rungs, diagram)
    assert faults and reason in " / ".join(f.reason for f in faults)


def test_checker_rejects_rungs_on_top_of_each_other():
    _, _, rungs = ladder(DELAYED)
    diagram = generate_diagram(LadderProgram(rungs=rungs))
    diagram["rungs"][1]["y"] -= 60
    assert "overlaps the one above" in check_diagram(rungs, diagram)[0].reason


# ── A wrong rung must not reach the user ──

TWO = ("Start Motor 1 when Start is pressed and keep it running until Stop is pressed. "
       "Independently, turn on the fan when Sensor 1 is active.")


def test_wrongly_drawn_rung_is_withheld(monkeypatch):
    real = pipeline.draw_rungs

    def broken(*args):
        rungs = real(*args)
        for r in rungs:
            if r.outputs[0].name == "MOTOR_1":
                contact([r], "STOP_BUTTON").contact = ContactType.NO
        return rungs

    monkeypatch.setattr(pipeline, "draw_rungs", broken)
    result = process_text(TWO)
    assert outputs_on_rungs(result) == ["FAN"], "the other output has nothing to do with it"
    assert {e["name"] for e in result["diagram"]["elements"] if e["type"] == "coil"} == {"FAN"}
    assert "STOP_BUTTON is NO instead of NC" in result["ir_validation"]["withheld"]["MOTOR_1"]
    assert "fault in the ladder generator" in "".join(i["suggestion"] for i in result["program"]["issues"])
    assert result["ladder_validation"]["checked_rungs"] == 1


@pytest.mark.parametrize("bit", ["SEQ1_STEP2", "SEQ1_STEP1_TIME"])
def test_wrong_layout_is_withheld_with_everything_that_depends_on_it(bit, monkeypatch):
    real = pipeline.generate_diagram

    def broken(program):
        diagram = real(program)
        for e in diagram["elements"]:
            if e["type"] == "coil" and e["name"] == bit:
                e["x"] -= 5
        return diagram

    monkeypatch.setattr(pipeline, "generate_diagram", broken)
    result = process_text(SCENARIO + " Independently, turn on the fan when Sensor 2 is active.")
    assert outputs_on_rungs(result) == ["FAN"]
    assert set(result["ir_validation"]["withheld"]) == {"MOTOR_1", "MOTOR_2"}


# ── Layout and rendering ──

def test_stop_note_and_polarity_note_are_part_of_the_drawing():
    notes = " ".join(e["text"] for e in process_text(START_STOP)["diagram"]["elements"] if e.get("role") == "note")
    assert "normally closed (fail-safe) Stop button, use the opposite contact" in notes
    assert "does not replace a safety-rated emergency-stop circuit" in notes


def test_long_names_and_many_contacts_get_the_room_they_need():
    result = process_text(
        "Start the conveyor when the temperature sensor 12 is active and the product detection sensor is active and the "
        "emergency stop is not active and the limit switch 14 is active and the pressure sensor 3 is active and "
        "(sensor 1 is active or sensor 2 is active or sensor 3 is active or sensor 4 is active).")
    _, _, rungs = ladder(result["ir"]["statements"][0]["text"])
    assert check_diagram(rungs, result["diagram"]) == []
    cells = [e for e in result["diagram"]["elements"] if e["type"] in ("contact", "coil")]
    assert len(cells) == 10 and all(e["width"] >= 6.6 * len(e["name"]) for e in cells)
    assert result["diagram"]["width"] > process_text(START_STOP)["diagram"]["width"]


CLIENT = pathlib.Path(__file__).resolve().parents[2] / "client"
needs_client = pytest.mark.skipif(not shutil.which("node") or not (CLIENT / "node_modules" / "esbuild").exists(),
                                  reason="needs node and the installed client packages")


@needs_client
def test_browser_shows_the_same_ladder():
    """The app's own component, rendered to SVG and read back: lines, slashes, letters and texts."""
    texts = [SCENARIO, COUNTED, TWO, SEQUENCE, *(t for t, _ in RUNGS.values()), *(t for t, *_ in BLOCKS.values())]
    results = [process_text(t, s) for t in texts for s in STYLES]
    properties = [{"diagram": r["diagram"], "checkedRungs": r["ladder_validation"]["checked_rungs"]} for r in results]
    run = subprocess.run(["node", str(pathlib.Path(__file__).with_name("render_diagram.mjs"))], input=json.dumps(properties),
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    pages = json.loads(run.stdout)
    assert len(pages) == len(results)
    for result, page in zip(results, pages):
        svg = re.search(r'<svg[^>]*role="img".*?</svg>', page, re.S).group()
        shown, rungs = from_svg(svg), from_rungs(result)
        assert [(s.coil, s.kind, s.block, len(s.feeds)) for s in shown] == [(r.coil, r.kind, r.block, len(r.feeds)) for r in rungs]
        for s, r, rung in zip(shown, rungs, result["program"]["rungs"]):
            reset = rung["logic"]["counter"] and rung["logic"]["counter"]["reset"]
            for on in rows(signals_of(rung["network"]) | (signals_of(reset) if reset else set())):
                on = {**dict.fromkeys(re.findall(r'data-name="(\w+)"', svg), False), **on}
                assert [f(on) for f in s.feeds] == [f(on) for f in r.feeds], (rung["expression"], on)
            for word in (rung["description"], rung["outputs"][0]["address"]):
                assert word in svg
        count = len(rungs)
        assert ("The rung matches its Boolean equation" if count == 1 else f"All {count} rungs match") in page


def test_rung_text_uses_the_names_on_its_contacts(results):
    words = {"AND", "OR", "NOT", "TON", "TOF", "TP", "RISING", "FALLING"}
    for text, result in results.items():
        for rung in result["program"]["rungs"]:
            counter = rung["logic"]["counter"]
            drawn = signals_of(rung["network"]) | (signals_of(counter["reset"]) if counter and counter["reset"] else set())
            logic = re.split(" = | WHEN ", rung["expression"], maxsplit=1)[1]
            assert set(re.findall(r"[A-Z][A-Z0-9_.]+", logic)) - words <= drawn, (text, rung["expression"], drawn)


def test_timer_rung_names_the_sentence_with_its_time(results):
    checked = 0
    for text, result in results.items():
        for row in result["timers_counters"]:
            rung = next(r for r in result["program"]["rungs"] if r["outputs"][0]["name"] == row["drives"])
            if row["kind"] == "TIMER" and row["step"]:
                assert any(row["text"] in i["text"] for i in rung["instructions"]), (text, row["text"], rung["instructions"])
                checked += 1
    assert checked > 50


def test_an_input_carries_no_contact_type(results):
    """NO or NC belongs to a contact on a rung. On an input it would look like the wiring of the button."""
    for result in results.values():
        for component in result["program"]["all_inputs"] + result["program"]["all_outputs"]:
            assert set(component) == {"name", "type", "address", "description"}


def test_checker_and_api_agree_on_the_number_of_rungs(results):
    for text, result in results.items():
        if not result["program"]["rungs"]:
            continue
        assert result["ladder_validation"] == {"checked_rungs": len(result["program"]["rungs"]),
                                               "notation": "IEC 61131-3 ladder diagram (LD)"}, text
        assert len(result["diagram"]["rungs"]) == len(result["program"]["rungs"])


def test_unknown_latch_style_is_an_error():
    with pytest.raises(ValueError):
        process_text(START_STOP, "SOMETHING")


def test_checker_accepts_what_the_generator_draws():
    for text in (SCENARIO, COUNTED, DELAYED, LATCHED, SEQUENCE):
        for style in STYLES:
            ir, equations, rungs = ladder(text, style)
            assert check_ladder(ir, equations, rungs, generate_diagram(LadderProgram(rungs=rungs))) == []
