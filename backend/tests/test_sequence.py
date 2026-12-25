"""Sequence engine tests: plan, state, transition conditions and outputs, checked scan by scan."""

import random
import re

import pytest

from plc.pipeline import process_text
from plc.sequence_engine import VALID_TRANSITIONS, Implementation, SequencePlan, SequenceState
from evaluate_sequences import evaluate
from test_ir import Ladder, messages

SCENARIO = (
    "Press Start to activate the conveyor motor. When the product detection sensor detects an object, stop the "
    "conveyor and activate the clamping cylinder. After 2 seconds, start the drilling motor and keep it running for "
    "5 seconds. Once drilling is completed, deactivate the drilling motor, release the clamping cylinder, and restart "
    "the conveyor automatically. If Stop is pressed at any time, immediately stop all motors, release the cylinder, "
    "reset all timers, and cancel the sequence. A new Start command must restart the entire process from the beginning."
)
STOP = " Press Stop to stop everything."
TIMED = "Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start Motor 2." + STOP
SENSED = "Press Start to run the conveyor. When Sensor 1 detects a part, stop the conveyor and activate the cylinder." + STOP
MIXED = ("Press Start to run Motor 1 and the fan. When Sensor 1 detects a part, stop Motor 1 and start the pump. "
         "After 4 seconds, stop the pump. After 3 seconds, stop the fan and start Motor 2." + STOP)
CYCLE = ("Press Start to run the conveyor. When Sensor 1 detects a part, stop the conveyor and activate the cylinder. "
         "After 2 seconds, release the cylinder and restart the conveyor. Repeat the cycle until Stop is pressed.")
RESETTABLE = ("Press Start to run the pump. After 5 seconds, stop the pump and start the fan. When Sensor 2 is active, "
              "stop the fan. If Stop is pressed, stop the pump and the fan. If Reset is pressed, reset the sequence.")


class Machine(Ladder):
    """The ladder plus its plan. Every single scan is checked against the plan's own rules."""

    def __init__(self, text: str):
        super().__init__(text)
        assert len(self.result["sequences"]) == 1, messages(self.result, "error")
        self.plan = SequencePlan.model_validate(self.result["sequences"][0])
        self.history = [self.state]

    def _holds(self, contacts: list[str]) -> bool:
        return all(self.on.get(c.lstrip("/"), False) != c.startswith("/") for c in contacts)

    @property
    def _rule(self):
        return next(r for r in self.plan.states if any(self._holds(w) for w in r.when))

    @property
    def state(self) -> str:
        return self._rule.state.value

    @property
    def step(self) -> int:
        """Number of the active step, 0 when none is."""
        return self.plan.step(self._rule.step).number if self._rule.step else 0

    def _scan(self, dt: float) -> None:
        before, state = self.step, SequenceState(self.state)
        super()._scan(dt)
        bits = [s.number for s in self.plan.steps if self.on.get(s.id)]
        assert len(bits) <= 1, f"steps {bits} are active together"
        if self.plan.implementation != Implementation.STEP_BITS:
            return
        assert SequenceState(self.state) == state or SequenceState(self.state) in VALID_TRANSITIONS[state]
        if self.step not in (0, before):
            allowed = [self.plan.step(t.to).number for t in self.plan.steps[before - 1].transitions] if before else []
            started = self.on.get(self.plan.bit("START"))
            assert self.step in allowed or (started and self.step == 1), f"step {before} jumped to {self.step}"
        if self.history[-1] != self.state:
            self.history.append(self.state)


    def expected(self, before: int) -> set[str]:
        """The outputs of the active step. In its first scan its end signal may already be there: what ends with it stays off."""
        step = self.plan.steps[self.step - 1]
        active, conditions = set(step.active_outputs), {c["id"]: c for c in self.result["ir"]["conditions"]}
        for t in step.transitions if self.step != before and not self.on.get(f"{step.id}_USED") else []:
            if not t.timer and any(all(self.on.get(conditions[c]["source"], False) == (conditions[c]["state"] == "ON")
                                       for c in alternative) for alternative in t.trigger):
                active &= set(self.plan.step(t.to).active_outputs)
        return active


def plan_of(text: str) -> SequencePlan:
    return Machine(text).plan


def outline(text: str) -> list[tuple]:
    return [(set(s.active_outputs), s.state.value, s.completion_condition) for s in plan_of(text).steps]


END = "none: this is the last step"


# ── 1, 2: sequential steps ──

def test_01_two_steps():
    text = "Press Start to run Motor 1. After Motor 1 starts, activate Motor 2." + STOP
    assert outline(text) == [({"MOTOR_1"}, "RUNNING", "MOTOR_1 ON"), ({"MOTOR_1", "MOTOR_2"}, "COMPLETED", END)]
    plc = Machine(text)
    assert (plc.state, plc.run()) == ("IDLE", set())
    assert plc.press("START_BUTTON") == {"MOTOR_1", "MOTOR_2"}
    assert plc.state == "COMPLETED"
    assert plc.press("STOP_BUTTON") == set()
    assert plc.state == "IDLE"


def test_02_four_steps_in_order():
    text = ("Press Start to run Motor 1. When Sensor 1 detects a part, stop Motor 1 and start Motor 2. "
            "When Sensor 2 detects a part, stop Motor 2 and start the pump. When Sensor 3 detects a part, stop the "
            "pump and start the fan." + STOP)
    assert outline(text) == [
        ({"MOTOR_1"}, "WAITING", "SENSOR_1 ON"), ({"MOTOR_2"}, "WAITING", "SENSOR_2 ON"),
        ({"PUMP"}, "WAITING", "SENSOR_3 ON"), ({"FAN"}, "COMPLETED", END)]
    plc = Machine(text)
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert plc.run(1, SENSOR_3=True) == {"MOTOR_1"}, "a later sensor must not skip a step"
    assert plc.run(1, SENSOR_3=False, SENSOR_2=True) == {"MOTOR_1"}
    assert plc.run(1, SENSOR_2=False, SENSOR_1=True) == {"MOTOR_2"}
    assert plc.run(1, SENSOR_1=False, SENSOR_2=True) == {"PUMP"}
    assert plc.run(1, SENSOR_2=False, SENSOR_3=True) == {"FAN"}
    assert plc.state == "COMPLETED"


# ── 3, 4: timer and sensor ──

def test_03_timer():
    assert outline(TIMED) == [({"MOTOR_1"}, "RUNNING", "5 s after MOTOR_1 ON"), ({"MOTOR_2"}, "COMPLETED", END)]
    plc = Machine(TIMED)
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert (plc.run(4.8), plc.state) == ({"MOTOR_1"}, "RUNNING")
    assert (plc.run(0.4), plc.state) == ({"MOTOR_2"}, "COMPLETED")


def test_04_sensor():
    assert outline(SENSED) == [({"CONVEYOR"}, "WAITING", "SENSOR_1 ON"), ({"CYLINDER"}, "COMPLETED", END)]
    plc = Machine(SENSED)
    assert plc.press("START_BUTTON") == {"CONVEYOR"}
    assert (plc.run(60), plc.state) == ({"CONVEYOR"}, "WAITING")
    assert (plc.run(SENSOR_1=True), plc.state) == ({"CYLINDER"}, "COMPLETED")
    assert plc.run(5, SENSOR_1=False) == {"CYLINDER"}


def test_until_then_is_one_transition():
    text = "Run the conveyor until Sensor 1 detects an object. Then stop the conveyor and activate the cylinder."
    assert outline(text) == [({"CONVEYOR"}, "WAITING", "SENSOR_1 ON"), ({"CYLINDER"}, "COMPLETED", END)]
    plc = Machine(text)
    assert plc.run(3) == {"CONVEYOR"}
    assert plc.run(SENSOR_1=True) == {"CYLINDER"}
    assert plc.run(30, SENSOR_1=False) == {"CYLINDER"}, "it must not run again without a new command"
    assert "runs once as soon as the PLC starts" in messages(plc.result, "warning")


# ── 5, 6, 7: concurrency, mixed conditions, several timers ──

def test_05_concurrent_operations_share_a_step():
    text = ("Start Motor 1 and Motor 2 simultaneously when Start is pressed. After 5 seconds, stop both motors and "
            "start the fan and the pump." + STOP)
    assert [set(s.active_outputs) for s in plan_of(text).steps] == [{"MOTOR_1", "MOTOR_2"}, {"FAN", "PUMP"}]
    plc = Machine(text)
    plc.on["START_BUTTON"] = True
    plc._scan(0.0)
    assert plc.on["MOTOR_1"] and plc.on["MOTOR_2"], "both must switch on in the same scan"
    plc.press("START_BUTTON")
    assert plc.run(4.7) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(0.5) == {"FAN", "PUMP"}


def test_concurrent_start_alone_is_not_split_into_steps():
    result = process_text("Start Motor 1 and Motor 2 simultaneously.")
    assert result["sequences"] == []
    assert result["ir"]["sequences"] == []
    assert [r["outputs"][0]["name"] for r in result["program"]["rungs"]] == ["MOTOR_1", "MOTOR_2"]


def test_06_mixed_conditions_and_07_several_timers():
    assert outline(MIXED) == [
        ({"MOTOR_1", "FAN"}, "WAITING", "SENSOR_1 ON"), ({"FAN", "PUMP"}, "WAITING", "4 s after MOTOR_1 OFF"),
        ({"FAN"}, "WAITING", "3 s after PUMP OFF"), ({"MOTOR_2"}, "COMPLETED", END)]
    assert [s.held_outputs for s in plan_of(MIXED).steps] == [[], ["FAN"], ["FAN"], []]
    plc = Machine(MIXED)
    assert plc.press("START_BUTTON") == {"MOTOR_1", "FAN"}
    assert plc.run(1, SENSOR_1=True) == {"PUMP", "FAN"}
    assert plc.run(2.7, SENSOR_1=False) == {"PUMP", "FAN"}
    assert plc.run(0.6) == {"FAN"}
    assert plc.run(2.4) == {"FAN"}
    assert plc.run(0.6) == {"MOTOR_2"}
    timers = [r["logic"]["timer"] for r in plc.rungs if r["logic"]["timer"]]
    assert [t["preset"] for t in timers] == [4.0, 3.0]
    assert len({t["name"] for t in timers}) == 2


def test_two_timers_from_the_same_step_run_side_by_side():
    text = ("Press Start to run Motor 1. 3 seconds after Motor 1 starts, start Motor 2. 8 seconds after Motor 1 "
            "starts, stop Motor 1." + STOP)
    plc = Machine(text)
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert plc.run(3.3) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(4.3) == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(0.7) == {"MOTOR_2"}, "8 s count from the start, not from the previous step"


@pytest.mark.parametrize("text", [
    "Press Start to run Motor 1. When Sensor 1 detects a part, stop Motor 1 and start Motor 2 after 3 seconds.",
    "Press Start to run Motor 1. When Sensor 1 detects a part, start Motor 2 after 3 seconds and stop Motor 1.",
])
def test_a_delay_belongs_only_to_the_command_it_follows(text):
    plc = Machine(text + STOP)
    plc.press("START_BUTTON")
    plc.run(SENSOR_1=True)
    assert plc.run(2.5, SENSOR_1=False) == set()
    assert plc.run(1) == {"MOTOR_2"}


# ── 8, 9, 10: Stop ──

def test_08_stop_in_the_first_step():
    plc = Machine(TIMED)
    plc.press("START_BUTTON")
    assert plc.press("STOP_BUTTON") == set()
    assert plc.state == "ABORTED"
    assert plc.run(30) == set(), "nothing may continue after an abort"


def test_09_stop_during_a_timer_wait_discards_the_time():
    plc = Machine(TIMED)
    plc.press("START_BUTTON")
    plc.run(4.5)
    plc.press("STOP_BUTTON")
    assert (plc.run(10), plc.state) == (set(), "ABORTED")
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert plc.run(4.7) == {"MOTOR_1"}, "the delay must start again from zero"
    assert plc.run(0.6) == {"MOTOR_2"}


def test_10_stop_during_a_sensor_wait():
    plc = Machine(SENSED)
    plc.press("START_BUTTON")
    assert plc.press("STOP_BUTTON") == set()
    assert (plc.run(5, SENSOR_1=True), plc.state) == (set(), "ABORTED")


def test_start_held_together_with_stop_does_not_start():
    plc = Machine(TIMED)
    assert plc.run(1, START_BUTTON=True, STOP_BUTTON=True) == set()
    assert plc.run(1, STOP_BUTTON=False) == set(), "releasing Stop must not start the machine"
    plc.run(START_BUTTON=False)
    assert plc.press("START_BUTTON") == {"MOTOR_1"}


# ── 11, 12: repeated Start, Reset and restart ──

def test_11_repeated_start_is_ignored():
    plc = Machine(MIXED)
    plc.press("START_BUTTON")
    plc.run(1, SENSOR_1=True)
    plc.run(1, SENSOR_1=False)
    for _ in range(3):
        assert plc.press("START_BUTTON") == {"PUMP", "FAN"}
        assert plc.step == 2
    assert plc.run(2.2) == {"FAN"}, "a new press must not restart the delay"


FINISHED = ("Press Start to run Motor 1. After 5 seconds, start Motor 2. When Sensor 1 detects an object, stop Motor 2 but keep "
            "Motor 1 running." + STOP)


def test_a_new_start_after_the_last_step_begins_again():
    """Sensor 1 has ended the sequence, Motor 1 still runs. Start needs no Stop first, and Motor 1 never switches off."""
    plc = Machine(FINISHED)
    for _ in range(3):
        for plc.on["START_BUTTON"] in (True, False):
            for _ in range(5):
                plc._scan(0.01)
                assert plc.on["MOTOR_1"], "Motor 1 must run on without a gap"
                assert plc.step == 1
        assert plc.run(4.7) == {"MOTOR_1"}, "the whole delay counts again"
        assert (plc.run(0.6), plc.step) == ({"MOTOR_1", "MOTOR_2"}, 2)
        assert (plc.press("SENSOR_1"), plc.step) == ({"MOTOR_1"}, 3)
        assert plc.run(30) == {"MOTOR_1"}, "nothing begins again without Start"


def test_a_new_start_while_the_steps_run_changes_nothing():
    plc = Machine(FINISHED)
    plc.press("START_BUTTON")
    plc.run(3)
    assert (plc.press("START_BUTTON"), plc.step) == ({"MOTOR_1"}, 1)
    assert plc.run(2.3) == {"MOTOR_1", "MOTOR_2"}, "the press must not restart the delay"
    assert (plc.press("START_BUTTON"), plc.step) == ({"MOTOR_1", "MOTOR_2"}, 2)


def test_a_new_start_never_switches_off_what_runs_until_stop():
    plc = Machine("Press Start to run Motor 1. After 5 seconds, start Motor 2. After 5 seconds, start Motor 3." + STOP)
    assert not plc.plan.restart_when_completed
    plc.press("START_BUTTON")
    assert plc.run(11) == {"MOTOR_1", "MOTOR_2", "MOTOR_3"}
    assert plc.press("START_BUTTON") == {"MOTOR_1", "MOTOR_2", "MOTOR_3"}


def test_start_held_down_runs_the_sequence_once():
    plc = Machine(RESETTABLE)
    plc.run(START_BUTTON=True)
    plc.run(5.5)
    assert (plc.run(1, SENSOR_2=True), plc.state) == (set(), "COMPLETED")
    assert plc.run(20, SENSOR_2=False) == set()


def test_12_reset_then_restart():
    plc = Machine(RESETTABLE)
    plc.press("START_BUTTON")
    assert plc.run(6) == {"FAN"}
    plc.press("STOP_BUTTON")
    assert plc.state == "ABORTED"
    assert (plc.press("RESET_BUTTON"), plc.state) == (set(), "IDLE")
    assert plc.run(10) == set()
    assert (plc.press("START_BUTTON"), plc.step) == ({"PUMP"}, 1)


def test_reset_while_running_returns_to_idle():
    plc = Machine(RESETTABLE)
    plc.press("START_BUTTON")
    plc.run(6)
    assert (plc.press("RESET_BUTTON"), plc.state) == (set(), "IDLE")


def test_interlock_makes_the_sequence_ready_and_blocks_starting():
    plc = Machine("Press Start to run Motor 1 only if the safety interlock is active. After 4 seconds, stop Motor 1 "
                  "and start Motor 2." + STOP)
    assert (plc.press("START_BUTTON"), plc.state) == (set(), "IDLE")
    plc.run(SAFETY_INTERLOCK=True)
    assert plc.state == "READY"
    assert plc.press("START_BUTTON") == {"MOTOR_1"}


# ── 13, 14, 15: sequences that must not be generated ──

def refused(text: str) -> str:
    result = process_text(text)
    assert result["program"]["rungs"] == []
    assert result["sequences"] == []
    assert result["ir_validation"]["status"] == "incomplete"
    return messages(result, "error")


def test_13_missing_completion_condition():
    text = ("Press Start to run the drilling motor. Once drilling is completed, stop the drilling motor and start the "
            "conveyor." + STOP)
    assert "Nothing says when 'drilling is completed'" in messages(process_text(text), "error")
    assert process_text(text)["sequences"] == []


def test_13_a_step_that_was_not_understood_withholds_the_whole_sequence():
    assert "opposite" not in refused(
        "Press Start to run Motor 1. After 5 seconds, stop Motor 1. When it is ready, start the pump. After 4 seconds, "
        "start Motor 2." + STOP)


@pytest.mark.parametrize("step", ["Start the gizmo.", "When Sensor 1 is active, start the gizmo.",
                                  "When Sensor 1 is active, paint the cylinder and start the pump.",
                                  "When Sensor 1 is active, start the pump and paint the cylinder."])
def test_13_an_unknown_step_is_not_skipped(step):
    refused(f"Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start the fan. {step} After 4 seconds, "
            "start Motor 2." + STOP)


def test_13_a_stop_that_was_not_understood_withholds_the_sequence():
    assert "stop or reset instruction was not understood" in refused(
        "The stop button freezes the gizmo. Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start "
        "Motor 2.")


def test_14_a_timer_and_a_sensor_that_can_come_in_either_order():
    assert "can come in either order" in refused(
        "Press Start to run Motor 1. After 5 seconds, start Motor 2. When Sensor 1 is active, stop Motor 1." + STOP)
    ordered = ("Press Start to run Motor 1. After 5 seconds, start Motor 2. After Motor 2 starts, stop Motor 1 when "
               "Sensor 1 is active." + STOP)
    assert [s.active_outputs for s in plan_of(ordered).steps] == [["MOTOR_1"], ["MOTOR_1", "MOTOR_2"], ["MOTOR_2"]]


@pytest.mark.parametrize("text, reason", [
    ("Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start Motor 1." + STOP, "nothing says when"),
    ("Start Motor 1 when Start is pressed. When Start is pressed, stop Motor 1. After 5 seconds, start Motor 2.",
     "opposite things under the same condition"),
    ("Start Motor 1 and Motor 2 simultaneously when Start is pressed. Start Motor 2 after 5 seconds.",
     "would change nothing"),
])
def test_14_contradictory_instructions(text, reason):
    assert reason in refused(text)


def test_15_circular_transition():
    assert "can never start" in refused(
        "Start Motor 1 when Motor 2 starts. Start Motor 2 when Motor 1 starts. Stop both motors when Stop is pressed.")


def test_15_unreachable_step():
    assert "can never be reached: it waits for MOTOR_2 to stop" in refused(
        "Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start Motor 2. When Motor 2 stops, start the "
        "fan." + STOP)


def test_a_general_stop_never_starts_anything():
    text = "Press Start to run Motor 1. When Motor 1 stops, start the fan. Stop all motors when Stop is pressed."
    alone = "Press Start to run Motor 1. Press Stop to stop Motor 1. When Motor 1 stops, start the fan."
    assert "can never be reached" in messages(process_text(text), "error")
    assert process_text(text)["sequences"] == []
    plc = Machine(alone)
    plc.press("START_BUTTON")
    assert plc.press("STOP_BUTTON") == {"FAN"}, "here Stop is the event the fan waits for"


def test_leading_before_is_not_guessed():
    assert "'before' could not be determined" in refused("Before starting the motor, turn on the alarm for 3 seconds.")


# ── The complete scenario ──

SCENARIO_STEPS = [
    ({"CONVEYOR"}, "WAITING", "PRODUCT_SENSOR ON"), ({"CYLINDER"}, "WAITING", "2 s after CONVEYOR OFF"),
    ({"CYLINDER", "MOTOR"}, "RUNNING", "5 s after MOTOR ON"), ({"CONVEYOR"}, "COMPLETED", END)]


def scenario_at(step: int) -> Machine:
    plc = Machine(SCENARIO)
    if step >= 1:
        plc.press("START_BUTTON")
    if step >= 2:
        plc.run(0.3, PRODUCT_SENSOR=True)
        plc.run(PRODUCT_SENSOR=False)
    if step >= 3:
        plc.run(2.2)
    if step >= 4:
        plc.run(5.2)
    assert plc.step == step
    return plc


def test_scenario_plan():
    assert outline(SCENARIO) == SCENARIO_STEPS
    plan = plan_of(SCENARIO)
    assert [len(s.operations) for s in plan.steps] == [1, 2, 1, 3]
    assert [s.depends_on for s in plan.steps] == [[], ["SEQ1_STEP1"], ["SEQ1_STEP2"], ["SEQ1_STEP3"]]
    assert plan.safe_state == {"CONVEYOR": "OFF", "CYLINDER": "OFF", "MOTOR": "OFF"}


def test_scenario_runs_in_order():
    plc = Machine(SCENARIO)
    assert plc.run(5, PRODUCT_SENSOR=True) == set(), "nothing may run before Start"
    plc.run(PRODUCT_SENSOR=False)
    assert plc.press("START_BUTTON") == {"CONVEYOR"}
    assert plc.run(30) == {"CONVEYOR"}
    assert plc.run(0.5, PRODUCT_SENSOR=True) == {"CYLINDER"}
    assert plc.run(1.3, PRODUCT_SENSOR=False) == {"CYLINDER"}
    assert plc.run(0.4) == {"CYLINDER", "MOTOR"}
    assert plc.run(4.6) == {"CYLINDER", "MOTOR"}
    assert plc.run(0.5) == {"CONVEYOR"}
    assert plc.history == ["IDLE", "WAITING", "RUNNING", "COMPLETED"]


@pytest.mark.parametrize("step", [1, 2, 3, 4])
def test_scenario_stop_in_every_step(step):
    plc = scenario_at(step)
    plc.on["STOP_BUTTON"] = True
    plc._scan(0.0)
    assert not any(plc.on[d] for d in plc.plan.outputs), "Stop must act within one scan"
    plc.run(STOP_BUTTON=False)
    assert plc.state == ("ABORTED" if step < 4 else "IDLE")
    assert plc.run(20, PRODUCT_SENSOR=True) == set()
    plc.run(PRODUCT_SENSOR=False)
    assert (plc.press("START_BUTTON"), plc.step) == ({"CONVEYOR"}, 1)
    plc.run(0.3, PRODUCT_SENSOR=True)
    assert plc.run(1.4) == {"CYLINDER"}, "no time may be left over from the cancelled run"


def test_scenario_repeat_policy_is_reported_not_invented():
    result = process_text(SCENARIO)
    assert result["sequences"][0]["repeat"] == "UNSPECIFIED"
    assert result["ir_validation"]["status"] == "incomplete"
    assert "not clear whether the cycle repeats" in messages(result, "error")

    once = process_text(SCENARIO + " Run the cycle only once.")
    assert once["sequences"][0]["repeat"] == "ONCE_PER_START"
    assert once["ir_validation"]["status"] == "valid"

    again = process_text(SCENARIO + " Repeat the cycle until Stop is pressed.")
    assert again["sequences"][0]["repeat"] == "CONTINUOUS"
    assert again["ir_validation"]["status"] == "valid"


# ── Repeating cycles ──

def test_cycle_repeats_until_stop():
    plc = Machine(CYCLE)
    plc.press("START_BUTTON")
    for _ in range(3):
        assert plc.run(1) == {"CONVEYOR"}
        assert plc.run(1, SENSOR_1=True) == {"CYLINDER"}
        assert plc.run(1.3, SENSOR_1=False) == {"CONVEYOR"}
    assert plc.press("STOP_BUTTON") == set()
    assert (plc.run(10, SENSOR_1=True), plc.state) == (set(), "ABORTED")


def test_the_same_part_does_not_trigger_the_next_cycle():
    plc = Machine(CYCLE)
    plc.press("START_BUTTON")
    plc.run(1, SENSOR_1=True)
    assert plc.run(1.3) == {"CONVEYOR"}
    assert plc.run(5) == {"CONVEYOR"}, "the finished part is still in front of the sensor"
    assert plc.run(1, SENSOR_1=False) == {"CONVEYOR"}
    assert plc.run(1, SENSOR_1=True) == {"CYLINDER"}


def test_a_part_already_waiting_at_start_counts():
    plc = Machine(CYCLE)
    plc.run(SENSOR_1=True)
    assert plc.press("START_BUTTON") == {"CYLINDER"}


def test_repeat_without_an_end_of_the_last_step_is_refused():
    assert "nothing ends its last step" in refused(
        "Press Start to run Motor 1. After 5 seconds, stop Motor 1 and start Motor 2. "
        "Repeat the cycle until Stop is pressed.")


def test_unlinked_devices_called_a_sequence_are_announced():
    result = process_text("Press Start to activate cylinder 1. When limit switch 1 is on, activate cylinder 2. "
                          "Press Stop to reset the sequence.")
    assert result["sequences"] == []
    assert "nothing says in which order CYLINDER_1 and CYLINDER_2 work" in messages(result, "warning")


# ── Language the engine depends on ──

@pytest.mark.parametrize("text, operations", [
    ("When Sensor 1 or Sensor 2 detects a part, stop the conveyor and turn on the alarm.",
     ["TURN_OFF CONVEYOR WHEN SENSOR_1 ON OR SENSOR_2 ON", "TURN_ON ALARM WHEN SENSOR_1 ON OR SENSOR_2 ON"]),
    ("When Sensor 1 detects a part, stop the conveyor and clamp the part with the cylinder.",
     ["TURN_OFF CONVEYOR WHEN SENSOR_1 ON", "TURN_ON CYLINDER WHEN SENSOR_1 ON"]),
    ("Press Start to run Motor 1. After Motor 1 has been running for 10 seconds, start Motor 2.",
     ["TURN_ON MOTOR_1 WHEN START_BUTTON ON", "TURN_ON MOTOR_2 WHEN TMR1 done (TON 10.0s from MOTOR_1 ON)"]),
    ("Press Start to run the pump. The stop button stops everything.",
     ["TURN_ON PUMP WHEN START_BUTTON ON", "TURN_OFF PUMP WHEN STOP_BUTTON ON"]),
    ("Press Start to run Motor 1. Stop all motors when Stop is pressed. Start Motor 2 when Sensor 1 is active.",
     ["TURN_ON MOTOR_1 WHEN START_BUTTON ON", "TURN_OFF MOTOR_1 WHEN STOP_BUTTON ON",
      "TURN_OFF MOTOR_2 WHEN STOP_BUTTON ON", "TURN_ON MOTOR_2 WHEN SENSOR_1 ON"]),
])
def test_operations_behind_the_steps(text, operations):
    assert [o["trace"]["normalized"] for o in process_text(text)["ir"]["operations"]] == operations


def test_labelled_dataset():
    """Correct results may only increase. The entries that still fail are listed by `evaluate_sequences.py -v`."""
    outcome = evaluate()
    assert {got for *_, got in outcome["wrong"]} == {"NONE"}, "a sequence was planned, but in the wrong order"
    assert len(outcome["wrong"]) <= 1 and len(outcome["refused"]) <= 3
    for text, *_ in outcome["wrong"]:
        assert re.search("in which order|does not wait for START_BUTTON", messages(process_text(text), "warning"))


# ── Output for the later stages ──

ALL = [SCENARIO, SCENARIO + " Repeat the cycle until Stop is pressed.", TIMED, SENSED, MIXED, CYCLE, RESETTABLE]


@pytest.mark.parametrize("text", ALL)
def test_plan_refers_only_to_what_the_ir_contains(text):
    result = process_text(text)
    plan = SequencePlan.model_validate(result["sequences"][0])
    ir = result["ir"]
    operations = {o["id"] for o in ir["operations"]}
    ids = [s.id for s in plan.steps]
    assert len(set(ids)) == len(ids) and [s.number for s in plan.steps] == list(range(1, len(ids) + 1))
    for s in plan.steps:
        assert set(s.operations) <= operations
        assert set(s.devices) <= {d["id"] for d in ir["devices"]}
        assert set(s.timers) <= {t["id"] for t in ir["timers"]}
        for t in s.transitions:
            assert t.to in ids and {c for a in t.trigger for c in a} <= {c["id"] for c in ir["conditions"]}
    on_rungs = {o for r in result["program"]["rungs"] for o in r["operations"]}
    assert on_rungs == operations, "every operation must be implemented by some rung"


@pytest.mark.parametrize("text", ALL)
def test_random_operation_never_breaks_the_sequence(text):
    """Any input at any moment. `Machine` checks step order and state changes after every scan."""
    rng = random.Random(7)
    plc = Machine(text)
    inputs = [d["id"] for d in plc.result["ir"]["devices"] if d["role"] == "INPUT"]
    reached, before = set(), 0
    for _ in range(1500):
        name = rng.choice(inputs)
        plc.on[name] = not plc.on.get(name, False)
        if name == "STOP_BUTTON" and rng.random() < 0.7:
            plc.on[name] = False
        for _ in range(rng.choice([1, 2, 30])):
            plc._scan(0.1)
            reached.add(plc.step)
            if plc.on.get("STOP_BUTTON"):
                assert not any(plc.on[d] for d in plc.plan.outputs)
            elif plc.step:
                assert {d for d in plc.plan.outputs if plc.on[d]} == plc.expected(before)
            before = plc.step
    assert reached == {0, *(s.number for s in plc.plan.steps)}, "the random run must visit every step"
