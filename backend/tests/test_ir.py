"""Semantic IR tests: exact meaning, information preservation, validation, round trip, ladder behaviour."""

import json
import math

import pytest
from pydantic import ValidationError

from plc import pipeline
from plc.ir_validator import validate_ir
from plc.logic_engine import build_rungs
from plc.parser import parse_compound_instruction
from plc.pipeline import process_text
from plc.preprocessor import preprocess
from plc.program_ir import ActionType, ProgramIR, Relationship, Resolution, SignalState

HEADLINE = (
    "Press Start to activate Motor 1. After 5 seconds, activate Motor 2 while keeping Motor 1 running. "
    "When Sensor 1 detects an object, turn OFF Motor 2."
)


def ir_of(text: str) -> ProgramIR:
    return ProgramIR.model_validate(process_text(text)["ir"])


def meaning(ir: ProgramIR) -> list[str]:
    return [o.trace.normalized for o in ir.operations]


def relations(ir: ProgramIR) -> set[tuple]:
    """Relationships with ids replaced by what they stand for."""
    def name(ref: str) -> str:
        op = next((o for o in ir.operations if o.id == ref), None)
        if op:
            return f"{op.action.value} {op.target}"
        condition = ir.condition(ref)
        return f"{condition.source} {condition.state.value}"
    return {(r.type.value, name(r.source), name(r.target), r.delay) for r in ir.relationships}


def messages(result: dict, severity: str) -> str:
    return "\n".join(i["message"] for i in result["program"]["issues"] if i["severity"] == severity)


class Ladder:
    """Scan-cycle simulator for generated rungs, written against the rung format, not the generator."""

    def __init__(self, text: str):
        self.result = process_text(text)
        self.rungs = self.result["program"]["rungs"]
        self.on: dict[str, bool] = {}
        self.elapsed = [0.0] * len(self.rungs)
        self.was_on = [False] * len(self.rungs)

    def _conducts(self, contacts) -> bool:
        return all(self.on.get(c["name"], False) == (c["contact"] == "NO") for c in contacts)

    def _scan(self, dt: float) -> None:
        for i, rung in enumerate(self.rungs):
            series, first = rung["inputs"][:rung["branch_start"]], rung["inputs"][rung["branch_start"]:]
            paths = ([first] if first or not rung["branches"] else []) + rung["branches"]
            power = self._conducts(series) and any(self._conducts(p) for p in paths)
            timer = rung["logic"]["timer"]
            if timer and timer["type"] == "TON":
                self.elapsed[i] = self.elapsed[i] + dt if power else 0.0
                power = power and self.elapsed[i] >= timer["preset"] - 1e-9
            elif timer:
                self.elapsed[i] = 0.0 if power else self.elapsed[i] + dt
                self.was_on[i] |= power
                power = power or (self.was_on[i] and self.elapsed[i] < timer["preset"] - 1e-9)
                self.was_on[i] = power
            self.on[rung["outputs"][0]["name"]] = power

    def run(self, seconds: float = 0.0, **signals: bool) -> set[str]:
        """Apply input changes, settle, let time pass; return energised outputs."""
        self.on.update(signals)
        for _ in range(4):
            self._scan(0.0)
        for _ in range(round(seconds * 10)):
            self._scan(0.1)
        return {n for n, v in self.on.items() if v and n.split("_")[0] in
                ("MOTOR", "PUMP", "FAN", "CONVEYOR", "CYLINDER", "ALARM", "SOLENOID", "INDICATOR")}

    def press(self, button: str) -> set[str]:
        self.run(**{button: True})
        return self.run(**{button: False})


# ── The ten required scenarios: exact operations, conditions and relationships ──

SCENARIOS = {
    "1 one motor start/stop": (
        "Start the motor when Start is pressed. Stop the motor when Stop is pressed.",
        ["TURN_ON MOTOR WHEN START_BUTTON ON", "TURN_OFF MOTOR WHEN STOP_BUTTON ON"],
        {("conditional", "START_BUTTON ON", "TURN_ON MOTOR", None),
         ("termination", "STOP_BUTTON ON", "TURN_OFF MOTOR", None)},
    ),
    "2 independent motors": (
        "Start Motor 1 when Sensor 1 is active and start Motor 2 when Sensor 2 is active.",
        ["TURN_ON MOTOR_1 WHEN SENSOR_1 ON", "TURN_ON MOTOR_2 WHEN SENSOR_2 ON"],
        {("conditional", "SENSOR_1 ON", "TURN_ON MOTOR_1", None),
         ("conditional", "SENSOR_2 ON", "TURN_ON MOTOR_2", None)},
    ),
    "3 sequential": (
        "Start Motor 1 when Start is pressed, then start Motor 2.",
        ["TURN_ON MOTOR_1 WHEN START_BUTTON ON", "TURN_ON MOTOR_2 WHEN MOTOR_1 ON"],
        {("conditional", "START_BUTTON ON", "TURN_ON MOTOR_1", None),
         ("sequential", "TURN_ON MOTOR_1", "TURN_ON MOTOR_2", None)},
    ),
    "4 timer": (
        "Start the conveyor 10 seconds after pressing Start.",
        ["TURN_ON CONVEYOR WHEN TMR1 done (TON 10.0s from START_BUTTON ON)"],
        {("conditional", "START_BUTTON ON", "TURN_ON CONVEYOR", 10.0)},
    ),
    "5 sensor": (
        "Start the conveyor when Start is pressed. When Sensor 1 detects a product, "
        "stop the conveyor and activate the cylinder.",
        ["TURN_ON CONVEYOR WHEN START_BUTTON ON", "TURN_OFF CONVEYOR WHEN SENSOR_1 ON",
         "TURN_ON CYLINDER WHEN SENSOR_1 ON"],
        {("conditional", "START_BUTTON ON", "TURN_ON CONVEYOR", None),
         ("termination", "SENSOR_1 ON", "TURN_OFF CONVEYOR", None),
         ("conditional", "SENSOR_1 ON", "TURN_ON CYLINDER", None)},
    ),
    "6 concurrent": (
        "Start Motor 1 and Motor 2 simultaneously when the start button is pressed.",
        ["TURN_ON MOTOR_1 WHEN START_BUTTON ON", "TURN_ON MOTOR_2 WHEN START_BUTTON ON"],
        {("conditional", "START_BUTTON ON", "TURN_ON MOTOR_1", None),
         ("conditional", "START_BUTTON ON", "TURN_ON MOTOR_2", None),
         ("concurrent", "TURN_ON MOTOR_1", "TURN_ON MOTOR_2", None)},
    ),
    "7 latching and reset": (
        "Press Start to turn on the motor after 5 seconds and keep it running until Stop is pressed. "
        "If Reset is pressed, reset the timer.",
        ["TURN_ON MOTOR WHEN TMR1 done (TON 5.0s from START_BUTTON ON)",
         "TURN_OFF MOTOR WHEN STOP_BUTTON ON", "RESET TMR1 WHEN RESET_BUTTON ON"],
        {("conditional", "START_BUTTON ON", "TURN_ON MOTOR", 5.0),
         ("termination", "STOP_BUTTON ON", "TURN_OFF MOTOR", None),
         ("reset", "RESET_BUTTON ON", "RESET TMR1", None)},
    ),
    "8 multiple timers": (
        "Start Motor 1 when Start is pressed. After 3 seconds, start Motor 2. After 7 seconds, start Motor 3.",
        ["TURN_ON MOTOR_1 WHEN START_BUTTON ON",
         "TURN_ON MOTOR_2 WHEN TMR1 done (TON 3.0s from MOTOR_1 ON)",
         "TURN_ON MOTOR_3 WHEN TMR2 done (TON 7.0s from MOTOR_2 ON)"],
        {("conditional", "START_BUTTON ON", "TURN_ON MOTOR_1", None),
         ("temporal", "TURN_ON MOTOR_1", "TURN_ON MOTOR_2", 3.0),
         ("temporal", "TURN_ON MOTOR_2", "TURN_ON MOTOR_3", 7.0)},
    ),
    "9 stop during a sequence": (
        "Press Start to begin a five-second delay before starting the motor. "
        "If Stop is pressed during the delay, cancel the sequence.",
        ["TURN_ON MOTOR WHEN TMR1 done (TON 5.0s from START_BUTTON ON)", "RESET MOTOR WHEN STOP_BUTTON ON"],
        {("conditional", "START_BUTTON ON", "TURN_ON MOTOR", 5.0),
         ("reset", "STOP_BUTTON ON", "RESET MOTOR", None)},
    ),
}


@pytest.mark.parametrize("text, operations, links", SCENARIOS.values(), ids=SCENARIOS)
def test_scenario_meaning(text, operations, links):
    ir = ir_of(text)
    assert meaning(ir) == operations
    assert relations(ir) == links
    assert not ir.unresolved
    assert validate_ir(ir).status == "valid"


@pytest.mark.parametrize("text, reason", [
    ("Start the motor when the machine is ready.", "machine is ready"),
    ("Stop it when the sensor activates.", ""),
    ("Start the motor after some time.", "no duration"),
    ("Frobnicate the motor when Sensor 1 activates.", "frobnicate"),
    ("Start motors 1 and 2 when the start button is pressed.", "'2'"),
])
def test_scenario_10_ambiguity_is_reported_and_generates_nothing(text, reason):
    result = process_text(text)
    assert result["program"]["rungs"] == []
    assert result["ir_validation"]["status"] == "incomplete"
    issues = " ".join(i["message"] + i["suggestion"] for i in result["program"]["issues"])
    assert reason in issues
    assert messages(result, "error")


# ── Structure: operations, conditions and states are distinct ──

def test_headline_example_separates_operations_conditions_and_states():
    ir = ir_of(HEADLINE)
    assert meaning(ir) == [
        "TURN_ON MOTOR_1 WHEN START_BUTTON ON",
        "TURN_ON MOTOR_2 WHEN TMR1 done (TON 5.0s from MOTOR_1 ON)",
        "TURN_OFF MOTOR_2 WHEN SENSOR_1 ON",
    ]
    assert relations(ir) == {
        ("conditional", "START_BUTTON ON", "TURN_ON MOTOR_1", None),
        ("temporal", "TURN_ON MOTOR_1", "TURN_ON MOTOR_2", 5.0),
        ("concurrent", "TURN_ON MOTOR_1", "TURN_ON MOTOR_2", None),
        ("termination", "SENSOR_1 ON", "TURN_OFF MOTOR_2", None),
    }
    assert [s.steps for s in ir.sequences] == [[["OP1"], ["OP2"]]]
    states = {(s.subject, s.value.value): s for s in ir.states}
    assert states["MOTOR_1", "ON"].held and not states["MOTOR_1", "ON"].exited_by
    assert not states["MOTOR_2", "ON"].held
    assert states["MOTOR_2", "ON"].exited_by == ["OP3"]
    assert states["MOTOR_2", "OFF"].entered_by == ["OP3"]


def test_devices_keep_type_instance_and_role():
    devices = {d.id: (d.type, d.instance, d.role.value) for d in ir_of(HEADLINE).devices}
    assert devices == {
        "START_BUTTON": ("START_BUTTON", None, "INPUT"), "MOTOR_1": ("MOTOR", 1, "OUTPUT"),
        "MOTOR_2": ("MOTOR", 2, "OUTPUT"), "SENSOR_1": ("SENSOR", 1, "INPUT"),
    }


def test_operations_trace_back_to_the_original_words():
    ir = ir_of(HEADLINE)
    op = ir.operations[1]
    source = next(s for s in ir.statements if s.id == op.trace.statements[0])
    assert "after 5 seconds" in source.text.lower() and op.trace.phrase in source.text.lower()
    assert op.trace.devices == ["MOTOR_2", "MOTOR_1"]
    assert op.resolution == Resolution.RESOLVED


def test_a_hold_traces_back_to_the_sentence_that_asked_for_it():
    ir = ir_of("Start Motor 1 when Start is pressed. After 5 seconds, start Motor 2. Keep both motors running.")
    assert {s.subject: s.statements for s in ir.states if s.held} == {"MOTOR_1": ["S1", "S3"], "MOTOR_2": ["S2", "S3"]}


def test_repeated_instruction_becomes_one_operation_traced_to_both_sentences():
    ir = ir_of("Start the motor when Start is pressed. When Start is pressed, turn on the motor.")
    assert meaning(ir) == ["TURN_ON MOTOR WHEN START_BUTTON ON"]
    assert ir.operations[0].trace.statements == ["S1", "S2"]


# ── Information preservation from text to ladder ──

PRESERVED = [
    (HEADLINE, {"START_BUTTON", "SENSOR_1", "MOTOR_1", "MOTOR_2"}, [5.0]),
    ("Start Motor 1, Motor 2 and the fan when the start button is pressed. "
     "Stop Motor 1, Motor 2 and the fan when the stop button is pressed.",
     {"START_BUTTON", "STOP_BUTTON", "MOTOR_1", "MOTOR_2", "FAN"}, []),
    ("Start Motor 1 five seconds after the start button is pressed. "
     "Start Motor 2 ten seconds after the push button is pressed.",
     {"START_BUTTON", "PUSH_BUTTON", "MOTOR_1", "MOTOR_2"}, [5.0, 10.0]),
    ("Start the motor only when Start is pressed, the safety interlock is active and the overload condition "
     "is healthy.", {"START_BUTTON", "SAFETY_INTERLOCK", "OVERLOAD_RELAY", "MOTOR"}, []),
    ("Start the pump when Tank 1 is empty and stop it when the tank becomes full.",
     {"LEVEL_LOW_1", "LEVEL_HIGH_1", "PUMP"}, []),
    ("Press Start to turn on the pump. After 1 minute 30 seconds, start the fan. Press Stop to stop both.",
     {"START_BUTTON", "STOP_BUTTON", "PUMP", "FAN"}, [90.0]),
    ("Start Motor 1 when Start is pressed. After 3 seconds, activate Motor 2. "
     "Once Motor 2 stops, wait 2 seconds and activate Motor 3. Stop Motor 2 when Sensor 1 activates.",
     {"START_BUTTON", "SENSOR_1", "MOTOR_1", "MOTOR_2", "MOTOR_3"}, [3.0, 2.0]),
]


@pytest.mark.parametrize("text, devices, delays", PRESERVED)
def test_nothing_is_lost_between_stages(text, devices, delays):
    result = process_text(text)
    ir = ProgramIR.model_validate(result["ir"])

    parsed = {e["name"] for p in result["parsed_sentences"] for e in p["inputs"] + p["outputs"]}
    spoken = [p.timer.preset for s in preprocess(text) for p in parse_compound_instruction(s) if p.timer]
    assert parsed <= devices, "identification invented a device"
    assert spoken == delays
    assert {d.id for d in ir.devices} == devices
    assert [t.preset for t in ir.timers] == delays

    rungs = result["program"]["rungs"]
    contacts = {c["name"] for r in rungs for c in r["inputs"] + [x for b in r["branches"] for x in b]}
    coils = [r["outputs"][0]["name"] for r in rungs]
    memory = {c["name"] for r in rungs for c in r["inputs"] + r["outputs"] + [x for b in r["branches"] for x in b]
              if c["address"].startswith("M")}
    assert (contacts | set(coils)) - memory == devices
    assert len(coils) == len(set(coils)), "two rungs drive one coil"
    assert [r["logic"]["timer"]["preset"] for r in rungs if r["logic"]["timer"]] == delays
    assert {o for r in rungs for o in r["operations"]} == {o.id for o in ir.operations}


@pytest.mark.parametrize("text", [t for t, *_ in SCENARIOS.values()] + [t for t, *_ in PRESERVED])
def test_round_trip_keeps_every_field_and_the_same_ladder(text):
    ir = ir_of(text)
    restored = ProgramIR.model_validate(json.loads(json.dumps(ir.model_dump(mode="json"))))
    assert restored == ir
    assert build_rungs(restored) == build_rungs(ir)
    assert validate_ir(restored).issues == validate_ir(ir).issues


def test_unknown_field_is_rejected_when_loading():
    data = ir_of(HEADLINE).model_dump(mode="json")
    data["operations"][0]["priority"] = 1
    with pytest.raises(ValidationError):
        ProgramIR.model_validate(data)


# ── Strict validation ──

def _duplicate_operation(ir): ir.operations.append(ir.operations[0].model_copy(deep=True))
def _unknown_target(ir): ir.operations[0].target = "MOTOR_9"
def _input_as_target(ir): ir.operations[0].target = "START_BUTTON"
def _dangling_condition(ir): ir.operations[0].trigger = [["C99"]]
def _empty_group(ir): ir.operations[0].trigger = [[]]
def _condition_without_source(ir): ir.conditions[0].source = "SENSOR_9"
def _missing_timer(ir): ir.timers.clear()
def _unknown_device_type(ir): ir.devices[0].id = ir.conditions[0].source = "WIDGET"
def _dangling_relationship(ir):
    ir.relationships.append(Relationship(id="R99", type="sequential", source="OP99", target="OP1"))
def _dangling_sequence(ir): ir.sequences[0].steps.append(["OP99"])
def _untraceable(ir): ir.operations[0].trace.statements = []


@pytest.mark.parametrize("damage", [
    _duplicate_operation, _unknown_target, _input_as_target, _dangling_condition, _empty_group,
    _condition_without_source, _missing_timer, _unknown_device_type, _dangling_relationship,
    _dangling_sequence, _untraceable,
])
def test_broken_ir_never_reaches_ladder_generation(damage, monkeypatch):
    ir = ir_of(HEADLINE)
    damage(ir)
    assert validate_ir(ir).status == "invalid"

    monkeypatch.setattr(pipeline, "build_ir", lambda _: ir)
    result = process_text(HEADLINE)
    assert result["program"]["rungs"] == []
    assert result["ir_validation"]["status"] == "invalid"
    assert "Invalid IR" in messages(result, "error")


@pytest.mark.parametrize("preset", [None, 0.0, -5.0, math.inf, math.nan])
def test_invalid_timer_value_withholds_the_device(preset):
    ir = ir_of(HEADLINE)
    ir.timers[0].preset = preset
    assert "MOTOR_2" in validate_ir(ir).withheld


@pytest.mark.parametrize("path, value", [
    (("timers", 0, "unit"), "minutes"), (("operations", 0, "action"), "EXPLODE"),
    (("conditions", 0, "state"), "MAYBE"), (("relationships", 0, "type"), "friendship"),
])
def test_values_outside_the_schema_are_rejected(path, value):
    data = ir_of(HEADLINE).model_dump(mode="json")
    collection, index, key = path
    data[collection][index][key] = value
    with pytest.raises(ValidationError):
        ProgramIR.model_validate(data)


def test_opposite_commands_under_one_condition_are_refused():
    result = process_text("Start the motor when Sensor 1 is active. Stop the motor when Sensor 1 is active.")
    assert result["program"]["rungs"] == []
    assert "opposite things under the same condition" in messages(result, "error")


def test_device_waiting_on_a_withheld_device_is_withheld_too():
    result = process_text("Start Motor 1 when the machine is ready. After 5 seconds, start Motor 2.")
    assert set(result["ir_validation"]["withheld"]) == {"MOTOR_1", "MOTOR_2"}
    assert result["program"]["rungs"] == []


def test_problem_with_one_device_does_not_block_an_unrelated_one():
    result = process_text("Start Motor 1 when the machine is ready. Start the pump when Sensor 1 is active.")
    assert set(result["ir_validation"]["withheld"]) == {"MOTOR_1"}
    assert [r["outputs"][0]["name"] for r in result["program"]["rungs"]] == ["PUMP"]


@pytest.mark.parametrize("text", [
    "Start the motor 5 seconds after Start is pressed. Start the motor when Sensor 1 is active. Stop the motor when Stop is pressed.",
    "Count up with Sensor 1 and count down with Sensor 2. Turn on the lamp when the count reaches 10.",
])
def test_logic_the_rungs_cannot_express_is_refused_not_approximated(text):
    result = process_text(text)
    assert result["program"]["rungs"] == []
    assert "No rung generated" in messages(result, "error")


# ── Behaviour of the generated ladder ──

def test_headline_example_behaviour():
    plc = Ladder(HEADLINE)
    assert plc.run() == set()
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert plc.run(4.8) == {"MOTOR_1"}
    assert plc.run(0.4) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(SENSOR_1=True) == {"MOTOR_1"}


def test_restart_after_a_sensor_clears_is_announced():
    """A level-based stop outside a sequence releases when the sensor clears. It must not be silent."""
    plc = Ladder("Start the pump when Start is pressed and keep it running. Start the fan when the pump is running. "
                 "Stop the fan when Sensor 1 is active.")
    assert plc.press("START_BUTTON") == {"PUMP", "FAN"}
    assert plc.run(SENSOR_1=True) == {"PUMP"}
    assert plc.run(SENSOR_1=False) == {"PUMP", "FAN"}
    assert "FAN will start again by itself" in messages(plc.result, "warning")


def test_a_device_stopped_inside_a_sequence_stays_stopped():
    """Motor 2 used to start again 5 seconds after Sensor 1 cleared."""
    plc = Ladder(HEADLINE)
    plc.press("START_BUTTON")
    assert plc.run(6) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(1, SENSOR_1=True) == {"MOTOR_1"}
    assert plc.run(20, SENSOR_1=False) == {"MOTOR_1"}


def test_stop_beats_start_and_seal_in():
    plc = Ladder("Press Start to turn on the motor and keep it running until Stop is pressed.")
    assert plc.press("START_BUTTON") == {"MOTOR"}
    assert plc.press("STOP_BUTTON") == set()
    assert plc.run(START_BUTTON=True, STOP_BUTTON=True) == set()


def test_stop_during_the_delay_cancels_it_and_a_new_start_is_a_full_delay():
    plc = Ladder(SCENARIOS["9 stop during a sequence"][0])
    plc.press("START_BUTTON")
    assert plc.run(3) == set()
    assert plc.press("STOP_BUTTON") == set()
    assert plc.run(10) == set()
    plc.press("START_BUTTON")
    assert plc.run(4.5) == set()
    assert plc.run(1) == {"MOTOR"}


def test_two_timed_sequences_do_not_share_state():
    plc = Ladder(PRESERVED[2][0])
    plc.press("PUSH_BUTTON")
    assert plc.run(9) == set()
    assert plc.run(2) == {"MOTOR_2"}


def test_delayed_stop_keeps_running_then_stops():
    plc = Ladder("Start the motor when the start button is pressed. "
                 "Stop the motor 10 seconds after the stop button is pressed.")
    assert plc.press("START_BUTTON") == {"MOTOR"}
    assert plc.press("STOP_BUTTON") == {"MOTOR"}
    assert plc.run(9) == {"MOTOR"}
    assert plc.run(2) == set()


@pytest.mark.parametrize("operator, truth", [("and", [0, 0, 0, 1]), ("or", [0, 1, 1, 1])])
def test_and_or_conditions(operator, truth):
    plc = Ladder(f"Start the pump when Sensor 1 {operator} Sensor 2 is active.")
    rows = [(False, False), (False, True), (True, False), (True, True)]
    assert [len(plc.run(SENSOR_1=a, SENSOR_2=b)) for a, b in rows] == truth


@pytest.mark.parametrize("stop, runs", [("Sensor 1 or Sensor 2", False), ("Sensor 1 and Sensor 2", True)])
def test_and_or_stop_conditions(stop, runs):
    plc = Ladder(f"Press Start to turn on the motor and keep it running. Stop the motor when {stop} is active.")
    plc.press("START_BUTTON")
    assert (plc.run(SENSOR_1=True) == {"MOTOR"}) == runs
    assert plc.run(SENSOR_1=True, SENSOR_2=True) == set()


# ── Regressions: each of these was once misread ──

@pytest.mark.parametrize("condition, state", [
    ("Sensor 1 is active", "ON"), ("Sensor 1 is not active", "OFF"), ("Sensor 1 is not blocked", "OFF"),
    ("Sensor 1 no longer detects an object", "OFF"), ("Sensor 1 is released", "OFF"),
    ("the safety door is closed", "ON"), ("the safety door is open", "OFF"),
    ("the safety door is not closed", "OFF"), ("the valve is open", "ON"), ("the valve is closed", "OFF"),
    ("the pressure sensor is high", "ON"), ("the pressure sensor is low", "OFF"),
    ("the overload is healthy", "OFF"), ("the overload trips", "ON"),
    ("the safety interlock is healthy", "ON"), ("the tank is empty", "ON"), ("the tank is full", "ON"),
])
def test_state_words(condition, state):
    ir = ir_of(f"Start the motor when {condition}.")
    assert [c.state for c in ir.conditions] == [SignalState(state)]
    assert [o.action for o in ir.operations] == [ActionType.TURN_ON]


def test_unless_inverts_the_condition():
    assert meaning(ir_of("Start the motor unless Sensor 1 is active.")) == ["TURN_ON MOTOR WHEN SENSOR_1 OFF"]


def test_unknown_state_word_is_an_announced_assumption():
    result = process_text("Start the motor when Sensor 1 is dirty.")
    assert "'sensor 1 is dirty' was read as SENSOR_1 being ON" in messages(result, "warning")


@pytest.mark.parametrize("wording", [
    "Do not start the motor when the safety door is open.",
    "Don't start the motor when the safety door is open.",
    "Do not let the motor run when the safety door is open.",
    "Never allow the motor to start when the safety door is open.",
    "The motor must not be allowed to run when the safety door is open.",
    "Prevent the motor from starting when the safety door is open.",
])
def test_every_form_of_prohibition_inhibits(wording):
    plc = Ladder(f"Start the motor when Start is pressed. {wording}")
    assert plc.run(SAFETY_DOOR=False, START_BUTTON=False) == set()
    assert plc.run(START_BUTTON=True) == set()
    assert plc.run(SAFETY_DOOR=True) == {"MOTOR"}


def test_contradictory_start_and_never_start_is_refused():
    result = process_text("Start the motor when Start is pressed. Never allow the motor to start.")
    assert result["program"]["rungs"] == []
    assert "also told never to start" in messages(result, "error")


@pytest.mark.parametrize("text, expected", [
    ("Close the valve when Sensor 1 is active.", "TURN_OFF SOLENOID WHEN SENSOR_1 ON"),
    ("Open the valve when Sensor 1 is active.", "TURN_ON SOLENOID WHEN SENSOR_1 ON"),
    ("Retract the cylinder when Sensor 1 is active.", "TURN_OFF CYLINDER WHEN SENSOR_1 ON"),
    ("Silence the alarm when Sensor 1 is active.", "TURN_OFF ALARM WHEN SENSOR_1 ON"),
    ("When the start button is pressed, stop the motor.", "TURN_OFF MOTOR WHEN START_BUTTON ON"),
])
def test_verbs_that_were_read_as_start(text, expected):
    assert meaning(ir_of(text)) == [expected]


def test_cancelling_a_delay_resets_the_timer_instead_of_starting_one():
    text = "Start the motor after 5 seconds, but cancel the delay if Stop is pressed."
    assert meaning(ir_of(text)) == ["TURN_ON MOTOR WHEN TMR1 done (TON 5.0s)", "RESET TMR1 WHEN STOP_BUTTON ON"]
    plc = Ladder(text)
    assert plc.run(20, STOP_BUTTON=True) == set()


@pytest.mark.parametrize("text, expected", [
    ("Emergency stop stops the pump.", ["TURN_OFF PUMP WHEN EMERGENCY_STOP ON"]),
    ("The start button starts the motor and the stop button stops the motor.",
     ["TURN_ON MOTOR WHEN START_BUTTON ON", "TURN_OFF MOTOR WHEN STOP_BUTTON ON"]),
    ("Sensor 1 turns on the fan. Sensor 2 turns off the fan.",
     ["TURN_ON FAN WHEN SENSOR_1 ON", "TURN_OFF FAN WHEN SENSOR_2 ON"]),
    ("When Sensor 1 activates, the pump starts and the fan stops.",
     ["TURN_ON PUMP WHEN SENSOR_1 ON", "TURN_OFF FAN WHEN SENSOR_1 ON"]),
    ("When Motor 1, Motor 2 and the fan are running, turn on the lamp.",
     ["TURN_ON INDICATOR_LAMP WHEN MOTOR_1 ON AND MOTOR_2 ON AND FAN ON"]),
])
def test_who_acts_on_what(text, expected):
    assert meaning(ir_of(text)) == expected


@pytest.mark.parametrize("text", [
    "Start Motor 1 before Motor 2 when Start is pressed.",
    "Start Motor 1 before starting Motor 2 when Start is pressed.",
    "Start Motor 1 when Start is pressed. Start Motor 2 after Motor 1.",
])
def test_before_and_after_keep_the_order(text):
    assert meaning(ir_of(text)) == ["TURN_ON MOTOR_1 WHEN START_BUTTON ON", "TURN_ON MOTOR_2 WHEN MOTOR_1 ON"]


@pytest.mark.parametrize("text", [
    "Press the green button to start the motor.",
    "Before starting the motor, turn on the alarm.",
])
def test_unknown_button_or_order_is_refused(text):
    result = process_text(text)
    assert result["program"]["rungs"] == []
    assert "No rung generated" in messages(result, "error")


def test_every_sentence_is_represented_or_reported():
    text = ("Start the motor when Start is pressed. Start drilling only after the cylinder is clamped. "
            "Keep the motor running. Activate the cooling system. Stop the motor when Stop is pressed.")
    result = process_text(text)
    ir = ProgramIR.model_validate(result["ir"])
    used = {s for o in ir.operations for s in o.trace.statements} | {s for st in ir.states for s in st.statements}
    assert used == {"S1", "S3", "S5"}
    assert {u.statement for u in ir.unresolved} == {"S2", "S4"}
    assert messages(result, "warning").count("Could not interpret") == 2


@pytest.mark.parametrize("text", [
    "Hello there.", "Start the motor when Start is pressed. Activate the cooling system.",
])
def test_anything_not_understood_makes_the_ir_incomplete(text):
    assert process_text(text)["ir_validation"]["status"] == "incomplete"


def test_a_sentence_missing_from_the_ir_is_an_error():
    ir = ir_of(HEADLINE)
    ir.statements.append(ir.statements[0].model_copy(update={"id": "S9", "text": "stop everything"}))
    report = validate_ir(ir)
    assert report.status == "incomplete"
    assert any("not carried into the program" in i.message for i in report.issues)


def test_and_then_keeps_the_order_inside_one_command():
    ir = ir_of("Start Motor 1 and then Motor 2 when Start is pressed.")
    assert meaning(ir) == ["TURN_ON MOTOR_1 WHEN START_BUTTON ON", "TURN_ON MOTOR_2 WHEN MOTOR_1 ON"]
    assert [s.steps for s in ir.sequences] == [[["OP1"], ["OP2"]]]


@pytest.mark.parametrize("text, targets", [
    ("Stop both Motor 3 and Motor 4 when Stop is pressed.", {"MOTOR_3", "MOTOR_4"}),
    ("Start the pump only when both the push button is pressed and the interlock is active.", {"PUMP"}),
    ("Stop both motors when Stop is pressed.", {"MOTOR_1", "MOTOR_2"}),
])
def test_both_refers_only_to_what_it_names(text, targets):
    ir = ir_of("Start Motor 1 and Motor 2 when Start is pressed. " + text)
    assert {o.target for o in ir.operations if o.order == 2} == targets


def test_condition_on_both_sensors_needs_both():
    assert meaning(ir_of("Start the pump only when both sensors are active.")) == [
        "TURN_ON PUMP WHEN SENSOR_1 ON AND SENSOR_2 ON"]


def test_one_address_per_device():
    rungs = process_text("Start Motor 1 when Sensor 1 is active. Start the pump when Sensor 1 is active.")[
        "program"]["rungs"]
    assert len({c["address"] for r in rungs for c in r["inputs"]}) == 1


@pytest.mark.parametrize("setup, targets", [
    ("Start the pump and the fan when Start is pressed.", {"PUMP", "FAN"}),
    ("Start Motor 1, Motor 2 and the fan when Start is pressed.", {"MOTOR_1", "MOTOR_2"}),
])
def test_stop_both_covers_two_devices_of_any_type(setup, targets):
    ir = ir_of(f"{setup} Press Stop to stop both.")
    assert {o.target for o in ir.operations if o.action == ActionType.TURN_OFF} == targets


def test_repeated_references_keep_devices_apart():
    ir = ir_of("Start a motor when Start is pressed. After 5 seconds, start another motor. "
               "After 5 seconds, start another motor.")
    assert [o.target for o in ir.operations] == ["MOTOR_1", "MOTOR_2", "MOTOR_3"]


def test_stop_both_is_unresolved_when_it_could_mean_several_pairs():
    result = process_text("Start the pump, the fan and the conveyor when Start is pressed. Press Stop to stop both.")
    assert "stop or reset instruction was not understood" in messages(result, "error")


def test_seal_in_is_drawn_after_the_stop_contact():
    result = process_text("Press Start to turn on the motor and keep it running until Stop is pressed.")
    elements = result["diagram"]["elements"]
    contacts = {e["name"]: e for e in elements if e["type"] == "contact"}
    verticals = [e for e in elements if e["type"] == "wire" and e["x1"] == e["x2"]]
    assert contacts["MOTOR"]["y"] > contacts["START_BUTTON"]["y"] == contacts["STOP_BUTTON"]["y"]
    stop_ends = contacts["STOP_BUTTON"]["x"] + contacts["STOP_BUTTON"]["width"]
    assert len(verticals) == 2
    assert all(wire["x1"] >= stop_ends for wire in verticals)
