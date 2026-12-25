"""Memory and latching tests: what is stored before and after every single scan, and how each stored state ends.

A trace has one line per PLC scan, `inputs that change, seconds : stored before -> stored after`:

    +START     : -  -> M1        the button is pressed; before the scan nothing is stored, after it Motor 1 is on
    5s         : M1 -> M1        the next scan, 5 seconds later
    POWER      : M1 -> -         no scan: power fails and returns

"Stored" are all memory bits and outputs that are on. Every scan runs the equations, the rungs and
the drawing side by side (`ladder_reader`), and all three must agree.
"""

import random
import re

import pytest

from plc import ir_validator
from plc.boolean_engine import FIRST_SCAN_DONE, Equation, Role, build_equations, clear_in_first_scan
from plc.expressions import Constant, Device, Memory, all_of
from plc.ir import LatchStyle, PowerUp
from plc.ir_validator import validate_ir
from plc.memory_engine import allocate, check_first_scan, check_memory
from plc.memory_grammar import read_rule, split_rules
from plc.pipeline import process_text
from plc.program_ir import ProgramIR
from evaluate_boolean import load
from evaluate_sequences import load as load_sequences
from ladder_reader import Program
from test_ir import messages

STYLES = [s.value for s in LatchStyle]
POWER_UPS = [p.value for p in PowerUp]
NAMES = {"START": "START_BUTTON", "STOP": "STOP_BUTTON", "RESET": "RESET_BUTTON", "LAMP": "INDICATOR_LAMP",
         "ACCEPTED": "SEQ1_START", "SEEN": "SEQ1_START_SEEN"}


def full(name: str) -> str:
    """M1 -> MOTOR_1, S2 -> SENSOR_2, RUN -> SEQ1_RUN, STEP2 -> SEQ1_STEP2."""
    if name in NAMES:
        return NAMES[name]
    if re.fullmatch(r"[MS]\d", name):
        return {"M": "MOTOR_", "S": "SENSOR_"}[name[0]] + name[1]
    return f"SEQ1_{name}" if re.fullmatch(r"RUN|ABORT|REPEAT|STEP\d(_\w+)?", name) else name


def state(text: str) -> set[str]:
    return {full(n) for n in text.split() if n != "-"}


def follow(program: Program, trace: str, survives: set[str] | None = None) -> None:
    """Run a trace on a program, comparing the memory before and after each scan."""
    for number, line in enumerate(filter(None, map(str.strip, trace.splitlines())), 1):
        action, _, memory = line.partition(":")
        before, after = map(state, memory.split("->"))
        words = action.split()
        if words == ["POWER"]:
            found = program.stored() - {FIRST_SCAN_DONE}
            program.power_cycle(survives)
            found = found, program.stored()
        else:
            changes = {full(w[1:]): w[0] == "+" for w in words if w[0] in "+-"}
            found = program.scan(sum(float(w[:-1]) for w in words if w[0].isdigit()), **changes)
        assert tuple(s - {FIRST_SCAN_DONE} for s in found) == (before, after), f"line {number}: {line}"


def everywhere(text: str, trace: str) -> None:
    """The same trace must result with both latch styles and both ways of starting up."""
    for style in STYLES:
        for power_up in POWER_UPS:
            program = Program(text, style, power_up)
            assert program.scan()[1] <= {FIRST_SCAN_DONE}, "something is on after power-up"
            follow(program, trace)


def inputs_of(result: dict) -> list[str]:
    return sorted(d["id"] for d in result["ir"]["devices"] if d["role"] == "INPUT")


def elements(text: str, **options) -> dict[str, dict]:
    return {m["id"]: m for m in process_text(text, **options)["memory"]["elements"]}


LATCH = "Press Start once to turn ON Motor 1. Keep it running until Stop is pressed."
UNTIL_SENSOR = "Press Start to activate Motor 1. When Sensor 1 detects an object, turn OFF Motor 1."
TWO = ("Start Motor 1 when Start is pressed and keep it running until Stop is pressed. "
       "Independently, start Motor 2 when Sensor 1 is active and keep it running until Sensor 2 is active.")
TWO_DELAYS = ("Start Motor 1 five seconds after Start is pressed and keep it running until Stop is pressed. "
              "Independently, start Motor 2 five seconds after Sensor 1 is active and keep it running until Sensor 2 is active.")
SEQUENCE = ("Press Start to activate Motor 1. After 5 seconds, activate Motor 2 while keeping Motor 1 running. "
            "When Sensor 1 detects an object, turn OFF Motor 2. Keep Motor 1 running until Stop is pressed.")
FINITE = ("Start Motor 1 when Start is pressed. After 5 seconds stop Motor 1 and start Motor 2. After 3 seconds stop "
          "Motor 2. Press Stop to stop everything. Press Reset to reset the sequence.")
NO_STOP = "Start Motor 1 when Start is pressed and keep it running."
COUNT = "Count 3 pieces with Sensor 1 then turn on the lamp. Reset the counter when Reset is pressed."
RESUMES = LATCH + " Motor 1 must resume after a power failure."


# ── 1 to 10: scan by scan ──

def test_01_momentary_start_stores_nothing():
    text = "Motor 1 should run only while the Start button is pressed."
    everywhere(text, """
        +START : -  -> M1
               : M1 -> M1
        -START : M1 -> -
               : -  -> -
        """)
    assert elements(text) == {}


def test_02_start_stop_latch():
    everywhere(LATCH, """
        +START : -  -> M1
        -START : M1 -> M1
        60s    : M1 -> M1
        +STOP  : M1 -> -
        -STOP  : -  -> -
        +START : -  -> M1
        """)


def test_03_a_sensor_clears_the_latch():
    everywhere(UNTIL_SENSOR, """
        +START : -  -> M1
        -START : M1 -> M1
        +S1    : M1 -> -
        -S1    : -  -> -
               : -  -> -
        """)
    latch = elements(UNTIL_SENSOR)["MOTOR_1"]
    assert (latch["set_when"], latch["reset_when"]) == ("START_BUTTON", "SENSOR_1")


def test_04_two_latched_motors_do_not_affect_each_other():
    everywhere(TWO, """
        +START : -     -> M1
        -START : M1    -> M1
        +S1    : M1    -> M1 M2
        -S1    : M1 M2 -> M1 M2
        +STOP  : M1 M2 -> M2
        -STOP  : M2    -> M2
        +START : M2    -> M1 M2
        -START : M1 M2 -> M1 M2
        +S2    : M1 M2 -> M1
        """)


def test_05_several_memory_bits():
    everywhere(TWO_DELAYS, """
        +START : -                      -> RUN_SEQ
        -START : RUN_SEQ                -> RUN_SEQ
        3s +S1 : RUN_SEQ                -> RUN_SEQ RUN_SEQ_2
        -S1 2s : RUN_SEQ RUN_SEQ_2      -> RUN_SEQ RUN_SEQ_2 M1
        +STOP  : RUN_SEQ RUN_SEQ_2 M1   -> RUN_SEQ_2
        -STOP 3s : RUN_SEQ_2            -> RUN_SEQ_2 M2
        +S2    : RUN_SEQ_2 M2           -> -
        """)
    found = elements(TWO_DELAYS)
    assert {n: (m["owner"], m["set_when"], m["reset_when"]) for n, m in found.items() if m["kind"] == "RUN_STATE"} == {
        "RUN_SEQ": ("MOTOR_1", "START_BUTTON", "STOP_BUTTON"), "RUN_SEQ_2": ("MOTOR_2", "SENSOR_1", "SENSOR_2")}


def test_06_reset_wins_in_the_same_scan():
    everywhere("Set Motor 1 when Start is pressed. Reset Motor 1 when Stop is pressed.", """
        +START +STOP : -  -> -
                     : -  -> -
        -STOP -START : -  -> -
        +START       : -  -> M1
        +STOP        : M1 -> -
        -START       : -  -> -
        -STOP        : -  -> -
        """)


def test_07_stop_during_a_running_sequence_clears_every_step():
    everywhere(SEQUENCE, """
        +START    : -                       -> ACCEPTED SEEN RUN STEP1 M1
        -START    : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        5s        : RUN STEP1 M1            -> RUN STEP1 STEP1_TIME M1
                  : RUN STEP1 STEP1_TIME M1 -> RUN STEP2 M1 M2
        +STOP     : RUN STEP2 M1 M2         -> ABORT
        -STOP     : ABORT                   -> ABORT
        10s +S1   : ABORT                   -> ABORT
        """)


def test_08_reset_during_the_delay_forgets_the_time_already_waited():
    everywhere(FINITE, """
        +START    : -                       -> ACCEPTED SEEN RUN STEP1 M1
        -START    : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        4s        : RUN STEP1 M1            -> RUN STEP1 M1
        +RESET    : RUN STEP1 M1            -> -
        -RESET 5s : -                       -> -
        +START    : -                       -> ACCEPTED SEEN RUN STEP1 M1
        -START    : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        4s        : RUN STEP1 M1            -> RUN STEP1 M1
        1s        : RUN STEP1 M1            -> RUN STEP1 STEP1_TIME M1
                  : RUN STEP1 STEP1_TIME M1 -> RUN STEP2 M2
        """)


def test_09_repeated_start_changes_nothing_while_running():
    everywhere(LATCH, """
        +START : -  -> M1
        -START : M1 -> M1
        +START : M1 -> M1
        -START : M1 -> M1
        """)
    everywhere(SEQUENCE, """
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        -START : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        3s     : RUN STEP1 M1             -> RUN STEP1 M1
        +START : RUN STEP1 M1             -> SEEN RUN STEP1 M1
        -START 2s : SEEN RUN STEP1 M1     -> RUN STEP1 STEP1_TIME M1
               : RUN STEP1 STEP1_TIME M1  -> RUN STEP2 M1 M2
        +START : RUN STEP2 M1 M2          -> SEEN RUN STEP2 M1 M2
        -START : SEEN RUN STEP2 M1 M2     -> RUN STEP2 M1 M2
        """)


def test_10_a_finished_sequence_leaves_nothing_that_acts():
    """The last step only says 'finished'. It switches nothing on, and the next start or a stop clears it."""
    finished = """
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        -START : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        5s     : RUN STEP1 M1             -> RUN STEP1 STEP1_TIME M1
               : RUN STEP1 STEP1_TIME M1  -> RUN STEP2 M2
               : RUN STEP2 M2             -> RUN STEP2 M2
        3s     : RUN STEP2 M2             -> RUN STEP2 STEP2_TIME M2
               : RUN STEP2 STEP2_TIME M2  -> RUN STEP3
        60s    : RUN STEP3                -> RUN STEP3
        """
    everywhere(FINITE, finished + """
        +START : RUN STEP3                -> ACCEPTED SEEN RUN STEP1 M1
        """)
    everywhere(FINITE, finished + """
        +STOP  : RUN STEP3                -> -
        -STOP  : -                        -> -
        """)


# ── 11: without power ──

def test_11_power_failure_clears_what_is_not_retained():
    for style in STYLES:
        program = Program(TWO + " Motor 2 must resume after a power failure.", style)
        follow(program, """
            +START : -                    -> M1
            +S1    : M1                   -> M1 MOTOR_2_RUN M2
            -START -S1 : M1 MOTOR_2_RUN M2 -> M1 MOTOR_2_RUN M2
            POWER  : M1 MOTOR_2_RUN M2    -> MOTOR_2_RUN
                   : MOTOR_2_RUN          -> MOTOR_2_RUN M2
            +S2    : MOTOR_2_RUN M2       -> -
            POWER  : -                    -> -
            -S2    : -                    -> -
            """)
    found = elements(TWO + " Motor 2 must resume after a power failure.")
    assert {n: m["retain"] for n, m in found.items()} == {"MOTOR_1": False, "MOTOR_2_RUN": True}


def test_11_a_stop_pressed_when_power_returns_wins_over_the_retained_state():
    for style in STYLES:
        for power_up in POWER_UPS:
            program = Program(RESUMES, style, power_up)
            follow(program, """
                       : -              -> -
                +START : -              -> MOTOR_1_RUN M1
                -START : MOTOR_1_RUN M1 -> MOTOR_1_RUN M1
                POWER  : MOTOR_1_RUN M1 -> MOTOR_1_RUN
                +STOP  : MOTOR_1_RUN    -> -
                -STOP  : -              -> -
                """)


def test_11_a_sequence_does_not_continue_after_a_power_failure():
    follow(Program(SEQUENCE), """
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        -START : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        4s     : RUN STEP1 M1             -> RUN STEP1 M1
        POWER  : RUN STEP1 M1             -> -
        1s     : -                        -> -
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        -START : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        4s     : RUN STEP1 M1             -> RUN STEP1 M1
        1s     : RUN STEP1 M1             -> RUN STEP1 STEP1_TIME M1
        """)


def test_11_the_first_scan_clears_a_plc_that_keeps_all_its_memory():
    """Some controllers keep every bit unless told otherwise. Only the first scan can clear them then."""
    for style in STYLES:
        program = Program(SEQUENCE, style, "FIRST_SCAN")
        everything = {r.coil for r in program.plcs["rungs"].rungs} - {FIRST_SCAN_DONE}
        follow(program, """
                   : -                        -> -
            +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
            -START : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
            POWER  : RUN STEP1 M1             -> RUN STEP1 M1
                   : RUN STEP1 M1             -> -
                   : -                        -> -
            """, everything)
        program = Program(RESUMES, style, "FIRST_SCAN")
        follow(program, """
                   : -              -> -
            +START : -              -> MOTOR_1_RUN M1
            -START : MOTOR_1_RUN M1 -> MOTOR_1_RUN M1
            POWER  : MOTOR_1_RUN M1 -> MOTOR_1_RUN M1
                   : MOTOR_1_RUN M1 -> MOTOR_1_RUN M1
            """, {"MOTOR_1", "MOTOR_1_RUN"})


def test_11_a_count_is_kept_only_on_request():
    pieces = """
        +S1 : - -> -
        -S1 : - -> -
        +S1 : - -> -
        -S1 : - -> -
        POWER : - -> -
        """
    follow(Program(COUNT), pieces + """
        +S1 : - -> -
        -S1 : - -> -
        """)
    kept = COUNT + " Keep the count when power is lost."
    follow(Program(kept), pieces + """
        +S1 : -    -> LAMP
        -S1 : LAMP -> LAMP
        +RESET : LAMP -> -
        """)
    assert [m["retain"] for m in elements(kept).values() if m["kind"] == "COUNTER"] == [True]
    assert [m["retain"] for m in elements(COUNT).values() if m["kind"] == "COUNTER"] == [False]


def test_11_the_first_scan_clears_a_count_unless_it_is_to_be_kept():
    """On a PLC that keeps every count."""
    for text, third in ((COUNT, "-"), (COUNT + " Keep the count when power is lost.", "LAMP")):
        for style in STYLES:
            follow(Program(text, style, "FIRST_SCAN"), f"""
                      : - -> -
                +S1   : - -> -
                -S1   : - -> -
                +S1   : - -> -
                -S1   : - -> -
                POWER : - -> -
                      : - -> -
                +S1   : - -> {third}
                """, {"INDICATOR_LAMP"})


def test_11_an_unexpected_restart_is_announced():
    result = process_text(RESUMES)
    assert result["memory"]["restarts_by_itself"] == ["MOTOR_1"]
    assert "MOTOR_1 can start by itself as soon as power returns" in messages(result, "warning")
    assert process_text(LATCH)["memory"]["restarts_by_itself"] == []


@pytest.mark.parametrize("text, reason", [
    (SEQUENCE + " The sequence must continue where it stopped after a power failure.", "The position in the sequence is not kept"),
    ("Start Motor 1 five seconds after Start is pressed and keep it running until Stop is pressed. The timer must keep its "
     "elapsed time when power is lost.", "The elapsed time of a timer is not kept"),
])
def test_11_retention_that_cannot_be_given_is_refused_openly(text, reason):
    result = process_text(text)
    assert reason in messages(result, "error")
    assert not any(m["retain"] for m in result["memory"]["elements"])


def test_11_a_level_start_cannot_promise_to_stay_off():
    result = process_text("Start Motor 1 when Sensor 1 is active. Motor 1 must not restart after a power failure.")
    assert "it must not start by itself after a power failure" in result["ir_validation"]["withheld"]["MOTOR_1"]


# ── 12: missing reset conditions ──

def test_12_a_latch_without_a_reset_is_reported_and_none_is_invented():
    everywhere(NO_STOP, """
        +START : -  -> M1
        -START : M1 -> M1
        +STOP  : M1 -> M1
        +RESET : M1 -> M1
        """)
    result = process_text(NO_STOP)
    assert "no explicit stop condition" in messages(result, "warning")
    assert elements(NO_STOP)["MOTOR_1"]["reset_when"] is None


def test_12_a_run_bit_without_a_reset_is_reported():
    text = "Start Motor 1 five seconds after Start is pressed and keep it running."
    assert "no instruction resets it" in messages(process_text(text), "warning")
    assert elements(text)["RUN_SEQ"]["reset_when"] is None


def test_12_a_hold_without_a_start_never_switches_on():
    text = "Keep Motor 1 running until Stop is pressed."
    everywhere(text, """
              : - -> -
        +STOP : - -> -
        -STOP : - -> -
        """)
    assert "nothing starts it" in messages(process_text(text), "warning")
    assert elements(text)["MOTOR_1"]["set_when"] is None


def test_12_a_start_without_a_condition_is_reported():
    assert "it is on as soon as the PLC runs" in messages(process_text("Set Motor 1 ON."), "warning")


# ── 13 and 14: allocation ──

SENTENCES = [text for text, _ in load()] + [text for text, _ in load_sequences()]


@pytest.fixture(scope="module")
def corpus():
    return {text: process_text(text) for text in SENTENCES}


def test_13_every_stored_state_has_one_identity_one_owner_and_a_described_life(corpus):
    seen = 0
    for text, result in corpus.items():
        found = result["memory"]["elements"]
        seen += len(found)
        for key in ("id", "address"):
            values = [m[key] for m in found]
            assert all(values) and len(values) == len(set(values)), (text, key, values)
        assert not set(inputs_of(result)) & {m["id"] for m in found}, text
        for m in found:
            assert m["purpose"] and m["owner"] and m["rungs"] and m["initial"] is False, (text, m)
            assert m["set_when"] or "nothing starts it" in messages(result, "warning"), (text, m)
            assert m["instructions"] or m["owner"].startswith("SEQ") or "_WAS_" in m["id"], (text, m)
            if m["reset_when"] is None and m["kind"] != "COUNTER":
                assert re.search("no explicit stop|no instruction resets it|it runs once as soon as", messages(result, "warning")), text
    assert seen > 500


def test_13_the_map_lists_exactly_the_stored_states_of_the_ladder(corpus):
    for text, result in corpus.items():
        rungs = result["program"]["rungs"]
        expected = {r["outputs"][0]["name"] for r in rungs if r["outputs"][0]["address"].startswith("M")}
        expected |= {e["target"] for e in result["logic"] if e["held"]}
        expected |= {(e["timer"] or e["counter"])["id"] for e in result["logic"] if e["timer"] or e["counter"]}
        found = {m["id"]: m for m in result["memory"]["elements"]}
        assert set(found) == expected, text
        address = {c["name"]: c["address"] for r in rungs for c in r["outputs"]}
        assert all(m["address"] == address.get(n, m["address"]) for n, m in found.items()), text
        for name, m in found.items():
            assert len(re.findall(rf"^    {re.escape(name)} : ", result["memory"]["declarations"], re.M)) == 1, (text, name)
            retained = result["memory"]["declarations"].partition("VAR RETAIN")[2]
            assert (f"    {name} : " in retained) == m["retain"], (text, name)


def test_13_no_bit_is_written_by_two_rungs(corpus):
    for text, result in corpus.items():
        for bits in ([e["target"] for e in result["logic"]], [r["outputs"][0]["address"] for r in result["program"]["rungs"]]):
            assert len(bits) == len(set(bits)), text


def test_13_two_devices_with_the_same_delay_get_their_own_timers():
    text = ("Start Motor 1 five seconds after Start is pressed and keep it running until Stop is pressed. "
            "Start Motor 2 five seconds after Start is pressed and keep it running until Sensor 2 is active.")
    timers = [m for m in elements(text).values() if m["kind"] == "TIMER"]
    assert [m["owner"] for m in timers] == ["MOTOR_1", "MOTOR_2"] and len({m["address"] for m in timers}) == 2


def parts(text: str, power_up: PowerUp = PowerUp.INITIAL_VALUES):
    ir = ProgramIR.model_validate(process_text(text)["ir"])
    plans = validate_ir(ir).sequences.plans
    equations = build_equations(ir, (), plans)
    return ir, plans, clear_in_first_scan(equations) if power_up == PowerUp.FIRST_SCAN else equations


def altered(equations: list[Equation], target: str, **new) -> list[Equation]:
    assert target in {e.target for e in equations}
    return [e.model_copy(update=new) if e.target == target else e for e in equations]


def bit(name: str, **parts_) -> Equation:
    return Equation(target=name, role=Role.MEMORY, title=name, **parts_)


START, STOP, S1 = (Device(id=n) for n in ("START_BUTTON", "STOP_BUTTON", "SENSOR_1"))

FAULTS = {
    "13 one bit for two devices": (
        TWO_DELAYS, lambda e: altered([x for x in e if x.target != "RUN_SEQ_2"], "MOTOR_2", start=Memory(id="RUN_SEQ")),
        "the memory bit RUN_SEQ would be shared by MOTOR_1 and MOTOR_2"),
    "13 a step used by a stranger": (
        FINITE + " Independently, turn on the fan when Sensor 1 is active.", lambda e: altered(e, "FAN", start=Memory(id="SEQ1_STEP1")),
        "the memory bit SEQ1_STEP1 would be shared"),
    "14 a bit nobody reads": (
        LATCH, lambda e: [*e, bit("MOTOR_1_FLAG", start=START)], None),
    "14 a run bit nobody reads": (
        TWO_DELAYS, lambda e: altered(e, "MOTOR_2", start=S1), "the memory bit RUN_SEQ_2 is set but never used"),
    "14 a state nothing can reach": (
        LATCH, lambda e: altered(e, "MOTOR_1", start=all_of([START, STOP])), "nothing can ever set MOTOR_1"),
    "set without a trigger": (
        TWO_DELAYS, lambda e: altered(e, "RUN_SEQ", start=Constant(value=True)),
        "RUN_SEQ would be set all the time, without a command"),
    "a momentary output that latches": (
        "Motor 1 should run only while the Start button is pressed.", lambda e: altered(e, "MOTOR_1", held=True),
        "MOTOR_1 would stay on after its start condition has gone, which no instruction asks for"),
    "a stop that leaves the run bit set": (
        TWO_DELAYS, lambda e: altered(e, "RUN_SEQ", blocks=()), "would leave RUN_SEQ set"),
    "steps that work without the run bit": (
        SEQUENCE, lambda e: altered(e, "SEQ1_STEP2", blocks=()), "steps left over from an earlier run could switch something on"),
    "a sequence that Stop does not clear": (
        SEQUENCE, lambda e: altered(e, "SEQ1_RUN", blocks=()), "Stop would not clear every step"),
    "a sequence that Reset does not clear": (
        FINITE, lambda e: altered(e, "SEQ1_RUN", blocks=tuple(b for b in next(x for x in e if x.target == "SEQ1_RUN").blocks
                                                              if b.kind.value != "RESET")), "Reset would not clear every step"),
}


@pytest.mark.parametrize("text", dict.fromkeys(f[0] for f in FAULTS.values()))
def test_correct_memory_passes(text):
    ir, plans, equations = parts(text)
    assert check_memory(ir, equations, plans).failures == {}


@pytest.mark.parametrize("fault", [f for f, (_, _, why) in FAULTS.items() if why])
def test_wrong_memory_is_rejected(fault):
    text, damage, reason = FAULTS[fault]
    ir, plans, equations = parts(text)
    failures = check_memory(ir, damage(equations), plans).failures
    assert failures and any(reason in why for why, _ in failures.values()), failures


@pytest.mark.parametrize("fault", FAULTS)
def test_wrong_memory_never_reaches_the_ladder(fault, monkeypatch):
    """Whichever check finds it: the device is withheld and the user is told."""
    text, damage, _ = FAULTS[fault]
    real = ir_validator.build_equations
    complete = {e.target for e in parts(text)[2]}

    def damaged(*a, **k):
        found = real(*a, **k)  # it is called again without the devices that have been withheld
        return damage(found) if {e.target for e in found} == complete else found
    monkeypatch.setattr(ir_validator, "build_equations", damaged)
    result = process_text(text)
    assert result["ir_validation"]["withheld"] and messages(result, "error"), "the damaged memory was accepted"


def test_13_two_equations_for_one_bit_get_one_address_and_are_refused(monkeypatch):
    _, _, equations = parts(TWO_DELAYS)
    assert list(allocate([*equations, equations[0]]).values()) == ["M0", "M1"]
    real = ir_validator.build_equations

    def doubled(*a, **k):
        found = real(*a, **k)
        return [*found, *found[:1]]
    monkeypatch.setattr(ir_validator, "build_equations", doubled)
    result = process_text(TWO_DELAYS)
    assert "MOTOR_1" in result["ir_validation"]["withheld"]


# ── 15: stale memory ──

def test_15_no_memory_content_can_start_a_stopped_sequence():
    """With the run bit off, whatever is left in the steps is cleared in one scan and switches nothing on."""
    r = random.Random(8)
    for text in (SEQUENCE, FINITE):
        for style in STYLES:
            program = Program(text, style)
            steps = sorted({c.coil for c in program.plcs["rungs"].rungs if "_STEP" in c.coil})
            for _ in range(40):
                left = {b: r.random() < 0.5 for b in steps}
                for plc in program.plcs.values():
                    plc.on.update(left)
                before, after = program.scan()
                assert before == {b for b, on in left.items() if on} and after == set(), (style, before, after)


def test_15_no_memory_content_survives_the_first_scan(corpus):
    """Random contents of the whole memory, as a PLC that keeps everything could have them after a power failure."""
    r = random.Random(9)
    for text in r.sample(SENTENCES, 60) + [SEQUENCE, FINITE, TWO, TWO_DELAYS]:
        lasting = {e["target"] for e in corpus[text]["logic"] if e["held"] or e["role"] == "OUTPUT"} if text in corpus else None
        style = r.choice(STYLES)
        program, fresh = Program(text, style, "FIRST_SCAN"), Program(text, style, "FIRST_SCAN")
        inputs = inputs_of(program.result)
        for _ in range(3):
            contents = {c.coil: r.random() < 0.5 for c in program.plcs["rungs"].rungs}
            signals = {i: r.random() < 0.5 for i in inputs}
            program.power_cycle()
            fresh.power_cycle(set())
            for plc in program.plcs.values():
                plc.on.update(contents | {FIRST_SCAN_DONE: False})
            before, after = program.scan(**signals)
            assert before == {c for c, on in contents.items() if on} - {FIRST_SCAN_DONE}
            clean = fresh.scan(**signals)[1]
            if lasting is not None:
                after, clean = after & lasting, clean & lasting
            assert after == clean, (text, style, signals, before)


def test_15_a_first_scan_that_forgets_a_bit_is_found():
    _, _, equations = parts(SEQUENCE, PowerUp.FIRST_SCAN)
    assert check_first_scan(equations) == {}
    unprotected = [e.model_copy(update={"blocks": tuple(b for b in e.blocks if b.kind.value != "POWER_UP")})
                   for e in equations]
    assert "SEQ1_RUN" in check_first_scan(unprotected)


def test_15_a_new_start_after_an_abort_begins_with_the_first_step():
    everywhere(SEQUENCE, """
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        -START : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        5s     : RUN STEP1 M1             -> RUN STEP1 STEP1_TIME M1
               : RUN STEP1 STEP1_TIME M1  -> RUN STEP2 M1 M2
        +S1    : RUN STEP2 M1 M2          -> RUN STEP3 M1
        -S1    : RUN STEP3 M1             -> RUN STEP3 M1
        +STOP  : RUN STEP3 M1             -> -
        -STOP  : -                        -> -
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        -START : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        +STOP  : RUN STEP1 M1             -> ABORT
        -STOP  : ABORT                    -> ABORT
        +START : ABORT                    -> ACCEPTED SEEN RUN STEP1 M1
        """)


def test_15_a_start_button_held_through_a_stop_does_not_start_again():
    everywhere(SEQUENCE, """
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        +STOP  : ACCEPTED SEEN RUN STEP1 M1 -> SEEN ABORT
        -STOP  : SEEN ABORT               -> SEEN ABORT
        -START : SEEN ABORT               -> ABORT
        """)


# ── The table tells the truth ──

def test_the_set_and_reset_conditions_in_the_table_are_what_the_plc_does(corpus):
    """Random runs of the drawing: a stored bit only changes when the text shown to the user says so."""
    r = random.Random(10)
    checked = 0

    def true(text: str, on) -> bool:
        text = re.sub(r"RISING\((\w+)\)", r"(\1 AND \1_WAS_OFF)", text)
        text = re.sub(r"FALLING\((\w+)\)", r"(NOT \1 AND \1_WAS_ON)", text)
        words = {"AND": "and", "OR": "or", "NOT": "not"}
        return eval(re.sub(r"[A-Z_][\w.]*", lambda m: words.get(m.group(), f"on[{m.group()!r}]"), text), {"on": on})

    for text in [t for t in SENTENCES if any(m["lifetime"] == "LATCHED" and m["kind"] != "COUNTER"
                                             for m in corpus[t]["memory"]["elements"])]:
        program = Program(text)
        memory = {m["id"]: m for m in program.result["memory"]["elements"]}
        order = [c.coil for c in program.plcs["rungs"].rungs]
        timed = {m["read_by"][0] for m in memory.values() if m["kind"] in ("TIMER", "COUNTER")}  # the simulator decides those
        inputs = inputs_of(program.result)
        for _ in range(60):
            signals = {i: r.random() < 0.35 for i in inputs}
            before, after = program.scan(r.choice([0.0, 1.0, 4.0]), **signals)
            for name in [n for n in order if n in memory and n not in timed]:
                # A rung sees the new state of the rungs above it and the old state of those below it.
                on = {c: c in (after if order.index(c) < order.index(name) else before) for c in order} | signals
                on |= {f"{t}.DONE": on[m["read_by"][0]] for t, m in memory.items() if m["kind"] in ("TIMER", "COUNTER")}
                sets = bool(memory[name]["set_when"]) and true(memory[name]["set_when"], on)
                if memory[name]["lifetime"] == "FOLLOWS":
                    assert (name in after) == sets, (text, name, before, after)
                    continue
                resets = bool(memory[name]["reset_when"]) and true(memory[name]["reset_when"], on)
                assert (name in after) == ((sets or name in before) and not resets), (text, name, before, after)
                checked += 1
    assert checked > 5000


# ── Momentary, latched or unclear: what the words mean ──

HELD, MOMENTARY = True, False


@pytest.mark.parametrize("text, held", [
    ("Motor 1 should run only while Start is pressed.", MOMENTARY),
    ("Motor 1 runs as long as Start is held down.", MOMENTARY),
    ("Start Motor 1 when Start is pressed.", MOMENTARY),
    ("Start Motor 1 when Start is pressed. Do not latch Motor 1.", MOMENTARY),
    ("Start Motor 1 when Sensor 1 is active. Stop Motor 1 when Stop is pressed.", MOMENTARY),
    ("Press Start once to turn on Motor 1. Stop it when Stop is pressed.", HELD),
    ("Start Motor 1 when Start is pressed. Stop it when Stop is pressed.", HELD),
    ("Motor 1 is started by Start and stopped by Stop.", HELD),
    ("Motor 1 is switched on when Start is pressed and switched off when Stop is pressed.", HELD),
    ("Set Motor 1 when Sensor 1 is active. Reset Motor 1 when Sensor 2 is active.", HELD),
    ("Latch Motor 1 when Start is pressed. Unlatch it when Stop is pressed.", HELD),
    ("Set Motor 1 when Start is pressed. Clear the latch of Motor 1 when Stop is pressed.", HELD),
])
def test_only_what_is_meant_to_stay_on_is_latched(text, held):
    result = process_text(text)
    assert result["ir_validation"]["status"] == "valid", messages(result, "error")
    assert [e["held"] for e in result["logic"] if e["target"] == "MOTOR_1"] == [held]


def test_an_unstated_hold_is_an_announced_assumption():
    result = process_text("Start Motor 1 when Start is pressed. Stop it when Stop is pressed.")
    assert "Assumption: MOTOR_1 keeps running after START_BUTTON is released" in messages(result, "warning")
    assert "Assumption" not in messages(process_text(LATCH), "warning")


def test_each_device_keeps_its_own_reset():
    """'Reset A when X and B when Y': Y must not become part of the condition for A."""
    everywhere("Set Motor 1 and Motor 2 when Start is pressed. Reset Motor 1 when Sensor 1 is active and Motor 2 when Stop is "
               "pressed.", """
        +START : -     -> M1 M2
        -START : M1 M2 -> M1 M2
        +S1    : M1 M2 -> M2
        -S1    : M2    -> M2
        +STOP  : M2    -> -
        """)


def test_an_exception_to_the_hold_ends_the_run():
    """'Keep it running unless S1 is active': S1 has to stop it, not only to prevent the start."""
    everywhere("Start Motor 1 when Start is pressed and keep it running unless Sensor 1 is active. Stop it when Stop is pressed.", """
        +START : -  -> M1
        -START : M1 -> M1
        +S1    : M1 -> -
        -S1    : -  -> -
        """)
    assert elements("Keep Motor 1 running unless Sensor 1 is active.") == {}


def test_clear_all_sequence_states():
    everywhere("Start Motor 1 when Start is pressed. After 5 seconds stop Motor 1 and start Motor 2. After 3 seconds stop "
               "Motor 2. Clear all sequence states when Stop is pressed.", """
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        -START 5s : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        5s     : RUN STEP1 M1             -> RUN STEP1 STEP1_TIME M1
               : RUN STEP1 STEP1_TIME M1  -> RUN STEP2 M2
        +STOP  : RUN STEP2 M2             -> ABORT
        -STOP 9s : ABORT                  -> ABORT
        """)


# ── Sentences about the memory itself ──

UNCLEAR = "UNCLEAR"


@pytest.mark.parametrize("text, inputs, expected", [
    ("motor 1 cannot restart after a power failure", [], "NON_RETAIN"),
    ("nothing may start by itself when power returns", [], "NON_RETAIN"),
    ("after a power failure all motors must be off and wait for a new start", [], "NON_RETAIN"),
    ("motor 1 must stay off after a power failure until start is pressed again", ["START_BUTTON"], "NON_RETAIN"),
    ("make the latch of motor 1 non-retentive", [], "NON_RETAIN"),
    ("the count must be reset after a power failure", [], "NON_RETAIN"),
    ("motor 1 must not lose its state when power is lost", [], "RETAIN"),
    ("motor 1 must continue running after a power failure", [], "RETAIN"),
    ("the counter must keep its count during a power outage", [], "RETAIN"),
    ("the state of motor 1 must be retentive", [], "RETAIN"),
    ("stop has priority over start", [], "RESET_PRIORITY"),
    ("if start and stop are pressed at the same time, stop wins", [], "RESET_PRIORITY"),
    ("reset overrides set", [], "RESET_PRIORITY"),
    ("start has priority over stop", [], UNCLEAR),
    ("only motor 1 may restart after a power failure, motor 2 must not", [], UNCLEAR),
    ("motor 1 must resume after a power failure and motor 2 must not", [], UNCLEAR),
    ("stop motor 1 when stop is pressed or when power is lost", ["STOP_BUTTON"], UNCLEAR),
    ("stop motor 1 when stop is pressed", ["STOP_BUTTON"], None),
    ("switch the power supply fan on when sensor 1 is active", ["SENSOR_1"], None),
])
def test_sentences_about_stored_states(text, inputs, expected):
    reading = read_rule(text, inputs)
    found = reading and (reading.kind.value if reading.kind else UNCLEAR)
    assert found == expected
    assert (expected == UNCLEAR) == bool(reading and reading.problem)


def test_a_rule_is_separated_from_the_command_before_it():
    assert split_rules("keep it running until stop is pressed, and it must not restart after a power failure") == [
        "keep it running until stop is pressed", "it must not restart after a power failure"]
    assert split_rules("press start to run motor 1 and motor 2") == ["press start to run motor 1 and motor 2"]


def test_an_unclear_rule_withholds_the_device_it_concerns():
    result = process_text(LATCH + " Motor 1 must resume after a power failure and must not restart when power returns.")
    assert "It is not clear what should happen after a power failure" in result["ir_validation"]["withheld"]["MOTOR_1"]


def test_start_cannot_be_given_priority_over_stop():
    text = LATCH + " Start has priority over Stop."
    result = process_text(text)
    assert result["ir_validation"]["status"] != "valid" and "start has priority over stop" in messages(result, "error")
    everywhere(text, """
        +START +STOP : - -> -
        """)


def test_declarations_state_the_initial_value_and_the_retention():
    text = process_text(TWO + " Motor 2 must resume after a power failure.")["memory"]["declarations"]
    volatile, _, retained = text.partition("VAR RETAIN")
    assert volatile.startswith("VAR NON_RETAIN") and "    MOTOR_1 : BOOL := FALSE;" in volatile
    assert "    MOTOR_2_RUN : BOOL := FALSE;" in retained and "MOTOR_1" not in retained
    assert text.count("END_VAR") == 2


def test_stop_reset_and_power_failure_are_different_events():
    """A stop is remembered as an abort. A reset and a power failure leave no trace."""
    running = """
        +START : -                        -> ACCEPTED SEEN RUN STEP1 M1
        -START : ACCEPTED SEEN RUN STEP1 M1 -> RUN STEP1 M1
        """
    follow(Program(FINITE), running + "+STOP : RUN STEP1 M1 -> ABORT")
    follow(Program(FINITE), running + "+RESET : RUN STEP1 M1 -> -")
    follow(Program(FINITE), running + "POWER : RUN STEP1 M1 -> -")
    # An aborted run is no longer shown after a reset or a power failure, and neither starts anything.
    follow(Program(FINITE), running + """
        +STOP  : RUN STEP1 M1 -> ABORT
        -STOP  : ABORT        -> ABORT
        +RESET : ABORT        -> -
        -RESET : -            -> -
        """)
    follow(Program(FINITE), running + """
        +STOP  : RUN STEP1 M1 -> ABORT
        -STOP  : ABORT        -> ABORT
        POWER  : ABORT        -> -
               : -            -> -
        """)


def test_memory_uses_the_ir_and_not_the_text(monkeypatch):
    """The equations and the memory map come from the validated IR alone: changing the IR changes them, the text does not."""
    ir, plans, equations = parts(LATCH)
    ir.statements[0].text = "something else entirely"
    again = build_equations(ir, (), plans)
    assert [e.model_dump() for e in again] == [e.model_dump() for e in equations]
    for s in ir.states:
        s.held = False
    assert not any(e.held for e in build_equations(ir, (), plans))
    failures = check_memory(ir, equations, plans).failures
    assert "which no instruction asks for" in failures["MOTOR_1"][0]
