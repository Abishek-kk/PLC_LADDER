"""Boolean logic tests: every generated expression is compared with a hand-written one on every row of its truth table."""

import json
import random
import re
from itertools import product

import pytest

from plc import ir_validator
from plc.boolean_engine import BlockKind, build_equations
from plc.boolean_validator import check_equations
from plc.expressions import (And, Constant, Device, Edge, Equal, Memory, Not, NotEqual, Or, StepActive, TimerDone, all_of, any_of,
                             satisfying_values, equivalent, evaluate, from_paths, negate, paths, to_text, variables)
from plc.ir_validator import validate_ir
from plc.pipeline import process_text
from plc.program_ir import ProgramIR
from evaluate_boolean import evaluate as evaluate_dataset, load
from evaluate_sequences import DATASET as SEQUENCES
from test_ir import Ladder, messages


# ── Reading the result without using the generator's own code ──

def value(tree: dict, on: dict[str, bool]) -> bool:
    """Evaluate an expression from the API response."""
    op = tree["op"]
    if op in ("AND", "OR"):
        return (all if op == "AND" else any)(value(a, on) for a in tree["args"])
    if op == "NOT":
        return not value(tree["arg"], on)
    if op in ("EQUAL", "NOT_EQUAL"):
        return (value(tree["left"], on) == value(tree["right"], on)) == (op == "EQUAL")
    if op == "CONSTANT":
        return tree["value"]
    if op == "EDGE":
        rising = tree["direction"] == "RISING"
        return on[tree["id"]] == rising and on[f"{tree['id']}_WAS_{'OFF' if rising else 'ON'}"]
    return on[tree["id"]]


def names(tree: dict) -> set[str]:
    if tree["op"] == "EDGE":
        return {tree["id"], f"{tree['id']}_WAS_{'OFF' if tree['direction'] == 'RISING' else 'ON'}"}
    if "id" in tree:
        return {tree["id"]}
    parts = tree.get("args") or [tree[k] for k in ("arg", "left", "right") if k in tree]
    return set().union(*map(names, parts))


def rows(signals):
    signals = sorted(signals)
    return (dict(zip(signals, bits)) for bits in product((False, True), repeat=len(signals)))


def equations(result: dict) -> dict[str, dict]:
    return {e["target"]: e for e in result["logic"]}


def same_truth_table(tree: dict, expected: str) -> None:
    signals = names(tree) | set(re.findall(r"[A-Z][A-Z0-9_]+", expected))
    for on in rows(signals):
        assert value(tree, on) == eval(expected, {}, on), f"differs with {[s for s in on if on[s]]} on"


def conducts(rung: dict, on: dict[str, bool]) -> bool:
    series, first = rung["inputs"][:rung["branch_start"]], rung["inputs"][rung["branch_start"]:]
    branches = ([first] if first or not rung["branches"] else []) + rung["branches"]
    closed = [all(on[c["name"]] == (c["contact"] == "NO") for c in p) for p in [series, *branches]]
    return closed[0] and any(closed[1:])


# ── The fifteen required cases ──

EXPRESSIONS = {
    "1 start and sensor": (
        "Start Motor 1 when Start Button and Safety Sensor are active.",
        {"MOTOR_1": "START_BUTTON and SAFETY_INTERLOCK"}),
    "2 either sensor": (
        "Start Motor 1 when either Sensor 1 or Sensor 2 detects an object.",
        {"MOTOR_1": "SENSOR_1 or SENSOR_2"}),
    "3 not a sensor": (
        "Start Motor 1 when Start Button is pressed and Sensor 1 is NOT active.",
        {"MOTOR_1": "START_BUTTON and not SENSOR_1"}),
    "4 brackets": (
        "Start Motor 1 when (Start is pressed or Sensor 1 is active) and (Sensor 2 is active or Sensor 3 is not active).",
        {"MOTOR_1": "(START_BUTTON or SENSOR_1) and (SENSOR_2 or not SENSOR_3)"}),
    "4 nested brackets": (
        "Turn on the fan when Sensor 1 is active and (Sensor 2 is active or (Sensor 3 is active and Sensor 4 is not active)).",
        {"FAN": "SENSOR_1 and (SENSOR_2 or (SENSOR_3 and not SENSOR_4))"}),
    "5 momentary": (
        "Motor 1 runs only while the Start button is held.",
        {"MOTOR_1": "START_BUTTON"}),
    "6 latching": (
        "Press Start once to turn ON Motor 1. Keep it running until Stop is pressed.",
        {"MOTOR_1": "(START_BUTTON or MOTOR_1) and not STOP_BUTTON"}),
    "7 switched off by a sensor": (
        "Latch Motor 1 ON when Start is pressed, but turn it OFF when Sensor 1 detects an object.",
        {"MOTOR_1": "(START_BUTTON or MOTOR_1) and not SENSOR_1"}),
    "8 two motors": (
        "Start Motor 1 when Sensor 1 is active. Start Motor 2 when Sensor 2 is active and Sensor 3 is not active.",
        {"MOTOR_1": "SENSOR_1", "MOTOR_2": "SENSOR_2 and not SENSOR_3"}),
    "10 motors running together": (
        "Press Start to run Motor 1 and Motor 2 together. Press Stop to stop both motors.",
        {"MOTOR_1": "(START_BUTTON or MOTOR_1) and not STOP_BUTTON",
         "MOTOR_2": "(START_BUTTON or MOTOR_2) and not STOP_BUTTON"}),
    "11 stop over parallel branches": (
        "Start Motor 1 when Sensor 1 is active or Sensor 2 is active or Start is pressed. Stop Motor 1 when Stop is pressed.",
        {"MOTOR_1": "(SENSOR_1 or SENSOR_2 or START_BUTTON) and not STOP_BUTTON and not MOTOR_1_LOCK",
         "MOTOR_1_LOCK": "(STOP_BUTTON or MOTOR_1_LOCK) and (SENSOR_1 or SENSOR_2) and not START_BUTTON"}),
    "13 several stops and a reset": (
        "Start Motor 1 when Start is pressed and keep it running. Stop Motor 1 when Stop is pressed or the emergency stop "
        "is pressed or Sensor 3 is active or Reset is pressed.",
        {"MOTOR_1": "(START_BUTTON or MOTOR_1) and not STOP_BUTTON and not EMERGENCY_STOP and not SENSOR_3 "
                    "and not RESET_BUTTON"}),
}


@pytest.mark.parametrize("case", EXPRESSIONS)
def test_required_expression(case):
    text, expected = EXPRESSIONS[case]
    result = process_text(text)
    assert result["ir_validation"]["status"] == "valid" and not result["ir_validation"]["withheld"]
    found = equations(result)
    assert set(found) == set(expected)
    for device, logic in expected.items():
        same_truth_table(found[device]["condition"], logic)


TIMED = ("Start Motor 1 when Start is pressed. After 5 seconds, activate Motor 2 while keeping Motor 1 running. "
         "Stop both motors when Stop is pressed.")


def test_9_timer_controlled_activation():
    ladder = Ladder(TIMED)
    motor_2 = equations(ladder.result)["MOTOR_2"]
    assert motor_2["timer"] == {"id": "TMR1", "type": "TON", "preset": 5.0}
    assert motor_2["expression"] == {"op": "TIMER_DONE", "id": "TMR1"}
    assert ladder.press("START_BUTTON") == {"MOTOR_1"}
    assert ladder.run(4.8) == {"MOTOR_1"}
    assert ladder.run(0.4) == {"MOTOR_1", "MOTOR_2"}
    assert ladder.run(60) == {"MOTOR_1", "MOTOR_2"}


@pytest.mark.parametrize("wait", [0, 2, 4.8, 8])
def test_9_stop_cancels_a_running_delay(wait):
    ladder = Ladder(TIMED)
    ladder.press("START_BUTTON")
    ladder.run(wait)
    assert ladder.press("STOP_BUTTON") == set()
    assert ladder.run(20) == set(), "an old delay must not start anything after Stop"
    ladder.press("START_BUTTON")
    assert ladder.run(4.8) == {"MOTOR_1"}, "the delay starts from zero"


def test_concurrency_without_a_start_condition():
    ladder = Ladder("Start Motor 1. After 5 seconds, activate Motor 2 while keeping Motor 1 running.")
    assert ladder.run(4.8) == {"MOTOR_1"}
    assert ladder.run(0.4) == {"MOTOR_1", "MOTOR_2"}


COUNTED = "Count 10 pieces with Sensor 1 then turn on the lamp."


def test_counter_controlled_activation():
    lamp = equations(process_text(COUNTED))["INDICATOR_LAMP"]
    assert lamp["counter"]["preset"] == 10 and lamp["expression"] == {"op": "COUNTER_DONE", "id": lamp["counter"]["id"]}
    same_truth_table(lamp["condition"], "SENSOR_1")


SEQUENCE = ("Press Start to run the pump. After 5 seconds, stop the pump and start the fan. When Sensor 2 is active, stop "
            "the fan. If Stop is pressed, stop the pump and the fan. If Reset is pressed, reset the sequence.")


@pytest.mark.parametrize("button", ["STOP_BUTTON", "RESET_BUTTON"])
@pytest.mark.parametrize("wait", [0, 3, 5.2, 9])
def test_12_reset_and_stop_during_a_sequence(button, wait):
    ladder = Ladder(SEQUENCE)
    ladder.press("START_BUTTON")
    assert ladder.run(wait) == ({"PUMP"} if wait < 5 else {"FAN"})
    assert ladder.run(**{button: True}) == set()
    steps = [n for n in ladder.on if re.fullmatch(r"SEQ1_(RUN|STEP\d|STEP\d_TIME)", n)]
    assert len(steps) >= 4 and not any(ladder.on[n] for n in steps), "no old step may stay active"
    ladder.run(**{button: False})
    assert ladder.run(20, SENSOR_2=True) == set() and ladder.run(20, SENSOR_2=False) == set()
    if button == "STOP_BUTTON":
        ladder.press("RESET_BUTTON")
    assert ladder.press("START_BUTTON") == {"PUMP"}
    assert ladder.run(4.6) == {"PUMP"} and ladder.run(1) == {"FAN"}


@pytest.mark.parametrize("button", ["STOP_BUTTON", "EMERGENCY_STOP", "SENSOR_3", "RESET_BUTTON"])
def test_13_each_stop_works_alone(button):
    ladder = Ladder(EXPRESSIONS["13 several stops and a reset"][0])
    assert ladder.press("START_BUTTON") == {"MOTOR_1"}
    assert ladder.run(**{button: True}) == set()
    assert ladder.run(START_BUTTON=True) == set(), "stop wins over start"
    ladder.run(START_BUTTON=False)
    assert ladder.run(**{button: False}) == set()


@pytest.mark.parametrize("text, reason", [
    ("Start Motor 1 when Sensor 1 is active and Sensor 1 is not active.", "can never be true"),
    ("Start Motor 1 when Sensor 1 is active and neither Sensor 1 nor Sensor 2 is active.", "can never be true"),
    ("Start Motor 1 when Start is pressed. Stop Motor 1 when Start is pressed.", "opposite things under the same condition"),
    ("Start Motor 1 when Sensor 1 is active and Sensor 2 is active. Do not run Motor 1 when Sensor 2 is active.",
     "it can never start"),
])
def test_14_contradiction(text, reason):
    result = process_text(text)
    assert not result["program"]["rungs"] and not result["logic"]
    assert reason in result["ir_validation"]["withheld"]["MOTOR_1"]


@pytest.mark.parametrize("text", [
    "Start Motor 1 when the moon is full and Start is pressed.",
    "Start Motor 1 when Start is pressed and the hopper is full.",
    "Turn on the pump when all sensors are active.",
    "Turn on the pump when the pressure and temperature sensors are active.",
])
def test_15_undefined_device(text):
    result = process_text(text)
    assert not result["program"]["rungs"] and not result["logic"]
    assert messages(result, "error")


# ── Words that decide the grouping ──

GROUPING = {
    "Turn on the fan unless Sensor 1 or Sensor 2 is active.": "not (SENSOR_1 or SENSOR_2)",
    "Turn on the fan when Start is pressed unless Sensor 1 and Sensor 2 are active.":
        "START_BUTTON and not (SENSOR_1 and SENSOR_2)",
    "Turn on the fan when neither Sensor 1 nor Sensor 2 is active.": "not SENSOR_1 and not SENSOR_2",
    "Turn on the fan when Sensor 1 and Sensor 2 are not both active.": "not (SENSOR_1 and SENSOR_2)",
    "Turn on the fan when either Sensor 1 or Sensor 2 is active, but not both.": "SENSOR_1 != SENSOR_2",
    "Turn on the fan when Sensor 1 is active and either Sensor 2 or Sensor 3 is active.":
        "SENSOR_1 and (SENSOR_2 or SENSOR_3)",
    "Turn on the fan when either Sensor 1 or both Sensor 2 and Sensor 3 are active.":
        "SENSOR_1 or (SENSOR_2 and SENSOR_3)",
    "Turn on the fan when Sensor 1 is active but not Sensor 2 or Sensor 3.":
        "SENSOR_1 and not SENSOR_2 and not SENSOR_3",
    "Turn on the fan when Sensor 1 is active but neither Sensor 2 nor Sensor 3.":
        "SENSOR_1 and not SENSOR_2 and not SENSOR_3",
    "Turn on the fan when at least two of Sensor 1, Sensor 2 and Sensor 3 are active.":
        "SENSOR_1 + SENSOR_2 + SENSOR_3 >= 2",
    "Turn on the fan when exactly one of Sensor 1, Sensor 2 and Sensor 3 is active.":
        "SENSOR_1 + SENSOR_2 + SENSOR_3 == 1",
    "Turn on the fan when at most one of Sensor 1, Sensor 2 and Sensor 3 is active.":
        "SENSOR_1 + SENSOR_2 + SENSOR_3 <= 1",
    "Turn on the fan when Sensor 1 and Sensor 2 are in the same state.": "SENSOR_1 == SENSOR_2",
    "Turn on the fan when Sensor 1 and Sensor 2 are different.": "SENSOR_1 != SENSOR_2",
    "Turn on the fan when (Sensor 1 is active and (Sensor 2 is active or Sensor 3 is active) and Sensor 4 is active) "
    "or Start is pressed.": "(SENSOR_1 and (SENSOR_2 or SENSOR_3) and SENSOR_4) or START_BUTTON",
}


@pytest.mark.parametrize("text", GROUPING)
def test_grouping_words(text):
    same_truth_table(equations(process_text(text))["FAN"]["condition"], GROUPING[text])


@pytest.mark.parametrize("text, readings", [
    ("Turn on the fan when Sensor 1 is active and Sensor 2 is active or Sensor 3 is active.",
     ["(SENSOR_1 ON AND SENSOR_2 ON) OR SENSOR_3 ON", "SENSOR_1 ON AND (SENSOR_2 ON OR SENSOR_3 ON)"]),
    ("Turn on the fan when Sensor 1 is active, and also when Sensor 2 is active.",
     ["SENSOR_1 ON AND SENSOR_2 ON", "SENSOR_1 ON OR SENSOR_2 ON"]),
    ("Turn on the fan when Sensor 1 is active but not Sensor 2 and Sensor 3.",
     ["SENSOR_1 ON AND NOT SENSOR_2 ON AND SENSOR_3 ON", "SENSOR_1 ON AND NOT (SENSOR_2 ON OR SENSOR_3 ON)"]),
])
def test_ambiguity_is_reported_not_guessed(text, readings):
    result = process_text(text)
    assert not result["logic"] and not result["program"]["rungs"]
    for reading in readings:
        assert f"'{reading}'" in result["ir_validation"]["withheld"]["FAN"]


@pytest.mark.parametrize("word", ["otherwise", "else"])
def test_otherwise_is_the_opposite_condition(word):
    found = equations(process_text(f"Run Motor 1 when Sensor 1 and Sensor 2 are active, {word} run Motor 2."))
    same_truth_table(found["MOTOR_1"]["condition"], "SENSOR_1 and SENSOR_2")
    same_truth_table(found["MOTOR_2"]["condition"], "not (SENSOR_1 and SENSOR_2)")


@pytest.mark.parametrize("text", [
    "Turn on the fan when Sensor 1 has just turned off.",
    "Otherwise turn on the fan.",
    "Turn on the fan if it is not true that Sensor 1 is active.",
])
def test_unread_wording_is_refused(text):
    result = process_text(text)
    assert not result["program"]["rungs"], "logic must not be inverted or dropped silently"


@pytest.mark.parametrize("text", [
    "Count some parts with Sensor 1, then activate the cylinder.",
    "Wobble the gizmo, then activate the cylinder.",
    "Wobble the gizmo. After 5 seconds, activate the cylinder.",
    "Start Motor 1 when Start is pressed, then wobble the gizmo, then activate the cylinder.",
])
def test_a_step_after_an_unread_step_is_withheld(text):
    result = process_text(text)
    assert "CYLINDER" not in equations(result), "it would run without waiting for the step before it"
    assert "which could not be read" in result["ir_validation"]["withheld"]["CYLINDER"]


# ── Momentary, latched, permissive ──

def test_start_is_only_latched_when_asked():
    held = {text: equations(process_text(text))["MOTOR_1"]["held"] for text in (
        "Run Motor 1 while Start is pressed.",
        "Start Motor 1 when Start is pressed.",
        "Start Motor 1 when Start is pressed and maintain it until the stop button is pushed.",
        "Start Motor 1 when Start is pressed and seal it in. Stop it when Stop is pressed.",
    )}
    assert list(held.values()) == [False, False, True, True]


def test_an_assumed_latch_is_announced():
    result = process_text(EXPRESSIONS["10 motors running together"][0])
    assert "Assumption: MOTOR_1 keeps running" in messages(result, "warning")


def test_permissive_limits_every_start_and_the_latch():
    found = equations(process_text(
        "Start Motor 1 when Start is pressed and keep it running until Stop is pressed. "
        "Motor 1 must only run if the safety door is closed."))
    same_truth_table(found["MOTOR_1"]["condition"], "(START_BUTTON or MOTOR_1) and not STOP_BUTTON and SAFETY_DOOR")


@pytest.mark.parametrize("who", ["I press", "you press", "the operator presses", "someone hits"])
def test_until_somebody_presses_stop(who):
    found = equations(process_text(f"When Start is pressed, turn on the fan and keep it on until {who} Stop."))
    same_truth_table(found["FAN"]["condition"], "(START_BUTTON or FAN) and not STOP_BUTTON")
    found = equations(process_text(f"Turn on the fan when Sensor 1 is active unless {who} Stop."))
    same_truth_table(found["FAN"]["condition"], "SENSOR_1 and not STOP_BUTTON")


def test_stop_button_cannot_be_what_starts_an_unstoppable_latch():
    result = process_text("Start Motor 1 when Start is pressed and Stop is pressed and keep it running.")
    assert not result["program"]["rungs"]
    assert "STOP_BUTTON is part of its start condition" in result["ir_validation"]["withheld"]["MOTOR_1"]


# ── Edges ──

def test_rising_edge():
    ladder = Ladder("Start the pump when Sensor 1 has a rising edge and keep it running until Stop is pressed.")
    start = equations(ladder.result)["PUMP"]["start"]
    assert start == {"op": "EDGE", "id": "SENSOR_1", "direction": "RISING"}
    assert ladder.run(SENSOR_1=True) == set(), "already on at power-up is not a change"
    ladder.run(SENSOR_1=False)
    assert ladder.run(SENSOR_1=True) == {"PUMP"}
    assert ladder.press("STOP_BUTTON") == set(), "the sensor staying on must not restart it"
    ladder.run(SENSOR_1=False)
    assert ladder.run(SENSOR_1=True) == {"PUMP"}


def test_falling_edge():
    ladder = Ladder("Start the pump on the falling edge of Sensor 1 and keep it running until Stop is pressed.")
    assert equations(ladder.result)["PUMP"]["start"]["direction"] == "FALLING"
    assert ladder.run(SENSOR_1=False) == set() and ladder.run(SENSOR_1=True) == set()
    assert ladder.run(SENSOR_1=False) == {"PUMP"}


# ── Every labelled sentence ──

SENTENCES = [t for t, _ in load()] + [
    line.split("=>")[0].strip() for line in SEQUENCES.read_text(encoding="utf-8").splitlines()
    if "=>" in line and not line.startswith("#")]


@pytest.fixture(scope="module")
def results():
    return {text: process_text(text) for text in SENTENCES}


def test_rungs_conduct_exactly_when_the_equation_is_true(results):
    checked = 0
    for text, result in results.items():
        rungs = result["program"]["rungs"]
        assert len(rungs) == len(result["logic"]), text
        done = {e["timer"]["id"]: e["target"] for e in result["logic"] if e["timer"]}
        for rung, equation in zip(rungs, result["logic"]):
            assert rung["outputs"][0]["name"] == equation["target"], text
            contacts = {c["name"] for c in rung["inputs"] + [c for b in rung["branches"] for c in b]}
            for on in rows(contacts | {done.get(n, n) for n in names(equation["condition"])}):
                on |= {timer: on[target] for timer, target in done.items() if target in on}
                assert conducts(rung, on) == value(equation["condition"], on), (text, equation["text"])
                checked += 1
    assert checked > 3000


def test_stop_reaches_every_output_it_stops(results):
    checked = 0
    random_ = random.Random(6)
    for text, result in results.items():
        conditions = {c["id"]: c for c in result["ir"]["conditions"]}
        stopped = {op["target"] for op in result["ir"]["operations"] if op["action"] == "TURN_OFF" and any(
            [conditions[c]["source"] for c in group] == ["STOP_BUTTON"] and conditions[group[0]]["state"] == "ON"
            and not conditions[group[0]]["edge"] for group in op["trigger"])}
        stopped &= {r["outputs"][0]["name"] for r in result["program"]["rungs"]}
        if not stopped:
            continue
        ladder = Ladder(text)
        inputs = sorted({c["name"] for r in ladder.rungs for c in r["inputs"] + sum(r["branches"], [])
                         if c["address"].startswith("I")} - {"STOP_BUTTON"})
        for _ in range(12):
            ladder.run(random_.choice([0, 1, 6]), **{n: random_.random() < 0.5 for n in inputs})
            ladder.run(STOP_BUTTON=True)
            running = {d for d in stopped if ladder.on[d]}
            assert not running, (text, running, [n for n in inputs if ladder.on.get(n)])
            ladder.run(STOP_BUTTON=False)
            checked += 1
    assert checked > 500


def test_references_are_declared(results):
    for text, result in results.items():
        known = {d["id"] for d in result["ir"]["devices"]} | {e["target"] for e in result["logic"]} | {
            e["timer"]["id"] for e in result["logic"] if e["timer"]} | {
            e["counter"]["id"] for e in result["logic"] if e["counter"]}
        for equation in result["logic"]:
            assert names(equation["condition"]) <= known, (text, equation["text"])


@pytest.mark.parametrize("sets, refused", [("ABCDE", 5), ("F", 3), ("G", 1), ("H", 6)])
def test_labelled_dataset(sets, refused):
    """Pinned against regressions. The first-run scores in the dataset file say more about accuracy. A wrong ladder is never accepted."""
    outcome = [evaluate_dataset(s) for s in sets]
    for kind, limit in (("wrong", 0), ("refused", refused)):
        found = [item for o in outcome for item in o[kind]]
        assert len(found) <= limit, found


# ── The validator must catch wrong equations ──

def checked_equations(text, change=None):
    """Failures of the equations for `text` after `change` has damaged them."""
    ir = ProgramIR.model_validate(process_text(text)["ir"])
    plans = validate_ir(ir).sequences.plans
    found = build_equations(ir, (), plans)
    if change:
        damaged = [change(e) or e for e in found]
        assert damaged != found, "the change did not apply"
        found = damaged
    return check_equations(ir, found, plans).failures


def on_target(target, **new):
    return lambda e: e.model_copy(update={k: v(e) if callable(v) else v for k, v in new.items()}) \
        if e.target == target else None


D = {n: Device(id=n) for n in ("START_BUTTON", "STOP_BUTTON", "SENSOR_1", "SENSOR_2", "SENSOR_9", "MOTOR_1")}
LATCHED = "Start Motor 1 when Start is pressed or Sensor 1 is active and keep it running until Stop is pressed."
BOTH = "Start Motor 1 when Sensor 1 and Sensor 2 are active."
DELAYED_SECOND = ("Press Start to run Motor 1. After 5 seconds, start Motor 2. When Sensor 1 detects an object, stop Motor 2. When "
                  "Sensor 2 is active, turn on the lamp. Press Stop to stop both motors.")
FAULTS = {
    "missing stop": (LATCHED, on_target("MOTOR_1", blocks=()),
        "does not switch it off in every branch"),
    "stop in one branch only": (LATCHED, on_target(
        "MOTOR_1", blocks=(), start=And(args=(D["START_BUTTON"], Not(arg=D["STOP_BUTTON"])))),
        "does not switch it off in every branch"),
    "parallel bypass": (LATCHED, on_target(
        "MOTOR_1", blocks=lambda e: tuple(b.model_copy(update={"when": And(args=(b.when, Not(arg=D["SENSOR_1"])))})
                                          for b in e.blocks)),
        "does not switch it off in every branch"),
    "missing branch": (LATCHED, on_target("MOTOR_1", start=D["START_BUTTON"]),
        "stay off although it should be on"),
    "missing latch": (LATCHED, on_target("MOTOR_1", held=False),
        "stay off although it should be on"),
    "unwanted latch": (BOTH, on_target("MOTOR_1", held=True),
        "without its start condition"),
    "or instead of and": (BOTH, on_target("MOTOR_1", start=Or(args=(D["SENSOR_1"], D["SENSOR_2"]))),
        "without its start condition"),
    "missing condition": (BOTH, on_target("MOTOR_1", start=D["SENSOR_1"]),
        "without its start condition"),
    "wrong negation": (BOTH, on_target("MOTOR_1", start=And(args=(D["SENSOR_1"], Not(arg=D["SENSOR_2"])))),
        "without its start condition"),
    "undefined device": (BOTH, on_target("MOTOR_1", start=And(args=(D["SENSOR_1"], D["SENSOR_9"]))),
        "SENSOR_9, which does not exist"),
    "always on": (BOTH, on_target("MOTOR_1", start=Constant(value=True)),
        "without its start condition"),
    "missing timer": (TIMED, on_target("MOTOR_2", timer=None),
        "does not wait for the delay"),
    "missing counter": (COUNTED, on_target("INDICATOR_LAMP", counter=None),
        "does not wait for the count"),
    "timer bypassed": (TIMED, on_target("RUN_SEQ", blocks=()),
        "does not switch it off in every branch"),
    "sequence without stop": (SEQUENCE, on_target("SEQ1_RUN", blocks=lambda e: tuple(
        b for b in e.blocks if b.kind != BlockKind.STOP)),
        "Stop in step 1 does not switch everything off"),
    "sequence without reset": (SEQUENCE, on_target("SEQ1_RUN", blocks=lambda e: tuple(
        b for b in e.blocks if b.kind != BlockKind.RESET)),
        "Reset in step 1 does not switch everything off"),
    "step without its condition": (SEQUENCE, on_target("SEQ1_STEP2", start=lambda e: e.start.args[0]),
        "step 2 could begin from step 1 without its condition"),
    "step without its predecessor": (SEQUENCE, on_target("SEQ1_STEP3", start=D["SENSOR_2"]),
        "step 3 could begin from step 1 without its condition"),
    "output outside its step": (SEQUENCE, on_target("FAN", start=lambda e: any_of([
        e.start, all_of([D["SENSOR_2"], Not(arg=D["STOP_BUTTON"]), Not(arg=Device(id="RESET_BUTTON"))])])),
        "FAN could be on outside its own steps"),
    "stop signal that acts one scan late": (DELAYED_SECOND, on_target("MOTOR_2", start=StepActive(id="SEQ1_STEP2")),
        "MOTOR_2 could be on in step 2 although its stop signal is already there"),
    "output kept off by the wrong signal": (DELAYED_SECOND, on_target(
        "MOTOR_2", start=And(args=(StepActive(id="SEQ1_STEP2"), Not(arg=D["SENSOR_1"]), Not(arg=D["SENSOR_2"])))),
        "the change from step 1 to step 2 does not happen as planned"),
    "no new start after the last step": (DELAYED_SECOND, on_target("SEQ1_START", start=lambda e: all_of([
        e.start, Not(arg=Memory(id="SEQ1_RUN"))])),
        "the change from step 3 to step 1 does not happen as planned"),
}


@pytest.mark.parametrize("text", [LATCHED, BOTH, TIMED, SEQUENCE])
def test_correct_equations_pass(text):
    assert checked_equations(text) == {}


@pytest.mark.parametrize("fault", FAULTS)
def test_damaged_equations_are_rejected(fault):
    text, change, reason = FAULTS[fault]
    failures = checked_equations(text, change)
    assert failures, "the damaged logic was accepted"
    assert all(reason in why for why, _ in failures.values()), failures


def test_rejected_equations_never_reach_the_ladder(monkeypatch):
    real = ir_validator.build_equations
    damage = on_target("MOTOR_1", blocks=())
    monkeypatch.setattr(ir_validator, "build_equations", lambda *a: [damage(e) or e for e in real(*a)])
    result = process_text(LATCHED + " Independently, turn on the fan when Sensor 3 is active.")
    assert [r["outputs"][0]["name"] for r in result["program"]["rungs"]] == ["FAN"]
    assert "MOTOR_1" in result["ir_validation"]["withheld"] and "MOTOR_1" in messages(result, "error")


# ── Expression algebra ──

def random_expression(r: random.Random, depth: int):
    if depth == 0 or r.random() < 0.2:
        return r.choice([Device(id=r.choice("ABCD")), Edge(id="A", direction="RISING"), TimerDone(id="T")])
    kind = r.choice([Not, And, Or, Equal, NotEqual])
    if kind is Not:
        return Not(arg=random_expression(r, depth - 1))
    if kind in (And, Or):
        return kind(args=tuple(random_expression(r, depth - 1) for _ in range(r.choice([2, 3]))))
    return kind(left=random_expression(r, depth - 1), right=random_expression(r, depth - 1))


def test_rewriting_never_changes_the_behaviour():
    r = random.Random(3)
    for _ in range(400):
        e = random_expression(r, 3)
        table = [(on, evaluate(e, on)) for on in rows(variables(e))]
        found = paths(e)
        for on, result in table:
            assert any(all(on[s.key] == wanted for s, wanted in p) for p in found) == result, to_text(e)
            assert evaluate(from_paths(found), on) == result, to_text(e)
            assert evaluate(negate(e), on) != result
        values = satisfying_values(e)
        assert any(result for _, result in table) if values else not any(result for _, result in table)
        assert equivalent(e, all_of([e, e])) and not equivalent(e, negate(e))
        assert type(e).model_validate(json.loads(e.model_dump_json())) == e


def test_response_is_plain_json():
    assert json.loads(json.dumps(process_text(SEQUENCE)["logic"]))
