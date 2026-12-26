"""Problem 9: timers and counters, checked by running the generated ladder scan by scan.

Every program runs three times side by side: as equations, as rungs and as the drawing (see `ladder_reader`). The state of
each timer and counter is read by the rules of the table that the application returns, so the table is tested as well.
"""

import random
import re

import pytest

from evaluate_timers import check, read
from ladder_reader import Program
from test_boolean_logic import checked_equations, on_target
from plc.boolean_engine import BlockKind
from plc.counting import find_counting, find_counts
from plc.durations import find_durations
from plc.expressions import Device
from plc.ir import TimerType
from plc.pipeline import process_text

STYLES = ("SEAL_IN", "SET_RESET")


@pytest.fixture(params=STYLES)
def plc(request):
    """Builds a running program from instructions, in both ways of latching."""
    def build(text: str, power_up: str = "INITIAL_VALUES") -> Program:
        program = Program(text, request.param, power_up)
        assert program.result["ir_validation"]["status"] == "valid", program.result["program"]["issues"]
        program.run()
        return program
    return build


def blocks(result: dict) -> list[tuple]:
    return [(t["type"], t["preset"]) for t in result["timers_counters"]]


def refused(text: str) -> str:
    """Everything the user is told, after checking that no timer, counter or output rung was generated."""
    result = process_text(text)
    assert not result["timers_counters"], result["timers_counters"]
    assert not [r for r in result["program"]["rungs"] if r["outputs"][0]["address"].startswith("Q")
                and r["outputs"][0]["name"] in result["ir_validation"]["withheld"]]
    assert result["ir_validation"]["status"] != "valid"
    issues = [i for i in result["program"]["issues"] if i["severity"] == "error" or "Could not interpret" in i["message"]]
    assert issues
    return " ".join(f"{i['message']} {i['suggestion']}" for i in issues)


# ── 1 to 3: the timers of the standard ──

ON_DELAY = "After pressing Start, wait 5 seconds before activating Motor 2. Press Stop to stop Motor 2."


def test_01_on_delay_of_five_seconds(plc):
    p = plc(ON_DELAY)
    timer = p.block("TMR1")
    assert (timer["type"], timer["preset"], timer["literal"], timer["outputs"]) == ("TON", 5.0, "T#5s", ["MOTOR_2"])
    assert p.state("TMR1") == timer["initial"] == "IDLE"
    assert p.press("START_BUTTON") == set() and p.state("TMR1") == "RUNNING"
    assert p.run(4.8) == set() and p.state("TMR1") == "RUNNING"
    assert 4.7 < p.pins("TMR1")["ET"] < 5
    assert p.run(0.4) == {"MOTOR_2"} and p.state("TMR1") == "DONE"
    assert p.run(60) == {"MOTOR_2"}
    assert p.press("STOP_BUTTON") == set() and p.state("TMR1") == "IDLE" and p.pins("TMR1")["ET"] == 0


def test_01_the_example_without_a_stop_says_that_nothing_ends_it():
    p = Program("After pressing Start, wait 5 seconds before activating Motor 2.")
    p.press("START_BUTTON")
    assert p.run(4.8) == set() and p.run(0.4) == {"MOTOR_2"}
    assert any("no instruction resets it" in i["message"] for i in p.result["program"]["issues"])


def test_01_an_on_delay_on_a_sensor_begins_again_when_the_sensor_goes_off(plc):
    p = plc("Turn on the fan 3 seconds after Sensor 1 becomes active.")
    p.run(2, SENSOR_1=True)
    p.run(SENSOR_1=False)
    assert p.state("TMR1") == "IDLE"
    assert p.run(2.8, SENSOR_1=True) == set(), "the first two seconds must not count"
    assert p.run(0.4) == {"FAN"}


OFF_DELAY = "When the sensor becomes inactive, keep Motor 1 running for 3 more seconds."


@pytest.mark.parametrize("text, sensor, device", [
    (OFF_DELAY, "SENSOR", "MOTOR_1"),
    ("Run the fan while Sensor 1 is active, and keep it running for 3 more seconds after Sensor 1 turns off.", "SENSOR_1", "FAN"),
    ("The lamp stays on for 3 seconds after Sensor 3 goes off.", "SENSOR_3", "INDICATOR_LAMP"),
    ("Turn on the pump when Sensor 1 is active. When Sensor 1 turns off, stop the pump after 3 seconds.", "SENSOR_1", "PUMP"),
    ("Turn on the fan when Sensor 1 is active, with an off-delay of 3 seconds.", "SENSOR_1", "FAN"),
])
def test_02_off_delay_of_three_seconds(plc, text, sensor, device):
    p = plc(text)
    assert blocks(p.result) == [("TOF", 3.0)]
    rung, = p.result["program"]["rungs"]
    assert (rung["network"]["name"], rung["network"]["kind"]) == (sensor, "CONTACT"), "the sensor and the timer do it all"
    assert p.run(5) == set() and p.state("TMR1") == "IDLE"
    assert p.run(10, **{sensor: True}) == {device} and p.state("TMR1") == "RESET"
    assert p.run(2.8, **{sensor: False}) == {device} and p.state("TMR1") == "RUNNING"
    assert p.run(0.4) == set() and p.state("TMR1") == "DONE"
    p.run(1, **{sensor: True})
    p.run(2, **{sensor: False})
    p.run(1, **{sensor: True})
    assert p.run(2.8, **{sensor: False}) == {device}, "the time begins again each time the sensor goes off"
    assert p.run(0.4) == set()


def test_02_the_assumed_start_of_an_off_delay_is_reported():
    issues = process_text(OFF_DELAY)["program"]["issues"]
    assert any("Nothing says what starts MOTOR_1" in i["message"] and "3 seconds longer" in i["message"] for i in issues)


PULSE = "When Sensor 1 detects an object, activate the alarm for 2 seconds."


def test_03_pulse_of_two_seconds(plc):
    p = plc(PULSE)
    assert blocks(p.result) == [("TP", 2.0)]
    assert p.state("TMR1") == "IDLE"
    assert p.press("SENSOR_1") == {"ALARM"} and p.state("TMR1") == "RUNNING"
    assert p.run(1.8) == {"ALARM"}, "a short signal still gives the whole pulse"
    assert p.run(0.4) == set() and p.state("TMR1") == "IDLE"
    assert p.run(1.8, SENSOR_1=True) == {"ALARM"}
    assert p.run(0.4) == set() and p.state("TMR1") == "DONE", "one object is one pulse, however long it stays"
    assert p.run(30) == set()
    p.run(SENSOR_1=False)
    assert p.state("TMR1") == "IDLE" and p.press("SENSOR_1") == {"ALARM"}


def test_03_a_signal_during_the_pulse_does_not_make_it_longer(plc):
    p = plc(PULSE)
    p.press("SENSOR_1")
    p.run(1)
    p.press("SENSOR_1")
    assert p.run(0.8) == {"ALARM"} and p.run(0.4) == set()


def test_03_a_pulse_that_can_be_stopped_is_not_a_pulse_timer(plc):
    p = plc(PULSE + " Stop the alarm when Stop is pressed.")
    assert "TP" not in [t["type"] for t in p.result["timers_counters"]], "nothing could switch the output of a TP off early"
    assert p.press("SENSOR_1") == {"ALARM"}
    assert p.press("STOP_BUTTON") == set() and p.run(5) == set()
    p.press("SENSOR_1")
    assert p.run(1.7) == {"ALARM"} and p.run(0.6) == set()


# ── 4 to 7: durations ──

def test_04_milliseconds(plc):
    p = plc("Turn on the fan 500 milliseconds after Sensor 1 becomes active.")
    timer = p.block("TMR1")
    assert (timer["preset"], timer["literal"], timer["given"]) == (0.5, "T#500ms", [{"value": 500.0, "unit": "ms"}])
    p.scan(SENSOR_1=True)
    scans = 0
    while not p.stored():
        p.scan(0.01)
        scans += 1
    assert scans == 50


@pytest.mark.parametrize("words, seconds, literal, given", [
    ("1.5 seconds", 1.5, "T#1s500ms", [(1.5, "s")]),
    ("1,5 seconds", 1.5, "T#1s500ms", [(1.5, "s")]),
    ("0.25 minutes", 15, "T#15s", [(0.25, "min")]),
    ("two and a half seconds", 2.5, "T#2s500ms", [(2.5, "s")]),
    ("five seconds", 5, "T#5s", [(5, "s")]),
    ("2 seconds", 2, "T#2s", [(2, "s")]),
    ("1 minute", 60, "T#1m", [(1, "min")]),
    ("2 minutes", 120, "T#2m", [(2, "min")]),
    ("1 hour", 3600, "T#1h", [(1, "h")]),
    ("1 minute 30 seconds", 90, "T#1m30s", [(1, "min"), (30, "s")]),
])
def test_05_durations_keep_their_value_and_unit_through_every_stage(words, seconds, literal, given):
    result = process_text(f"Start the pump {words} after Start is pressed. Stop the pump when Stop is pressed.")
    ir_timer, = result["ir"]["timers"]
    equation, = [e["timer"] for e in result["logic"] if e["timer"]]
    rung, = [r["logic"]["timer"] for r in result["program"]["rungs"] if r["logic"]["timer"]]
    drawn, = [e for e in result["diagram"]["elements"] if e["type"] == "timer"]
    row, = result["timers_counters"]
    assert {ir_timer["preset"], equation["preset"], rung["preset"], drawn["preset"], row["preset"]} == {seconds}
    assert [(g["value"], g["unit"]) for g in ir_timer["given"]] == [(g["value"], g["unit"]) for g in row["given"]] == given
    assert ir_timer["text"] == row["text"] == words.replace(",", ".") and row["literal"] == literal
    assert any(p.get("value") == literal for p in drawn["pins"])


def test_05_a_decimal_delay_runs_for_exactly_that_time(plc):
    p = plc("Start the pump 1.5 seconds after Sensor 1 becomes active.")
    assert p.run(1.4, SENSOR_1=True) == set() and p.run(0.2) == {"PUMP"}


@pytest.mark.parametrize("text", [
    "Start the pump after a delay when Start is pressed.",
    "When Start is pressed, wait and then start the pump.",
    "Start the pump some time after Start is pressed.",
    "Start the pump a few seconds after Start is pressed.",
    "When Start is pressed, run the pump for a while.",
    "Pulse the solenoid valve when Start is pressed.",
])
def test_06_a_missing_duration_is_never_filled_in(text):
    assert re.search(r"duration|how long|not clear|wait", refused(text))


@pytest.mark.parametrize("words, reason", [
    ("-5 seconds", "negative"),
    ("minus five seconds", "negative"),
    ("0 seconds", "no delay at all"),
    ("5 weeks", "unit"),
    ("3 parsecs", "not a known unit"),
    ("0.2 milliseconds", "finer than a millisecond"),
    ("40 days", "longer than"),
    ("5 to 10 seconds", "range"),
    ("within 5 seconds", "a limit, not a delay"),
    ("every 5 seconds", "repeats by itself"),
])
def test_07_an_invalid_duration_is_refused_with_its_reason(words, reason):
    assert reason in refused(f"Start the pump {words} after Start is pressed.").lower()


# ── 8 and 9: several timers ──

THREE = ("Turn on Lamp 1 2 seconds after Sensor 1 becomes active. Turn on Lamp 2 4 seconds after Sensor 2 becomes active. "
         "Turn on Lamp 3 2 seconds after Sensor 3 becomes active.")


def test_08_independent_timers_have_their_own_identity_and_time(plc):
    p = plc(THREE)
    rows = p.result["timers_counters"]
    assert len({t["id"] for t in rows}) == len({t["address"] for t in rows}) == len({t["drives"] for t in rows}) == 3
    assert [t["outputs"] for t in rows] == [["INDICATOR_LAMP_1"], ["INDICATOR_LAMP_2"], ["INDICATOR_LAMP_3"]]
    a, b, c = (t["id"] for t in rows)
    p.run(1, SENSOR_2=True)
    assert [p.state(t) for t in (a, b, c)] == ["IDLE", "RUNNING", "IDLE"]
    p.run(1.5, SENSOR_1=True)
    p.run(SENSOR_1=False)
    assert [p.state(t) for t in (a, b, c)] == ["IDLE", "RUNNING", "IDLE"], "ending one timer must not touch another"
    assert p.run(1.2, SENSOR_3=True) == set()
    assert p.run(0.6) == {"INDICATOR_LAMP_2"} and p.state(c) == "RUNNING"
    assert p.run(0.5) == {"INDICATOR_LAMP_2", "INDICATOR_LAMP_3"}


def test_08_the_same_delay_for_two_devices_is_not_one_shared_timer(plc):
    p = plc("Start Motor 1 and Motor 2 4 seconds after Start is pressed. Stop Motor 1 when Sensor 1 is active. "
            "Stop Motor 2 when Sensor 2 is active.")
    rows = p.result["timers_counters"]
    assert len(rows) == 2 and len({t["id"] for t in rows}) == 2
    p.press("START_BUTTON")
    p.press("SENSOR_1")
    assert p.run(4.4) == {"MOTOR_2"}, "stopping one device must not clear the time of the other"


CHAIN = "Start Motor 1. After 5 seconds, activate Motor 2. After another 3 seconds, activate Motor 3."


def test_09_each_step_starts_its_own_timer_at_its_own_time(plc):
    p = Program(CHAIN)
    first, second = (t["id"] for t in p.result["timers_counters"])
    assert blocks(p.result) == [("TON", 5.0), ("TON", 3.0)]
    assert p.run() == {"MOTOR_1"}
    assert p.run(4.5) == {"MOTOR_1"}
    assert (p.state(first), p.state(second)) == ("RUNNING", "IDLE"), "the second timer must wait for the first"
    assert p.run(0.8) == {"MOTOR_1", "MOTOR_2"}
    assert (p.state(first), p.state(second)) == ("DONE", "RUNNING")
    assert p.run(2.4) == {"MOTOR_1", "MOTOR_2"}
    assert p.run(0.6) == {"MOTOR_1", "MOTOR_2", "MOTOR_3"}


def test_09_a_chain_with_start_and_stop(plc):
    p = plc("Press Start to start Motor 1. After 5 seconds, activate Motor 2. After another 3 seconds, activate Motor 3. "
            "Press Stop to stop all motors.")
    p.press("START_BUTTON")
    assert p.run(4.8) == {"MOTOR_1"} and p.run(0.5) == {"MOTOR_1", "MOTOR_2"}
    assert p.run(3.2) == {"MOTOR_1", "MOTOR_2", "MOTOR_3"}
    assert p.press("STOP_BUTTON") == set()
    assert {p.state(t["id"]) for t in p.result["timers_counters"]} == {"IDLE"}


def test_09_delays_from_one_signal_run_at_the_same_time(plc):
    p = plc("When Sensor 1 is active, turn on Lamp 1 after 2 seconds, Lamp 2 after 4 seconds and Lamp 3 after 6 seconds.")
    lamps = [f"INDICATOR_LAMP_{i}" for i in (1, 2, 3)]
    assert p.run(1.8, SENSOR_1=True) == set()
    assert {p.state(t["id"]) for t in p.result["timers_counters"]} == {"RUNNING"}
    assert p.run(0.4) == {lamps[0]} and p.run(2) == set(lamps[:2]) and p.run(2) == set(lamps)


# ── 10 and 11: reset and stop ──

AFTER_THE_MOTOR = "Start the motor when Start is pressed and latch it until Stop is pressed."


@pytest.mark.parametrize("delayed", [
    "Start the fan 10 seconds after the motor starts.",
    "When the motor starts, wait 10 seconds and start the fan.",
    "After the motor has been running for 10 seconds, start the fan.",
])
def test_09_a_delay_counts_from_what_the_sentence_says_and_not_from_the_sentence_before(plc, delayed):
    """The lamp has nothing to do with the fan. Its sentence just stands in front of it."""
    p = plc(f"{AFTER_THE_MOTOR} Turn on the lamp when Sensor 1 is active. {delayed}")
    assert [(t["type"], t["preset"], t["enable"], t["outputs"]) for t in p.result["timers_counters"]] == [
        ("TON", 10.0, "MOTOR", ["FAN"])]
    p.press("START_BUTTON")
    assert p.run(9.7) == {"MOTOR"} and p.run(0.5) == {"MOTOR", "FAN"}
    assert p.press("STOP_BUTTON") == set()


def test_09_then_can_join_the_parts_of_one_sentence(plc):
    p = plc("Turn on the lamp when Sensor 1 is active. When Start is pressed, wait 10 seconds, then switch on the heater. "
            "Stop switches the heater off.")
    row, = p.result["timers_counters"]
    assert row["enable"] == "RUN_SEQ" and row["outputs"] == ["HEATER"]
    p.press("START_BUTTON")
    assert p.run(9.7) == set() and p.run(0.5) == {"HEATER"}


def test_09_motor_11_is_not_motor_1(plc):
    """The name of Motor 1 is also the beginning of 'Motor 11', and once that put Motor 1 into the condition of the fan."""
    p = plc("Run Motor 1 while Sensor 1 is active. The fan comes on when Motor 11 is off and Sensor 2 is on. Run Motor 11 while "
            "Sensor 3 is active.")
    assert p.run(SENSOR_1=True, SENSOR_2=True) == {"MOTOR_1", "FAN"}
    assert p.run(SENSOR_3=True) == {"MOTOR_1", "MOTOR_11"}


def test_09_a_delay_without_a_stated_event_follows_the_step_before(plc):
    p = plc("Turn on the lamp when Sensor 1 is active. After 10 seconds, start the fan.")
    p.scan(SENSOR_1=True)
    assert p.run(9.7) == {"INDICATOR_LAMP"} and p.run(0.5) == {"INDICATOR_LAMP", "FAN"}


def test_10_reset_during_the_delay_sets_the_time_back(plc):
    p = plc("Start the pump 5 seconds after Start is pressed. Stop the pump when Stop is pressed. "
            "Reset the timer when Reset is pressed.")
    p.press("START_BUTTON")
    p.run(3)
    assert p.state("TMR1") == "RUNNING"
    assert p.press("RESET_BUTTON") == set() and p.state("TMR1") == "IDLE" and p.pins("TMR1")["ET"] == 0
    assert p.run(10) == set(), "a reset must not let the old command go on by itself"
    p.press("START_BUTTON")
    assert p.run(4.8) == set() and p.run(0.4) == {"PUMP"}
    assert "RESET_BUTTON" in p.block("TMR1")["reset"]


@pytest.mark.parametrize("seconds, state", [(0.0, "RUNNING"), (2.5, "RUNNING"), (4.9, "RUNNING"), (5.3, "DONE")])
def test_11_stop_before_and_after_the_delay_is_over(plc, seconds, state):
    p = plc(ON_DELAY)
    p.press("START_BUTTON")
    p.run(seconds)
    assert p.state("TMR1") == state
    earlier, now = p.scan(STOP_BUTTON=True)
    assert "MOTOR_2" not in now and p.state("TMR1") == "IDLE", "a stop acts in the scan that sees it"
    p.scan(STOP_BUTTON=False)
    assert p.run(20) == set() and p.state("TMR1") == "IDLE"
    p.press("START_BUTTON")
    assert p.run(4.8) == set() and p.run(0.4) == {"MOTOR_2"}, "the time is not paused: it begins again"


def test_11_start_and_stop_in_the_same_scan(plc):
    p = plc(ON_DELAY)
    p.run(START_BUTTON=True, STOP_BUTTON=True)
    assert p.state("TMR1") == "IDLE"
    p.run(START_BUTTON=False, STOP_BUTTON=False)
    assert p.run(8) == set(), "the stop wins"


LATE = "Start Motor 1 when Start is pressed. When Stop is pressed, keep Motor 1 running for 3 more seconds."


def test_11_a_late_stop_and_an_immediate_stop(plc):
    p = plc(LATE + " Stop Motor 1 immediately when Sensor 3 is active.")
    p.press("START_BUTTON")
    p.press("STOP_BUTTON")
    assert p.run(2.7) == {"MOTOR_1"} and p.state("TMR1") == "RUNNING"
    assert p.run(0.5) == set() and p.state("TMR1") == "DONE"
    p.press("START_BUTTON")
    p.press("STOP_BUTTON")
    p.run(1)
    _, now = p.scan(SENSOR_3=True)
    assert "MOTOR_1" not in now
    assert p.run(SENSOR_3=False) == set() and p.state("TMR1") == "RUNNING", "the rest of the time must not switch it on again"
    assert p.press("START_BUTTON") == {"MOTOR_1"}


def test_11_a_delay_before_the_start_and_one_before_the_stop(plc):
    p = plc("Start Motor 1 4 seconds after Start is pressed. Stop Motor 1 6 seconds after Stop is pressed.")
    assert blocks(p.result) == [("TON", 4.0), ("TOF", 6.0)]
    p.press("START_BUTTON")
    assert p.run(3.8) == set() and p.run(0.5) == {"MOTOR_1"}
    p.press("STOP_BUTTON")
    assert p.run(5.8) == {"MOTOR_1"} and p.run(0.5) == set()
    p.press("START_BUTTON")
    p.run(2)
    p.press("STOP_BUTTON")
    assert p.run(10) == set(), "stopped before it ever ran"


@pytest.mark.parametrize("words", [
    "Pause the timer while Sensor 1 is active.", "The timer must pause when Stop is pressed.",
    "Suspend the delay while Sensor 1 is active."])
def test_11_pausing_is_refused_and_not_invented(words):
    assert "cannot pause" in refused(f"Start the fan 5 seconds after Start is pressed. {words}")


# ── 12 to 16: counters ──

COUNT_UP = ("Start the conveyor when Start is pressed and keep it running. Count every product detected by Sensor 1. "
            "Stop the conveyor after 10 products. Reset the product counter when Reset is pressed.")


def test_12_ten_products_stop_the_conveyor(plc):
    p = plc(COUNT_UP)
    row = p.block("CTR1")
    assert (row["type"], row["preset"], row["enable"], row["reset"], row["text"]) == ("CTU", 10, "SENSOR_1", "RESET_BUTTON", "product")
    assert p.state("CTR1") == "IDLE" and p.press("START_BUTTON") == {"CONVEYOR"}
    for i in range(1, 10):
        assert p.press("SENSOR_1") == {"CONVEYOR"} and p.pins("CTR1")["CV"] == i and p.state("CTR1") == "RUNNING"
    assert p.press("SENSOR_1") == set() and p.state("CTR1") == "DONE"
    assert p.press("START_BUTTON") == set(), "it stays stopped until the counter is reset"


def test_12_a_stop_keeps_the_count(plc):
    p = plc(COUNT_UP + " Stop the conveyor when Stop is pressed.")
    p.press("START_BUTTON")
    for _ in range(4):
        p.press("SENSOR_1")
    assert p.press("STOP_BUTTON") == set() and p.pins("CTR1")["CV"] == 4
    assert "does not change the count" in p.block("CTR1")["interruption"]


COUNT_DOWN = ("Start with a count of 10 and decrease the count for every product detected by Sensor 1. "
              "When the count reaches zero, turn on the lamp. Reset the counter when Reset is pressed.")


@pytest.mark.parametrize("power_up", ["INITIAL_VALUES", "FIRST_SCAN"])
def test_13_counting_down_from_ten(plc, power_up):
    p = plc(COUNT_DOWN, power_up)
    assert (p.block("CTR1")["type"], p.block("CTR1")["preset"]) == ("CTD", 10)
    assert p.run() == set() and p.pins("CTR1")["CV"] == 10 and p.state("CTR1") == "IDLE"
    for i in range(9, 0, -1):
        assert p.press("SENSOR_1") == set() and p.pins("CTR1")["CV"] == i and p.state("CTR1") == "RUNNING"
    assert p.press("SENSOR_1") == {"INDICATOR_LAMP"} and p.state("CTR1") == "DONE"
    assert p.press("SENSOR_1") == {"INDICATOR_LAMP"} and p.pins("CTR1")["CV"] == 0, "it does not count below zero"
    assert p.press("RESET_BUTTON") == set() and p.pins("CTR1")["CV"] == 10


def test_13_a_down_counter_is_loaded_in_the_first_scan(plc):
    """An unloaded CTD is at zero and reports that it is done, so the lamp would light up at power-up."""
    p = Program(COUNT_DOWN)
    _, after = p.scan()
    assert "INDICATOR_LAMP" not in after
    p.power_cycle()
    _, after = p.scan()
    assert "INDICATOR_LAMP" not in after and p.pins("CTR1")["CV"] == 10


def test_13_the_example_needs_a_sensor_only_if_none_is_named():
    result = process_text("Start with a count of 10 and decrease the count for every detected product.")
    row, = result["timers_counters"]
    assert (row["type"], row["preset"], row["enable"]) == ("CTD", 10, "PRODUCT_SENSOR")
    assert any("Nothing happens when the count of 10" in i["message"] for i in result["program"]["issues"])


@pytest.mark.parametrize("words", [
    "Decrease the count for every product detected by Sensor 1. Start with a count of 3.",
    "Start with a count of 3. Decrease the count for every product detected by Sensor 1.",
    "Count down from 3 to zero with Sensor 1.",
    "Count from 3 down to 0 with Sensor 1.",
    "Count down with Sensor 1. Set the counter to 3 when Reset is pressed.",
])
def test_13_where_the_first_number_is_said_makes_no_difference(plc, words):
    p = plc(words + " When the count reaches zero, turn on the lamp.")
    assert blocks(p.result) == [("CTD", 3)]
    assert [p.press("SENSOR_1") for _ in range(3)] == [set(), set(), {"INDICATOR_LAMP"}]


@pytest.mark.parametrize("words", [
    "Count products with Sensor 1. The count starts at 0.", "Count up from zero with Sensor 1.", "Count from 1 to 3 with Sensor 1.",
    "Count products with Sensor 1. Set the counter to 3.",
])
def test_12_a_count_up_begins_at_zero(plc, words):
    p = plc(words + " When the count reaches 3, turn on the lamp.")
    assert blocks(p.result) == [("CTU", 3)]
    assert not any("interpret" in i["message"] for i in p.result["program"]["issues"])
    assert [p.press("SENSOR_1") for _ in range(3)] == [set(), set(), {"INDICATOR_LAMP"}]


@pytest.mark.parametrize("words, reason", [
    ("Count products with Sensor 1. Start with a count of 3. Turn on the lamp after 5 products.", "cannot begin at 3"),
    ("Count up from 3 with Sensor 1. Turn on the lamp when the count reaches 5.", "cannot begin at 3"),
    ("Count from 3 to 5 with Sensor 1, then turn on the lamp.", "cannot begin at 3"),
    ("Count down from 10 to 5 with Sensor 1, then turn on the lamp.", "only reports that it has reached zero"),
])
def test_a_counter_that_cannot_begin_or_end_there_is_refused(words, reason):
    """These were once generated as if the number had not been said."""
    assert reason in refused(words)


@pytest.mark.parametrize("counting, value, reason", [
    ("Count products with Sensor 1. Turn on the lamp after 5 products.", 3, "only bring it back to zero"),
    ("Count down from 8 with Sensor 1. When the count reaches zero, turn on the lamp.", 5, "only bring it back to 8"),
    ("Count down from 8 with Sensor 1. When the count reaches zero, turn on the lamp.", 0, "only bring it back to 8"),
])
def test_14_a_reset_to_another_number_is_refused(counting, value, reason):
    result = process_text(f"{counting} Set the counter to {value} when Reset is pressed.")
    assert reason in result["ir_validation"]["withheld"]["INDICATOR_LAMP"]
    assert not [r for r in result["program"]["rungs"] if r["outputs"][0]["name"] == "INDICATOR_LAMP"]


def test_14_a_reset_to_the_first_number_is_an_ordinary_reset(plc):
    p = plc("Count products with Sensor 1. Turn on the lamp after 2 products. Set the counter to 0 when Reset is pressed.")
    p.press("SENSOR_1")
    p.press("RESET_BUTTON")
    assert p.press("SENSOR_1") == set() and p.press("SENSOR_1") == {"INDICATOR_LAMP"}


def test_14_reset_sets_the_count_back_at_any_moment(plc):
    p = plc(COUNT_UP)
    p.press("START_BUTTON")
    for _ in range(7):
        p.press("SENSOR_1")
    p.run(RESET_BUTTON=True)
    assert p.pins("CTR1")["CV"] == 0 and p.state("CTR1") == "RESET"
    assert p.press("SENSOR_1") == {"CONVEYOR"} and p.pins("CTR1")["CV"] == 0, "nothing is counted while it is held"
    p.run(RESET_BUTTON=False)
    for _ in range(9):
        assert p.press("SENSOR_1") == {"CONVEYOR"}
    assert p.press("SENSOR_1") == set()
    p.press("RESET_BUTTON")
    assert p.run() == set() and p.press("START_BUTTON") == {"CONVEYOR"}


def test_14_only_the_named_counter_is_reset(plc):
    p = plc("Count products with Sensor 1. Count boxes with Sensor 2. After 3 products turn on Lamp 1. After 2 boxes turn on "
            "Lamp 2. Reset the box counter when Reset is pressed. Reset the product counter when Sensor 3 is active.")
    products, boxes = (t["id"] for t in p.result["timers_counters"])
    p.press("SENSOR_1")
    p.press("SENSOR_2")
    p.press("RESET_BUTTON")
    assert (p.pins(products)["CV"], p.pins(boxes)["CV"]) == (1, 0)


def test_15_a_sensor_that_stays_on_counts_once(plc):
    p = plc(COUNT_UP)
    p.press("START_BUTTON")
    p.run(120, SENSOR_1=True)
    assert p.pins("CTR1")["CV"] == 1
    assert p.run(SENSOR_1=False) == {"CONVEYOR"} and p.pins("CTR1")["CV"] == 1
    p.run(SENSOR_1=True)
    assert p.pins("CTR1")["CV"] == 2


def test_15_a_product_in_front_of_the_sensor_during_the_reset_is_not_counted_again(plc):
    p = plc(COUNT_UP)
    p.run(SENSOR_1=True)
    p.press("RESET_BUTTON")
    p.run(5)
    assert p.pins("CTR1")["CV"] == 0


def test_16_one_event_is_counted_once_and_a_reset_in_the_same_scan_wins(plc):
    p = plc(COUNT_UP)
    for _ in range(3):
        p.scan(SENSOR_1=True)
    assert p.pins("CTR1")["CV"] == 1
    p.scan(SENSOR_1=False)
    p.scan(SENSOR_1=True, RESET_BUTTON=True)
    p.scan(RESET_BUTTON=False)
    assert p.pins("CTR1")["CV"] == 0


def test_16_the_same_count_said_twice_is_one_counter(plc):
    p = plc("Count every product detected by Sensor 1. After 5 products turn on Lamp 1. After 5 products turn on Lamp 2. "
            "Reset the counter when Reset is pressed.")
    row, = p.result["timers_counters"]
    assert row["outputs"] == ["INDICATOR_LAMP_1", "INDICATOR_LAMP_2"]
    for _ in range(4):
        assert p.press("SENSOR_1") == set()
    assert p.press("SENSOR_1") == {"INDICATOR_LAMP_1", "INDICATOR_LAMP_2"}


def test_16_more_than_five_is_six(plc):
    p = plc("Count products with Sensor 1. Start the alarm after more than 5 products.")
    assert [p.press("SENSOR_1") for _ in range(6)] == [set()] * 5 + [{"ALARM"}]


def test_16_two_counts_of_the_same_sensor_do_not_disturb_each_other(plc):
    p = plc("Count products with Sensor 1. After 3 products start the fan. After 5 products stop the fan. "
            "Reset the counter when Reset is pressed.")
    assert blocks(p.result) == [("CTU", 3), ("CTU", 5)]
    seen = [p.press("SENSOR_1") for _ in range(6)]
    assert seen == [set(), set(), {"FAN"}, {"FAN"}, set(), set()]
    assert p.press("RESET_BUTTON") == set() and p.pins("CTR2")["CV"] == 0


# ── 17 and 18: together in a sequence ──

@pytest.mark.parametrize("counting", [
    "Decrease the count for every product detected by Sensor 3. Start with a count of 4.",
    "For each product at Sensor 3, count up by one.",
    "Increase the count for each part detected by Sensor 3.",
])
def test_16_counting_every_product_does_not_repeat_a_sequence(plc, counting):
    """'for every product' was once read as 'repeat the sequence for every product'."""
    end = "zero" if "Decrease" in counting else "4"
    p = plc("Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start Motor 2. After 5 seconds, stop Motor 2. "
            f"Press Stop to stop everything. {counting} When the count reaches {end}, turn on the lamp.")
    p.press("START_BUTTON")
    assert p.run(4.7) == {"MOTOR_1"} and p.run(0.8) == {"MOTOR_2"} and p.run(5) == set() and p.run(30) == set()
    assert [p.press("SENSOR_3") for _ in range(4)] == [set()] * 3 + [{"INDICATOR_LAMP"}]


def test_16_a_repeated_sequence_can_be_asked_for_in_so_many_words(plc):
    p = plc("Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start Motor 2. After 5 seconds, stop Motor 2. "
            "Press Stop to stop everything. Repeat this for every product.")
    p.press("START_BUTTON")
    assert p.run(4.7) == {"MOTOR_1"} and p.run(0.8) == {"MOTOR_2"} and p.run(5) == {"MOTOR_1"}


FILLING = ("Press Start to start the conveyor. After Sensor 1 has counted 3 boxes, stop the conveyor and extend the cylinder. "
           "After 4 seconds, retract the cylinder. Press Stop to stop everything.")


def test_17_a_timer_and_a_counter_in_one_sequence(plc):
    p = plc(FILLING)
    counter, timer = (next(t["id"] for t in p.result["timers_counters"] if t["kind"] == k) for k in ("COUNTER", "TIMER"))
    assert p.block(counter)["step"] == "SEQ1_STEP1" and p.block(timer)["step"] == "SEQ1_STEP2"
    for _ in range(4):
        p.press("SENSOR_1")
    assert p.pins(counter)["CV"] == 0 and p.state(counter) == "RESET", "it counts only during its step"
    assert p.press("START_BUTTON") == {"CONVEYOR"} and p.state(counter) == "IDLE"
    p.press("SENSOR_1")
    assert p.press("SENSOR_1") == {"CONVEYOR"} and (p.state(counter), p.state(timer)) == ("RUNNING", "IDLE")
    assert p.press("SENSOR_1") == {"CYLINDER"} and (p.state(counter), p.state(timer)) == ("RESET", "RUNNING")
    assert p.run(3.7) == {"CYLINDER"} and p.run(0.5) == set()


def test_17_a_count_starts_a_sequence_that_can_be_stopped(plc):
    p = plc("Count 3 parts with Sensor 1, then run Motor 1 for 3 seconds, then run Motor 2 for 3 seconds. "
            "Press Stop to stop everything. Reset the counter when Reset is pressed.")
    assert [p.press("SENSOR_1") for _ in range(3)] == [set(), set(), {"MOTOR_1"}]
    assert p.run(2.7) == {"MOTOR_1"} and p.run(0.6) == {"MOTOR_2"} and p.press("STOP_BUTTON") == set() and p.run(9) == set()
    assert p.press("SENSOR_1") == set(), "the count is reached already, and only the reset sets it back"
    p.press("RESET_BUTTON")
    assert [p.press("SENSOR_1") for _ in range(3)] == [set(), set(), {"MOTOR_1"}]


def test_17_a_delay_after_a_count(plc):
    p = plc("Turn on the fan 4 seconds after 2 products have been counted by Sensor 1. Reset the counter when Reset is pressed.")
    p.press("SENSOR_1")
    assert p.run(9) == set() and p.state("TMR1") == "IDLE"
    p.press("SENSOR_1")
    assert p.state("TMR1") == "RUNNING" and p.run(3.7) == set() and p.run(0.5) == {"FAN"}
    assert p.press("RESET_BUTTON") == set() and (p.state("TMR1"), p.state("CTR1")) == ("IDLE", "IDLE")


@pytest.mark.parametrize("products, seconds", [(0, 0), (2, 0), (3, 0), (3, 2)])
def test_18_a_new_start_after_an_abort_begins_from_nothing(plc, products, seconds):
    p = plc(FILLING)
    p.press("START_BUTTON")
    for _ in range(products):
        p.press("SENSOR_1")
    p.run(seconds)
    assert p.press("STOP_BUTTON") == set()
    assert {t["kind"]: p.state(t["id"]) for t in p.result["timers_counters"]} == {"COUNTER": "RESET", "TIMER": "IDLE"}
    assert p.run(20) == set()
    assert p.press("START_BUTTON") == {"CONVEYOR"}
    assert [p.press("SENSOR_1") for _ in range(3)] == [{"CONVEYOR"}, {"CONVEYOR"}, {"CYLINDER"}]
    assert p.run(3.7) == {"CYLINDER"} and p.run(0.5) == set()


TWO_BATCHES = ("Press Start to run Motor 1. After 3 products are detected by Sensor 1, start Motor 2 and stop Motor 1. After {} "
               "products are detected by Sensor 1, stop Motor 2. Press Stop to stop everything.")


def test_17_another_three_products_have_their_own_counter(plc):
    p = plc(TWO_BATCHES.format("another 3"))
    assert [(t["id"], t["type"], t["preset"], t["step"]) for t in p.result["timers_counters"]] == [
        ("CTR1", "CTU", 3, "SEQ1_STEP1"), ("CTR2", "CTU", 3, "SEQ1_STEP2")]
    p.press("START_BUTTON")
    assert [p.press("SENSOR_1") for _ in range(6)] == [{"MOTOR_1"}] * 2 + [{"MOTOR_2"}] * 3 + [set()]


def test_17_a_total_that_could_go_on_or_begin_again_is_refused():
    assert "goes on from the count of 3 or begins again" in str(
        process_text(TWO_BATCHES.format("5"))["ir_validation"]["withheld"]["MOTOR_2"])


KEPT = ("Press Start to run the conveyor. Count each bottle detected by the bottle sensor. After 3 bottles, stop the conveyor{lamp}. "
        "When Reset is pressed, reset the count{off}. ")


@pytest.mark.parametrize("stop", ["The Stop button stops everything but keeps the count.", "Press Stop to stop the conveyor and keep the count.",
                                  "Press Stop to stop everything. The count stays."])
def test_17_a_count_that_must_be_kept_is_kept_in_a_sequence(plc, stop):
    """A step counts from zero, so the bottles before Stop would be forgotten. See also `test_keep_count`."""
    p = plc(KEPT.format(lamp=" and turn on the lamp", off=" and turn off the lamp") + stop)
    p.press("START_BUTTON")
    assert [p.press("SENSOR") for _ in range(2)] == [{"CONVEYOR"}] * 2 and p.press("STOP_BUTTON") == set()
    assert p.press("START_BUTTON") == {"CONVEYOR"} and p.press("SENSOR") == {"INDICATOR_LAMP"}  # the third bottle


def test_17_a_count_outside_of_a_sequence_is_kept(plc):
    p = plc(KEPT.format(lamp="", off="") + "The Stop button stops everything but keeps the count.")
    p.press("START_BUTTON")
    assert [p.press("SENSOR") for _ in range(2)] == [{"CONVEYOR"}] * 2 and p.press("STOP_BUTTON") == set()
    assert p.press("START_BUTTON") == {"CONVEYOR"} and p.press("SENSOR") == set()  # the third bottle


def test_17_a_count_that_belongs_to_no_step_is_not_said_to_begin_again(plc):
    """Motor and lamp need no step bits, so the count goes on whatever the motor does. The texts have to say the same."""
    p = plc(f"{AFTER_THE_MOTOR} Count products with Sensor 1. After the motor starts and after 5 products, turn on the lamp.")
    assert not any("begins at zero each time" in i["message"] for i in p.result["program"]["issues"])
    row, = p.result["timers_counters"]
    assert row["step"] is None and "does not change the count" in row["interruption"]
    for _ in range(3):
        p.press("SENSOR_1")
    p.press("START_BUTTON")
    assert p.pins("CTR1")["CV"] == 3 and p.press("SENSOR_1") == {"MOTOR"} and p.press("SENSOR_1") == {"MOTOR", "INDICATOR_LAMP"}


def test_18_a_restart_by_reset_is_reported_and_not_ignored():
    result = process_text(FILLING + " Reset restarts the sequence.")
    assert any(i["severity"] == "error" and "RESET_BUTTON does not restart the sequence" in i["message"]
               for i in result["program"]["issues"])


# ── Refused until Problem 9, because every block could only drive one output directly ──

def test_a_count_that_stops_something(plc):
    p = plc("Count 5 pieces with Sensor 1 then stop the conveyor. Start the conveyor when Start is pressed and keep it running.")
    p.press("START_BUTTON")
    assert [p.press("SENSOR_1") for _ in range(5)] == [{"CONVEYOR"}] * 4 + [set()]
    assert any("cannot start again after 5 counts" in i["message"] for i in p.result["program"]["issues"])


def test_a_count_or_a_button(plc):
    """Unlike "at Sensor 1 or Sensor 2", the button counts nothing."""
    p = plc("Start the conveyor when Start is pressed. Stop the conveyor after 3 parts at Sensor 1 or the stop button. "
            "Reset the counter when Reset is pressed.")
    assert p.press("START_BUTTON") == {"CONVEYOR"} and p.press("STOP_BUTTON") == set()
    p.press("START_BUTTON")
    assert p.press("SENSOR_1") == p.press("SENSOR_1") == {"CONVEYOR"} and p.press("SENSOR_1") == set()


def test_a_count_for_two_devices(plc):
    p = plc("Count 3 pieces with Sensor 1 then turn on the lamp and the fan.")
    assert [p.press("SENSOR_1") for _ in range(3)] == [set(), set(), {"INDICATOR_LAMP", "FAN"}]


def test_a_stop_during_a_pulse(plc):
    p = plc("Turn on the alarm with a 2 second pulse when Sensor 1 is active. Stop the alarm when Stop is pressed.")
    assert p.press("SENSOR_1") == {"ALARM"} and p.press("STOP_BUTTON") == set() and p.run(5) == set()
    p.press("SENSOR_1")
    assert p.run(1.7) == {"ALARM"} and p.run(0.6) == set()


def test_a_count_down_that_leads_to_the_next_step(plc):
    p = plc("Count down 3 pieces with Sensor 1 then turn on the lamp.")
    assert [p.press("SENSOR_1") for _ in range(3)] == [set(), set(), {"INDICATOR_LAMP"}]


# ── A signal that has to last ──

HELD_START = "Start the motor when Start is held for 3 seconds. Stop the motor when Stop is pressed."
HELD_STOP = "Start the pump when Start is pressed. Stop the pump when Stop is held for 3 seconds."


def test_a_signal_that_has_to_last_is_measured_itself(plc):
    p = plc("If Sensor 1 has been active for 10 seconds, turn on the alarm. Turn off the alarm when Reset is pressed.")
    timer = p.block("TMR1")
    assert (timer["type"], timer["preset"], timer["enable"], timer["outputs"]) == ("TON", 10.0, "SENSOR_1", ["ALARM"])
    assert p.run(9, SENSOR_1=True) == set() and p.state("TMR1") == "RUNNING"
    assert p.run(0.2, SENSOR_1=False) == set() and p.state("TMR1") == "IDLE" and p.pins("TMR1")["ET"] == 0
    assert p.run(9.7, SENSOR_1=True) == set(), "the first nine seconds must not count"
    assert p.run(0.6) == {"ALARM"} and p.state("TMR1") == "DONE"
    assert p.run(5, SENSOR_1=False) == {"ALARM"} and p.press("RESET_BUTTON") == set()


def test_a_short_press_does_not_replace_a_long_one(plc):
    p = plc(HELD_START)
    p.press("START_BUTTON")
    assert p.run(10) == set()
    assert p.run(2.7, START_BUTTON=True) == set() and p.run(0.6) == {"MOTOR"}
    assert p.run(5, START_BUTTON=False) == {"MOTOR"} and p.press("STOP_BUTTON") == set()

    p = plc(HELD_STOP)
    assert p.press("START_BUTTON") == {"PUMP"} and p.press("STOP_BUTTON") == {"PUMP"}
    assert p.run(10) == {"PUMP"}
    assert p.run(2.7, STOP_BUTTON=True) == {"PUMP"} and p.run(0.6) == set()


def test_two_signals_have_to_last_together(plc):
    p = plc("When Sensor 1 and Sensor 2 have been active for 4 seconds, turn on the lamp. Turn off the lamp when Reset is pressed.")
    assert p.run(3, SENSOR_1=True) == set() and p.run(3.7, SENSOR_2=True) == set()
    assert p.run(0.6) == {"INDICATOR_LAMP"}


def test_equal_times_of_the_same_signal_are_two_timers(plc):
    p = plc("Turn on Lamp 1 when Sensor 1 has been active for 5 seconds. Turn on Lamp 2 when Sensor 1 has been active for 5 seconds.")
    assert [(t["id"], t["outputs"]) for t in p.result["timers_counters"]] == [
        ("TMR1", ["INDICATOR_LAMP_1"]), ("TMR2", ["INDICATOR_LAMP_2"])]
    assert p.run(4.7, SENSOR_1=True) == set() and p.run(0.6) == {"INDICATOR_LAMP_1", "INDICATOR_LAMP_2"}


def test_one_lasting_signal_for_two_devices_is_one_timer(plc):
    p = plc("Start the conveyor when Start is pressed. When Sensor 1 has been active for 3 seconds, stop the conveyor and start the fan. "
            "Stop everything when Stop is pressed.")
    assert blocks(p.result) == [("TON", 3.0)]
    p.press("START_BUTTON")
    assert p.run(2.7, SENSOR_1=True) == {"CONVEYOR"} and p.run(0.6) == {"FAN"}
    assert p.press("STOP_BUTTON") == set()


# ── A wait between two steps, and two commands in one sentence ──

def test_a_wait_after_a_stop_does_not_delay_the_stop(plc):
    p = plc("Press Start to run the conveyor. When Sensor 1 is active, stop the conveyor and wait 2 seconds, then extend the cylinder. "
            "Stop cancels everything.")
    assert p.press("START_BUTTON") == {"CONVEYOR"}
    assert p.press("SENSOR_1") == set() and p.run(1.5) == set() and p.run(0.8) == {"CYLINDER"}
    assert p.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("text", [
    "Turn on the lamp when Start is pressed and wait 5 seconds.",
    "Start the conveyor with Start. Stop the conveyor and wait 5 seconds.",
    "Start the conveyor with Start. Stop the conveyor when Sensor 1 is active and wait 5 seconds.",
])
def test_a_wait_with_nothing_after_it_delays_nothing(text):
    result = process_text(text)
    assert not result["timers_counters"] and result["ir_validation"]["status"] != "valid"
    assert any("Nothing follows this wait" in i["suggestion"] for i in result["program"]["issues"])


def test_a_time_or_a_button_stops_it_whichever_comes_first(plc):
    p = plc("Turn on the heater when Start is pressed. Turn it off 2 minutes later or when Stop is pressed.")
    p.press("START_BUTTON")
    assert p.run(119) == {"HEATER"} and p.run(1.6) == set()
    assert p.press("START_BUTTON") == {"HEATER"} and p.press("STOP_BUTTON") == set()


def test_a_chain_told_in_one_sentence_has_a_timer_for_each_link(plc):
    p = plc("Start Motor 1 with Start. Motor 2 starts 2 seconds after Motor 1, and Motor 3 starts 4 seconds after Motor 2. "
            "Stop switches all motors off.")
    assert blocks(p.result) == [("TON", 2.0), ("TON", 4.0)]
    assert p.press("START_BUTTON") == {"MOTOR_1"} and p.run(2.3) == {"MOTOR_1", "MOTOR_2"}
    assert p.run(3.4) == {"MOTOR_1", "MOTOR_2"} and p.run(1) == {"MOTOR_1", "MOTOR_2", "MOTOR_3"}
    assert p.press("STOP_BUTTON") == set()


def test_two_counts_in_one_sentence(plc):
    p = plc("Sensor 1 counts boxes and Sensor 2 counts bottles. Turn on Lamp 1 after 2 boxes and Lamp 2 after 3 bottles. "
            "Reset both counters when Reset is pressed.")
    assert [(t["enable"], t["preset"], t["outputs"]) for t in p.result["timers_counters"]] == [
        ("SENSOR_1", 2.0, ["INDICATOR_LAMP_1"]), ("SENSOR_2", 3.0, ["INDICATOR_LAMP_2"])]


@pytest.mark.parametrize("text", [
    "When Start is pressed, run the pump for 5 seconds and then start the conveyor. Stop stops everything.",
    "When Start is pressed, run the pump for 5 seconds, then start the conveyor. Stop stops everything.",
    "When Start is pressed, the pump runs for 5 seconds and then the conveyor starts. Stop stops everything.",
    "When Start is pressed, run the pump for 5 seconds before starting the conveyor. Stop stops everything.",
    "When Start is pressed, start the pump and keep it running for 5 seconds and then start the conveyor. Stop stops everything.",
    "When Start is pressed, run the pump for 5 seconds and then stop the pump and start the conveyor. Stop stops everything.",
])
def test_what_follows_a_run_begins_at_its_end(plc, text):
    """"Run A for 5 seconds and then start B" started both at once, because only a comma made the time belong to A alone."""
    p = plc(text)
    assert p.press("START_BUTTON") == {"PUMP"} and p.run(4.6) == {"PUMP"}
    assert p.run(0.8) == {"CONVEYOR"} and p.run(9) == {"CONVEYOR"}
    assert p.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("begin, button", [("When Start is pressed", "START_BUTTON"), ("When Sensor 2 is active", "SENSOR_2")])
def test_a_then_inside_a_sentence_does_not_tie_it_to_the_one_before(plc, begin, button):
    p = plc(f"Turn on the fan when Sensor 1 is active. {begin}, run the pump for 5 seconds and then start the conveyor.")
    assert p.press(button) == {"PUMP"} and p.run(5.4) == {"CONVEYOR"}
    assert p.run(0.2, SENSOR_1=True) == {"CONVEYOR", "FAN"}


def test_ending_a_run_early_does_not_stop_another_device(plc):
    p = plc("Start Motor 1 when Sensor 1 is active. When Start is pressed run the pump for 6 seconds. "
            "Pressing Stop ends it early by stopping the pump.")
    assert p.run(0.2, SENSOR_1=True) == {"MOTOR_1"} and p.press("START_BUTTON") == {"MOTOR_1", "PUMP"}
    assert p.run(0.2, STOP_BUTTON=True) == {"MOTOR_1"}, "Stop only ends the run of the pump"


def test_a_chain_of_runs_in_one_sentence(plc):
    p = plc("When Start is pressed, run the pump for 5 seconds and then the fan for 3 seconds and then start the conveyor. "
            "Stop stops everything.")
    assert p.press("START_BUTTON") == {"PUMP"} and p.run(5.4) == {"FAN"} and p.run(2.4) == {"FAN"} and p.run(1) == {"CONVEYOR"}
    p.press("STOP_BUTTON")
    assert p.press("START_BUTTON") == {"PUMP"} and p.press("STOP_BUTTON") == set() and p.run(10) == set()


def test_a_run_that_is_said_to_end_is_stopped_once(plc):
    p = plc("When Start is pressed, run the pump for 5 seconds and then stop it.")
    assert len(p.result["timers_counters"]) == 1
    assert p.press("START_BUTTON") == {"PUMP"} and p.run(4.6) == {"PUMP"} and p.run(0.8) == set()


@pytest.mark.parametrize("words", ["stop Motor 1 immediately and Motor 2 after 4 seconds", "stop Motor 1 at once and Motor 2 4 seconds later"])
def test_one_stops_at_once_and_the_other_later(plc, words):
    p = plc(f"When Stop is pressed, {words}. Start Motor 1 and Motor 2 when Start is pressed.")
    assert blocks(p.result) == [("TOF", 4.0)]
    assert p.press("START_BUTTON") == {"MOTOR_1", "MOTOR_2"} and p.press("STOP_BUTTON") == {"MOTOR_2"}
    assert p.run(3.6) == {"MOTOR_2"} and p.run(0.8) == set()


@pytest.mark.parametrize("words", [
    "10 minutes after the fan has started, stop it", "When the fan has run for ten minutes, stop it", "Stop the fan 10 minutes after it has started"])
def test_it_is_the_device_that_the_sentence_is_about(plc, words):
    p = plc(f"Start the pump when Sensor 1 is active. Start the fan when Start is pressed. {words}.")
    assert p.press("START_BUTTON") == {"FAN"} and p.run(598) == {"FAN"} and p.run(3) == set()


@pytest.mark.parametrize("words", ["Hold Start for 2 seconds to start the pump", "Press and hold Start for 2 seconds to start the pump"])
def test_a_button_to_hold(plc, words):
    p = plc(f"{words}. Press Stop to stop the pump.")
    p.press("START_BUTTON")
    assert p.run(5) == set() and p.run(1.7, START_BUTTON=True) == set() and p.run(0.6) == {"PUMP"}
    assert p.run(1, START_BUTTON=False) == {"PUMP"} and p.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("words", [
    "Momentarily pressing Start runs the pump", "Briefly press Start to run the pump", "When Start is pressed briefly, start the pump"])
def test_how_a_button_is_pressed_is_no_duration(plc, words):
    p = plc(f"{words}. Stop turns the pump off.")
    assert p.press("START_BUTTON") == {"PUMP"} and p.press("STOP_BUTTON") == set()


# ── What a button does ──

@pytest.mark.parametrize("on, off, device", [
    ("Pressing Start opens the valve", "Pressing Stop closes it", "SOLENOID"),
    ("Start opens the valve", "Stop closes it", "SOLENOID"),
    ("Pressing Start starts the motor", "Pressing Stop stops it", "MOTOR"),
    ("By pressing Start, the motor starts", "By pressing Stop, it stops", "MOTOR"),
    ("The start button extends the cylinder", "The stop button retracts it", "CYLINDER"),
])
def test_what_a_button_does_to_a_device_is_not_the_state_of_the_button(plc, on, off, device):
    """'closes' and 'opens' are also said of contacts: Stop would have opened the valve instead of closing it."""
    p = plc(f"{on}. {off}.")
    assert p.run(1) == set() and p.press("STOP_BUTTON") == set()
    assert p.press("START_BUTTON") == {device} and p.run(2) == {device}
    assert p.press("STOP_BUTTON") == set() and p.run(2) == set()


def test_on_with_one_button_and_off_with_another(plc):
    p = plc("Turn on the lamp with Start and off with Stop.")
    assert p.press("START_BUTTON") == {"INDICATOR_LAMP"} and p.press("STOP_BUTTON") == set()


def test_stop_turns_off_both(plc):
    p = plc("When Start is pressed, turn on the lamp, and 6 seconds later turn on the heater. Stop turns off both.")
    assert p.press("START_BUTTON") == {"INDICATOR_LAMP"} and p.run(6.3) == {"HEATER", "INDICATOR_LAMP"}
    assert p.press("STOP_BUTTON") == set()
    p.press("START_BUTTON")
    assert p.press("STOP_BUTTON") == set() and p.run(10) == set()


# ── More ways to say a count ──

@pytest.mark.parametrize("text, block", [
    ("On the 4th press of Start, turn on the lamp. Reset the counter when Reset is pressed.", ("CTU", 4.0)),
    ("The counter starts at 3 and goes down by one whenever Sensor 1 detects a part. The lamp comes on at zero. Reset loads the counter again.",
     ("CTD", 3.0)),
    ("With the 4th part at Sensor 1, turn on the lamp. Reset the counter when Reset is pressed.", ("CTU", 4.0)),
    ("Turn on the lamp when Sensor 1 is triggered for the third time. Reset the counter when Reset is pressed.", ("CTU", 3.0)),
    ("Count down from 5 each time Sensor 1 sees a box. At zero, turn on the lamp. Reset reloads the counter.", ("CTD", 5.0)),
    ("Begin with 6 and count down by one for each part at Sensor 1. When nothing is left, turn on the lamp. Reset the counter with Reset.",
     ("CTD", 6.0)),
])
def test_counts_said_in_other_words(plc, text, block):
    p = plc(text)
    assert blocks(p.result) == [block]
    counted = p.block("CTR1")["enable"]
    for _ in range(int(block[1]) - 1):
        assert p.press(counted) == set()
    assert p.press(counted) == {"INDICATOR_LAMP"} and p.press("RESET_BUTTON") == set()


# ── What is not offered ──

@pytest.mark.parametrize("text, reason", [
    ("Count up with Sensor 1 and count down with Sensor 2. Turn on the lamp when the count reaches 10.", "up/down counter (CTUD)"),
    ("Start the conveyor when Start is pressed. Count products with Sensor 1. Stop the conveyor every 10 products.", "starts again by itself"),
    ("Count every product detected by Sensor 1 or Sensor 2. Stop the conveyor after 10 products.", "more than one signal"),
    ("Turn on the lamp after 5 seconds and 3 products detected by Sensor 1.", "Say which comes first"),
    ("Stop the conveyor after 10 products. Start the conveyor when Start is pressed.", "Nothing says what counts"),
    ("Count products with Sensor 1. Turn on the lamp after some products.", "gives no number"),
    ("Count products with Sensor 1. Turn on the lamp after 2.5 products.", "no whole number"),
    ("Count products with Sensor 1. Turn on the lamp after 50000 products.", "at most 32767"),
    ("Turn on the lamp every 10 seconds.", ""),
    ("Count products at Sensor 1 upwards and at Sensor 2 downwards. When the count is 10, turn on the lamp.", "up/down counter (CTUD)"),
    ("Turn on the lamp when Sensor 1 or Sensor 2 has counted 10 parts together.", "a counter counts one signal"),
    ("Turn on the lamp when 10 parts have been counted by Sensor 1 and Sensor 2.", "a counter counts one signal"),
    ("After 10 parts at Sensor 1 or Sensor 2, turn on the lamp.", "a counter counts one signal"),
    ("Each time 10 bottles have passed Sensor 1, pulse the cylinder for 1 second.", "starts again by itself"),
    ("Turn on the pump every morning for 10 minutes.", "a time of the calendar"),
    ("Turn on the lamp at night.", "'at night' does not refer to a known device"),
    ("Start the pump without pressure.", "'without pressure' does not refer to a known device"),
    ("When Start is pressed run the motor for 10 seconds. While Sensor 1 is on, the time should stand still.", "needs a retentive timer"),
    ("When Sensor 1 has been active for some time, turn on the lamp.", "gives no duration"),
    ("Start the pump shortly after Start is pressed.", "'shortly' gives no duration"),
    ("Turn on the lamp briefly when Sensor 1 is active.", "'briefly' gives no duration"),
    ("Keep the elapsed time of the timer when Sensor 1 goes off. Turn on the lamp 10 seconds after Sensor 1 is active.", "needs a retentive timer"),
    ("Accumulate the running time of the motor and turn on the lamp after 100 hours. The motor runs while Sensor 1 is on.", "needs a retentive timer"),
])
def test_unsupported_or_unclear_requests_are_refused_with_the_reason(text, reason):
    assert reason in refused(text)


@pytest.mark.parametrize("words", ["above the door", "at full speed", "at once", "without delay", "at the exit"])
def test_places_and_manners_are_no_conditions(plc, words):
    p = plc(f"When Start is pressed, turn on the lamp {words}. Stop turns it off.")
    assert not p.result["timers_counters"]
    assert p.press("START_BUTTON") == {"INDICATOR_LAMP"} and p.press("STOP_BUTTON") == set()


def test_a_delay_that_begins_with_nothing_is_refused():
    def asked(text: str) -> bool:
        result = process_text(text)
        found = any(i["message"].startswith("What starts the 3 seconds") and i["severity"] == "error" for i in result["program"]["issues"])
        assert found != bool(result["program"]["rungs"]), "a question or a ladder, never both"
        return found
    assert asked("Turn on the alarm after 3 seconds.")
    assert not asked("Turn on the alarm 3 seconds after Start is pressed.")


def test_an_unclear_reset_of_an_off_delay_is_refused():
    result = process_text(LATE + " Reset the timer when Reset is pressed.")
    assert "not clear what resetting the delay" in result["ir_validation"]["withheld"]["MOTOR_1"]


def test_two_late_stops_are_refused():
    result = process_text("Start the pump when Start is pressed. Stop the pump 5 seconds after Sensor 1 turns on. "
                          "Stop the pump 3 seconds after Sensor 2 turns on.")
    assert "more than one delayed stop" in result["ir_validation"]["withheld"]["PUMP"]


# ── Without power ──

def test_a_count_is_only_kept_without_power_if_it_was_asked_for(plc):
    p = plc(COUNT_UP)
    for _ in range(4):
        p.press("SENSOR_1")
    p.power_cycle()
    p.run()
    assert p.pins("CTR1")["CV"] == 0 and not p.block("CTR1")["retain"]
    p = plc(COUNT_UP + " Keep the count after a power failure.")
    for _ in range(4):
        p.press("SENSOR_1")
    p.power_cycle()
    p.run()
    assert p.pins("CTR1")["CV"] == 4 and p.block("CTR1")["retain"]


def test_a_down_counter_cannot_be_kept_without_power():
    result = process_text(COUNT_DOWN + " Keep the count after a power failure.")
    assert any(i["severity"] == "error" and "is not kept without power" in i["message"] for i in result["program"]["issues"])
    assert not any(t["retain"] for t in result["timers_counters"])


def test_the_time_of_a_timer_is_not_kept_without_power():
    p = Program(ON_DELAY)
    p.press("START_BUTTON")
    p.run(4)
    p.power_cycle()
    assert p.run(3) == set() and p.state("TMR1") == "IDLE"


# ── Wrong timers and counters must be found before a ladder is drawn ──

LATE_AND_AT_ONCE = LATE + " Stop Motor 1 immediately when Sensor 3 is active."
SHARED_COUNT = "Count 3 pieces with Sensor 1 then turn on the lamp and the fan."


def without(kind: BlockKind):
    return lambda e: tuple(b for b in e.blocks if b.kind != kind)


FAULTS = {
    "wrong time": (ON_DELAY, on_target("MOTOR_2", timer=lambda e: e.timer.model_copy(update={"preset": 6.0})), "does not wait for the delay"),
    "wrong type": (ON_DELAY, on_target("MOTOR_2", timer=lambda e: e.timer.model_copy(update={"type": TimerType.TOF})), "does not wait for the delay"),
    "late stop at once": (LATE, on_target("MOTOR_1", timer=None), "does not wait for the delay"),
    "immediate stop missing": (LATE_AND_AT_ONCE, on_target("MOTOR_1", blocks=without(BlockKind.STOP)), "a stop does not switch it off at once"),
    "time not looked at": (LATE_AND_AT_ONCE, on_target("MOTOR_1", blocks=without(BlockKind.TIME)), "does not wait for the delay"),
    "run-on not held": (LATE_AND_AT_ONCE, on_target("MOTOR_1", held=False), "would stop before its time is over"),
    "wrong number": (SHARED_COUNT, on_target("CTR1_Q", counter=lambda e: e.counter.model_copy(update={"preset": 4})), "does not wait for the count"),
    "count bypassed": (SHARED_COUNT, on_target("FAN", start=Device(id="SENSOR_1")), "without its start condition"),
    "counter missing": (SHARED_COUNT, on_target("CTR1_Q", counter=None), "CTR1.DONE, which does not exist"),
    "sensor instead of count": (SHARED_COUNT, lambda e: e.model_copy(update={"counter": None}) if e.counter else on_target(
        e.target, start=Device(id="SENSOR_1"))(e), "does not wait for the count"),
    "reset missing": (COUNT_UP, on_target("CTR1_Q", counter=lambda e: e.counter.model_copy(update={"reset": None})), "does not set its counter back"),
    "lasting time wrong": (HELD_STOP, on_target("TMR1_Q", timer=lambda e: e.timer.model_copy(update={"preset": 2.0})), "does not wait for the time"),
    "lasting time stored": (HELD_STOP, on_target("TMR1_Q", held=True), "does not measure how long STOP_BUTTON lasts"),
    "lasting time of another signal": (HELD_STOP, on_target("TMR1_Q", start=Device(id="START_BUTTON")), "does not measure how long STOP_BUTTON lasts"),
    "lasting time bypassed": (HELD_STOP, on_target("PUMP", blocks=lambda e: tuple(
        b.model_copy(update={"when": Device(id="STOP_BUTTON")}) for b in e.blocks)), "would stay off although it should be on"),
    "down counter never loaded": (COUNT_DOWN, lambda e: e.counter and e.model_copy(update={
        "counter": e.counter.model_copy(update={"reset": Device(id="RESET_BUTTON")})}), "finished before it is loaded"),
}


@pytest.mark.parametrize("text", [ON_DELAY, LATE, LATE_AND_AT_ONCE, SHARED_COUNT, COUNT_UP, COUNT_DOWN, HELD_START, HELD_STOP])
def test_correct_blocks_pass(text):
    assert checked_equations(text) == {}


@pytest.mark.parametrize("fault", FAULTS)
def test_damaged_blocks_are_rejected(fault):
    text, change, reason = FAULTS[fault]
    failures = checked_equations(text, change)
    assert failures, "the damaged logic was accepted"
    assert all(reason in why for why, _ in failures.values()), failures


# ── The table as a whole ──

def every_case() -> list[tuple[str, list[str]]]:
    from pathlib import Path
    return [(text, expected) for _, text, expected in read(
        Path(__file__).with_name("timer_dataset.txt").read_text(encoding="utf-8"))]


def test_every_block_is_complete_and_belongs_to_one_operation():
    seen = 0
    for text, _ in every_case():
        result = process_text(text)
        rows = result["timers_counters"]
        drawn = [e for e in result["diagram"]["elements"] if e["type"] in ("timer", "counter")]
        assert len(rows) == len(drawn) == len({t["id"] for t in rows}) == len({t["address"] for t in rows}), text
        statements = {s["id"]: s["text"] for s in result["ir"]["statements"]}
        for t in rows:
            seen += 1
            assert t["preset"] > 0 and t["enable"] and t["starts"] and t["interruption"] and t["power_up"], (text, t)
            assert t["type"] in ("TON", "TOF", "TP", "CTU", "CTD")
            assert t["instructions"] and set(t["instructions"]) <= set(statements.values()), (text, t)
            # A timer serves two devices only if one sentence commands both.
            assert t["kind"] == "COUNTER" or len(t["outputs"]) == 1 or t["step"] or len(t["instructions"]) == 1, (text, t)
            assert t["kind"] == "COUNTER" or t["given"], (text, t)
            assert t["operations"] or not t["outputs"], (text, t)
    assert seen > 60


def test_exactly_one_state_holds_in_every_scan():
    """`Program.state` fails if the rules of the table overlap or leave a gap."""
    r = random.Random(9)
    for text, _ in r.sample(every_case(), 40):
        p = Program(text)
        inputs = [c["name"] for c in p.result["program"]["all_inputs"]]
        for _ in range(60):
            p.scan(r.choice([0.0, 0.1, 1.0, 5.0]), **{n: r.random() < 0.4 for n in r.sample(inputs, min(1, len(inputs)))})
            for t in p.result["timers_counters"]:
                assert p.state(t["id"]) in ("IDLE", "RUNNING", "DONE", "RESET")


@pytest.mark.parametrize("style", STYLES)
def test_random_signals_against_a_model_of_the_late_stop(style):
    """Start, a stop that comes 3 s late and one that acts at once, in any order, compared with what the words say."""
    r = random.Random(3)
    p = Program(LATE + " Stop Motor 1 immediately when Sensor 3 is active.", style)
    p.run()
    wanted, late, left = False, False, 0.0  # it runs; the stop has come; the time that is left
    for _ in range(3000):
        on = {n: r.random() < chance for n, chance in (("START_BUTTON", 0.05), ("STOP_BUTTON", 0.04), ("SENSOR_3", 0.02))}
        p.scan(0.1, **on)
        if on["SENSOR_3"]:
            wanted = late = False
        elif on["START_BUTTON"] and not on["STOP_BUTTON"]:
            wanted, late = True, False
        elif on["STOP_BUTTON"] and wanted and not late:
            late, left = True, 3.0
        elif wanted and late:
            left -= 0.1
            wanted = left > 1e-6
        assert ("MOTOR_1" in p.stored()) == wanted, (on, late, left)


# ── Reading ──

@pytest.mark.parametrize("text", ["Motor 1 runs", "unless Sensor 1 is active", "turn on 2 motors", "Sensor 1 detects an object",
                                  "for 10 minutes when Start is pressed"])
def test_other_numbers_are_no_counts(text):
    text = text.lower()
    inputs = [m.span() for m in re.finditer(r"sensor \d|\bstart\b", text)]
    outputs = [m.span() for m in re.finditer(r"motor \d", text)]
    assert not find_counts(text, inputs, outputs) and not find_counting(text, inputs, outputs)


def test_durations_are_found_once_each():
    text = "after 5 seconds start motor 2 and after another 1 minute 30 seconds stop it"
    assert [(text[d.start:d.end], d.seconds, d.more) for d in find_durations(text)] == [
        ("5 seconds", 5.0, False), ("1 minute 30 seconds", 90.0, True)]


@pytest.mark.parametrize("section", list("ABCDEFGHUVWXLT"))
def test_labelled_dataset(section):
    """No sentence may get a ladder that behaves differently from its label. Some are refused although they are possible."""
    from pathlib import Path
    cases = [c for c in read(Path(__file__).with_name("timer_dataset.txt").read_text(encoding="utf-8")) if c[0] == section]
    faults = {text: fault for _, text, expected in cases if (fault := check(text, expected, "SET_RESET"))}
    refusals = [t for t, f in faults.items() if f.startswith("REFUSED")]
    wrong = {t: f for t, f in faults.items() if t not in refusals}
    assert not wrong
    assert len(refusals) <= {"G": 1, "H": 1, "U": 2, "W": 4, "X": 7}.get(section, 0), refusals
