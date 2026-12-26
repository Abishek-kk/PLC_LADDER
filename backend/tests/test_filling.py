"""A valve must not open while the sensor that closes it is on. If it did, a tank would overflow as soon as its sensor is stuck.

A conveyor is the opposite: the last bottle still stands at the sensor, and only the conveyor can take it away. Every ladder runs in the
simulator, most of them with a tank that has a level. All of this is a simulation, no PLC is involved.
"""

import random
import re

import pytest

from plc.boolean_engine import BlockKind
from plc.expressions import Memory, StepActive, all_of, negate
from plc.expressions import Device
from plc.pipeline import process_text
from ladder_reader import Program
from test_boolean_logic import checked_equations, on_target
from test_ir import messages
from test_semantic_rules import style  # noqa: F401 - a fixture

REPEAT = " Repeat the cycle until Stop is pressed."
STOP = " Press Stop to stop everything."
TANK = ("When the Start button is pressed, open Valve 1. When Sensor 1 is active, close Valve 1 and start Motor 1. After 10 seconds, stop Motor 1 and "
        "open Valve 2. When Sensor 2 is active, close Valve 2. Repeat the cycle until the Stop button is pressed.")
BOTTLES = ("Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor and open Valve 1. After 3 seconds, close Valve 1 and run the "
           "conveyor." + REPEAT)
FILL, MIX, DRAIN = {"SOLENOID_1"}, {"MOTOR_1"}, {"SOLENOID_2"}


class Tank:
    """Valve 1 fills it in 8 s, Valve 2 empties it in 5 s. Sensor 1 is on from 80 % on, Sensor 2 when it is empty."""

    def __init__(self, text: str, style: str, level: float = 0.0):
        self.plc, self.level, self.stuck, self.on, self.highest, self.cycles = Program(text, style), level, {}, set(), level, 0

    def run(self, seconds: float, **signals: bool) -> set[str]:
        for _ in range(round(seconds * 10)):
            self.level = max(0.0, self.level + (0.1 / 8 if "SOLENOID_1" in self.on else 0) - (0.1 / 5 if "SOLENOID_2" in self.on else 0))
            self.highest = max(self.highest, self.level)
            seen = {"SENSOR_1": self.level >= 0.8, "SENSOR_2": self.level <= 0.0, **self.stuck}
            before, self.on = self.on, self.plc.scan(0.1, **seen, **signals)[1] & self.plc.outputs
            self.cycles += "SOLENOID_1" in self.on and "SOLENOID_1" not in before
        return self.on

    def press(self, button: str) -> set[str]:
        self.run(0.3, **{button: True})
        return self.run(0.3, **{button: False})


# ── The reported machine ──

def test_the_tank_works_as_described(style):
    tank = Tank(TANK, style)
    assert tank.press("START_BUTTON") == FILL and tank.run(7) == MIX and tank.run(10) == DRAIN
    tank.run(60)
    assert tank.cycles >= 3 and tank.highest < 0.85
    assert tank.press("STOP_BUTTON") == set() and tank.run(5) == set()


@pytest.mark.parametrize("since", [3, 9])
def test_a_full_sensor_that_is_stuck_does_not_let_the_tank_overflow(style, since):
    """Stuck while it fills, or while it mixes: after that the valve never opens again, and the machine waits."""
    tank = Tank(TANK, style)
    tank.press("START_BUTTON"), tank.run(since)
    tank.stuck = {"SENSOR_1": True}
    tank.run(0.2)
    assert not any("SOLENOID_1" in tank.run(0.1) for _ in range(600)) and tank.highest < 0.85
    assert tank.on == set() and tank.level == 0  # empty, everything is off, and it waits
    tank.stuck = {}
    assert tank.run(0.3) == FILL and tank.run(7) == MIX  # repaired: it goes on by itself, where it was


def test_a_full_sensor_that_gets_stuck_while_the_tank_is_emptied(style):
    """It says 'full' anew, so the tank is mixed and should be emptied, but it is empty already. Everything stays off until somebody starts it again."""
    tank = Tank(TANK, style)
    tank.press("START_BUTTON"), tank.run(18)
    tank.stuck = {"SENSOR_1": True}
    assert not any("SOLENOID_1" in tank.run(0.1) for _ in range(600)) and tank.on == set() and tank.highest < 0.85
    tank.stuck = {}
    assert tank.run(5) == set() and tank.press("STOP_BUTTON") == set() and tank.press("START_BUTTON") == FILL


def test_a_sensor_that_is_stuck_from_the_beginning(style):
    tank = Tank(TANK, style)
    tank.stuck = {"SENSOR_1": True}
    tank.press("START_BUTTON")
    assert not any("SOLENOID_1" in tank.run(0.1) for _ in range(600)) and tank.highest == 0


def test_start_with_a_full_tank_does_not_open_the_valve(style):
    tank = Tank(TANK, style, level=0.9)
    assert tank.press("START_BUTTON") == MIX and tank.highest == 0.9
    assert tank.run(10) == DRAIN


def test_an_empty_sensor_that_is_stuck_keeps_the_second_valve_closed(style):
    tank = Tank(TANK, style)
    tank.press("START_BUTTON"), tank.run(22)
    tank.stuck = {"SENSOR_2": True}
    tank.run(60)
    assert tank.on == set() and tank.highest < 0.85


def test_the_user_is_told_that_the_sequence_waits():
    said = messages(process_text(TANK), "warning")
    assert "SENSOR_1 is still on, SOLENOID_1 stays off and the sequence waits in step 1" in said and "must not start against the sensor that stops it" in said


# ── Bottles on a conveyor work as before ──

def test_the_conveyor_takes_the_last_bottle_away(style):
    plc = Program(BOTTLES, style)
    assert plc.press("START_BUTTON") == {"CONVEYOR"} and plc.run(1, SENSOR_1=True) == {"SOLENOID_1"}
    assert plc.run(2.5) == {"CONVEYOR"} and plc.run(20) == {"CONVEYOR"}  # the bottle still stands there, so it has to run
    assert plc.run(1, SENSOR_1=False) == {"CONVEYOR"} and plc.run(1, SENSOR_1=True) == {"SOLENOID_1"}
    assert "stays off" not in messages(plc.result, "warning")


def test_the_same_bottle_is_filled_once_and_to_its_level(style):
    """The conveyor runs against its sensor, the valve does not run against its own."""
    plc = Program("Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor and open Valve 1. When the level sensor is active, "
                  "close Valve 1 and run the conveyor." + REPEAT, style)
    plc.press("START_BUTTON")
    assert plc.run(1, SENSOR_1=True) == {"SOLENOID_1"} and plc.run(1, LEVEL_SENSOR=True) == {"CONVEYOR"}  # full, but still at both sensors
    assert plc.run(1, SENSOR_1=False) == {"CONVEYOR"} and plc.run(5, SENSOR_1=True) == set()  # the next one, and the level sensor is stuck
    assert plc.run(1, LEVEL_SENSOR=False) == {"SOLENOID_1"}


# ── Every way to say it, with random signals ──

CYCLES = {
    "names": "When Start is pressed, open the fill valve. When the full sensor is on, close the fill valve and start the mixer motor. After 10 seconds, stop the "
             "mixer motor and open the drain valve. When the empty sensor is on, close the drain valve.",
    "a tank that is full": "When Start is pressed, open the inlet valve. When the tank is full, close the inlet valve and open the outlet valve. After 20 seconds, "
                           "close the outlet valve.",
    "a pump": "Press Start to run the pump. When Sensor 1 is active, stop the pump and start Motor 1. After 5 seconds, stop Motor 1.",
    "a heater": "Press Start to turn on the heater. When the temperature sensor is active, turn off the heater and run the fan. After 10 seconds, stop the fan.",
    "a motor and a level": "Press Start to run Motor 1. When the level sensor is active, stop Motor 1 and open Valve 2. After 10 seconds, close Valve 2.",
    "a sensor that turns off": "Press Start to open Valve 1. When Sensor 1 turns off, close Valve 1 and start Motor 1. After 10 seconds, stop Motor 1.",
    "two sensors together": "Press Start to open Valve 1. When Sensor 1 and Sensor 2 are active, close Valve 1 and start Motor 1. After 10 seconds, stop Motor 1.",
    "one of two sensors": "Press Start to open Valve 1. When Sensor 1 or Sensor 2 is active, close Valve 1 and start Motor 1. After 10 seconds, stop Motor 1.",
    "in the second step": "Press Start to start Motor 1. After 5 seconds, stop Motor 1 and open Valve 1. When Sensor 1 is active, close Valve 1.",
    "a change": "Press Start to open Valve 1. When Sensor 1 changes from OFF to ON, close Valve 1 and start Motor 1. After 10 seconds, stop Motor 1.",
    "an edge": "Press Start to open Valve 1. On the rising edge of Sensor 1, close Valve 1 and start Motor 1. After 10 seconds, stop Motor 1.",
    "until": "Press Start to open Valve 1 until Sensor 1 is active. Then run Motor 1 for 10 seconds. Then open Valve 2 until Sensor 2 is active.",
}
ONCE = {
    "two tanks": "Press Start to open Valve 1 and Valve 2. When Sensor 1 is active, close Valve 1. When Sensor 2 is active, close Valve 2 and start Motor 1. After "
                 "5 seconds, stop Motor 1.",
    "a change, one valve": "Press Start to open Valve 1. When Sensor 1 changes from OFF to ON, close Valve 1.",
    "an edge, one valve": "Press Start to open Valve 1. On the rising edge of Sensor 1, close Valve 1.",
    "a change, then a motor": CYCLES["a change"],
}
MACHINES = {**{f"cycle: {k}": t + REPEAT for k, t in CYCLES.items()}, **{f"once: {k}": t + STOP for k, t in ONCE.items()}, "the tank": TANK}
_FILLS = re.compile(r"VALVE|SOLENOID|PUMP|HEATER")


def against_its_sensor(text: str, style: str = "SEAL_IN", seed: int = 1, presses: int = 120) -> tuple[list[tuple], set[str]]:
    """Which filling output was on for longer than two scans although the sensor that is said to stop it was on, and what has been on at all."""
    plc, rnd, on, found, ever = Program(text, style), random.Random(seed), {}, [], set()
    conditions = {c["id"]: c for c in plc.result["ir"]["conditions"]}
    ends = [(o["target"], [(conditions[c]["source"], conditions[c]["state"] == "ON") for c in a]) for o in plc.result["ir"]["operations"]
            if o["action"] == "TURN_OFF" and (_FILLS.search(o["target"]) or "level sensor" in text) for a in o["trigger"]
            if all(conditions[c]["kind"] == "DEVICE_STATE" and conditions[c]["source"] not in plc.outputs and "BUTTON" not in conditions[c]["source"] for c in a)]
    sensors = sorted({s for _, a in ends for s, _ in a})
    assert ends
    plc.press("START_BUTTON")
    for _ in range(presses):
        what = rnd.choice(sensors * 3 + ["START_BUTTON", "WAIT"])
        if what == "START_BUTTON":
            plc.press(what)
        elif what != "WAIT":
            on[what] = not on.get(what, False)
        running = plc.run(rnd.choice([0.3, 0.3, 3, 12]), **on)
        ever |= running
        found += [(d, a) for d, a in ends if d in running and all(on.get(s, False) == state for s, state in a)]
    return found, ever


@pytest.mark.parametrize("machine", MACHINES)
def test_nothing_fills_against_its_sensor(style, machine):
    found, ever = against_its_sensor(MACHINES[machine], style)
    assert not found and ever == {o["name"] for o in process_text(MACHINES[machine])["program"]["all_outputs"]}  # and everything has run


def test_two_valves_close_each_at_its_own_sensor(style):
    plc = Program(MACHINES["once: two tanks"], style)
    assert plc.press("START_BUTTON") == {"SOLENOID_1", "SOLENOID_2"}
    assert plc.run(5, SENSOR_2=True) == {"SOLENOID_1"}  # tank 2 is full first
    assert plc.run(1, SENSOR_1=True) == {"MOTOR_1"} and plc.run(5) == set()


# ── "Wait 2 seconds, then close" ──

LATER = "Press Start to open Valve 1. When Sensor 1 is active, wait 2 seconds, then close Valve 1 and start Motor 1. After 5 seconds, stop Motor 1."


def test_a_valve_that_closes_later_does_not_open_against_its_sensor(style):
    plc = Program(LATER + REPEAT, style)
    assert plc.press("START_BUTTON") == FILL and plc.run(1.5, SENSOR_1=True) == FILL and plc.run(1) == MIX  # it still gets its 2 seconds
    assert plc.run(60) == set()  # the next cycle: the signal is still there
    assert plc.run(1, SENSOR_1=False) == FILL and plc.run(1.5, SENSOR_1=True) == FILL and plc.run(1) == MIX


def test_a_valve_that_closes_later_stays_closed_if_the_tank_is_full_at_the_start(style):
    plc = Program(LATER + STOP, style)
    plc.run(1, SENSOR_1=True)
    assert plc.press("START_BUTTON") == set() and plc.run(1) == set() and plc.run(1.5) == MIX


@pytest.mark.parametrize("text", [
    "Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor and open Valve 1 for 3 seconds. Then run the conveyor again.",
    "Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor and open Valve 1. After 3 seconds, close Valve 1 and run the conveyor.",
])
def test_a_sensor_that_opens_the_valve_does_not_keep_it_closed(style, text):
    plc = Program(text + REPEAT, style)
    assert plc.press("START_BUTTON") == {"CONVEYOR"} and plc.run(2, SENSOR_1=True) == {"SOLENOID_1"} and plc.run(2) == {"CONVEYOR"}


@pytest.mark.parametrize("ending", ["Press Stop to stop everything.", "Repeat the cycle until Stop is pressed."])
def test_a_fan_that_runs_on_after_the_heater_does_not_wait_for_the_heat_to_end(style, ending):
    """The signal is the heater's. A fan, or a pump that moves the hot water, has to run all the more when it is hot."""
    for device, name in (("fan", "FAN"), ("pump", "PUMP")):
        plc = Program(f"Press Start to run the {device} and turn on the heater. When the temperature sensor is active, stop the heater and after 30 seconds "
                      f"stop the {device}. {ending}", style)
        plc.run(1, TEMPERATURE_SENSOR=True)
        assert plc.press("START_BUTTON") == {name} and plc.run(20) == {name}
        assert plc.run(40) == ({name} if "Repeat" in ending else set())  # the next cycle: it runs, the heater waits


def test_a_valve_that_stays_open_for_the_mixer_does_not_wait_open_for_the_signal_to_end(style):
    plc = Program("Press Start to open Valve 1. When Sensor 1 is active, start Motor 1. After 5 seconds, close Valve 1 and stop Motor 1." + REPEAT, style)
    assert plc.press("START_BUTTON") == FILL and plc.run(4, SENSOR_1=True) == FILL | MIX
    assert plc.run(60) == set() and plc.run(1, SENSOR_1=False) == FILL


# ── What the program cannot know is said ──

def test_a_motor_may_be_a_conveyor():
    text = "Press Start to run Motor 1. When {} is active, stop Motor 1 and open Valve 2. After 10 seconds, close Valve 2." + REPEAT
    said = messages(process_text(text.format("Sensor 1")), "warning")
    assert "MOTOR_1 runs all the same until the signal has ended and come again, like a conveyor" in said
    assert "MOTOR_1 stays off and the sequence waits" in messages(process_text(text.format("the level sensor")), "warning")


def test_a_change_is_said_to_be_read_as_a_state():
    said = messages(process_text(MACHINES["once: an edge, one valve"]), "warning")
    assert "SOLENOID_1 also stays off while SENSOR_1 is on already" in said


# ── A wrong ladder must be found before it is drawn ──

STEP_1, FULL, OLD = StepActive(id="SEQ1_STEP1"), Device(id="SENSOR_1"), Memory(id="SEQ1_STEP1_USED")
FAULTS = {
    "as it was before": (TANK, on_target("SOLENOID_1", start=all_of([STEP_1, negate(all_of([FULL, negate(OLD)]))]))),
    "without the sensor": (TANK, on_target("SOLENOID_1", start=STEP_1)),
    "never open": (TANK, on_target("SOLENOID_1", start=all_of([STEP_1, FULL]))),
    "closes later, open against the sensor": (LATER + REPEAT, on_target("SOLENOID_1", start=STEP_1)),
    "only at the change": (MACHINES["once: an edge, one valve"], on_target("SOLENOID_1", blocks=lambda e: tuple(
        b for b in e.blocks if b.kind != BlockKind.STOP or "SENSOR_1" not in str(b.when)))),
}


@pytest.mark.parametrize("text", [TANK, BOTTLES, LATER + REPEAT, LATER + STOP, *MACHINES.values()])
def test_correct_blocks_pass(text):
    assert checked_equations(text) == {}


@pytest.mark.parametrize("fault", FAULTS)
def test_damaged_blocks_are_rejected(fault):
    text, change = FAULTS[fault]
    assert checked_equations(text, change), "the damaged logic was accepted"
