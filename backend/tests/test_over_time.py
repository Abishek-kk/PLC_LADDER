"""What the ladder does over time, simulated scan by scan. The text of the equations is not looked at here.

First the simulator itself is checked against rungs written by hand, so that it does not depend on the generator.
"""

import pytest

from ladder_reader import Plc, Program, Rung, Timeline, conducts
from test_ir import messages


def told(p: Program) -> str:
    """Everything the user is told, with the reasons."""
    return "\n".join(f"{i['message']} {i['suggestion']}" for i in p.result["program"]["issues"])


# ── The simulator: rungs written by hand ──

def contact(name: str) -> dict:
    return {"kind": "CONTACT", "name": name.lstrip("/"), "contact": "NC" if name.startswith("/") else "NO"}


def series(*names) -> dict:
    return {"kind": "SERIES", "items": [n if isinstance(n, dict) else contact(n) for n in names]}


def parallel(*names) -> dict:
    return {"kind": "PARALLEL", "branches": [n if isinstance(n, dict) else contact(n) for n in names]}


def rung(coil: str, *networks: dict, block: tuple[str, float] | None = None, kind: str = "NORMAL") -> Rung:
    return Rung(coil, kind, [lambda on, network=n: conducts(network, on) for n in networks], block)


def played(rungs: list[Rung], seconds: float, **signals) -> Timeline:
    plc = Plc(rungs)

    def scan(dt, inputs):
        plc.on.update(inputs)
        plc.scan(dt)
        return {name for name, on in plc.on.items() if on}
    return Timeline.of(scan, {r.coil for r in rungs}, seconds, signals)


def test_contacts_in_series_and_parallel():
    t = played([rung("Q", parallel(series("A", "/B"), "C"))], 9, A=[(1, 5)], B=[(3, 9)], C=[(7, 8)])
    assert t.is_like(0.05, Q=[(1, 3), (7, 8)])


def test_seal_in_and_its_stop():
    t = played([rung("Q", series(parallel("START", "Q"), "/STOP"))], 10, START=[(1, 1.2), (6, 9)], STOP=[(4, 4.2), (7, 8)])
    assert t.is_like(0.05, Q=[(1, 4), (6, 7), (8, 10)]), "a held start switches on again as soon as the stop is released"


def test_set_and_reset_the_last_rung_counts():
    t = played([rung("Q", contact("A"), kind="SET"), rung("Q", contact("B"), kind="RESET")], 9, A=[(1, 1.2), (5, 8)], B=[(3, 3.2), (6, 7)])
    assert t.is_like(0.05, Q=[(1, 3), (5, 6), (7, 9)])


@pytest.mark.parametrize("kind, expected", [
    ("TON", [(3, 4), (12, 14)]),               # on after 2 s without a break, the short signal does nothing
    ("TOF", [(1, 8), (10, 16)]),               # off 2 s after the signal; the signal at 5 s comes in time to begin the 2 s again
    ("TP", [(1, 3), (5, 7), (10, 12)]),        # 2 s from the rising edge, however long the signal lasts
])
def test_timers(kind, expected):
    t = played([rung("Q", contact("IN"), block=(kind, 2.0))], 20, IN=[(1, 4), (5, 6), (10, 14)])
    assert t.is_like(0.1, Q=expected), t


def test_a_counter_up_counts_edges_and_is_reset():
    t = played([rung("Q", contact("CU"), contact("R"), block=("CTU", 3))], 12,
               CU=[(1, 1.5), (2, 2.5), (3, 5), (8, 8.5), (9, 9.5)], R=[(7, 7.2)])
    assert t.is_like(0.05, Q=[(3, 7)]), "a long signal counts once, and two more after the reset are not enough"


def test_a_counter_down_begins_when_it_is_loaded():
    t = played([rung("Q", contact("CD"), contact("LD"), block=("CTD", 2))], 9, CD=[(3, 3.5), (5, 5.5)], LD=[(1, 1.2)])
    assert t.is_like(0.05, Q=[(0, 1), (5, 9)])


# ── A cycle that repeats ──

LAMPS = "Turn on Lamp 1 for 5 seconds, then turn on Lamp 2 for 5 seconds. Repeat until the Stop button is pressed."
THREE = ("When Start is pressed, turn on Lamp 1 for 4 seconds, then turn on Lamp 2 for 2 seconds, then turn on Lamp 3 for 3 seconds. "
         "Repeat until Stop is pressed.")


@pytest.mark.parametrize("style", ["SEAL_IN", "SET_RESET"])
def test_two_lamps_take_turns_until_stop(style):
    p = Program(LAMPS, style)
    t = p.play(40, STOP_BUTTON=[(33, 33.5)])
    assert t.is_like(INDICATOR_LAMP_1=[(0, 5), (10, 15), (20, 25), (30, 33)], INDICATOR_LAMP_2=[(5, 10), (15, 20), (25, 30)]), t
    assert "then repeats" in messages(p.result, "warning") and "runs once" not in messages(p.result, "warning")


@pytest.mark.parametrize("style", ["SEAL_IN", "SET_RESET"])
def test_three_lamps_begin_again_at_the_first(style):
    t = Program(THREE, style).play(24, START_BUTTON=[(1, 1.5)], STOP_BUTTON=[(20, 20.5)])
    assert t.is_like(INDICATOR_LAMP_1=[(1, 5), (10, 14), (19, 20)], INDICATOR_LAMP_2=[(5, 7), (14, 16)],
                     INDICATOR_LAMP_3=[(7, 10), (16, 19)]), t


def test_a_cycle_begins_again_after_a_stop_and_a_new_start():
    t = Program(THREE).play(16, START_BUTTON=[(1, 1.5), (8, 8.5)], STOP_BUTTON=[(6, 6.5)])
    assert t.is_like(INDICATOR_LAMP_1=[(1, 5), (8, 12)], INDICATOR_LAMP_2=[(5, 6), (12, 14)], INDICATOR_LAMP_3=[(14, 16)]), t


# ── Nothing detected for some time ──

RUN = " Press Start to run the conveyor and keep it running."
NOT_SEEN = [
    "If no bottle is detected by Sensor 1 for 20 seconds, stop the conveyor.",
    "If Sensor 1 does not detect a bottle for 20 seconds, stop the conveyor.",
    "If Sensor 1 detects no bottle for 20 seconds, stop the conveyor.",
    "If Sensor 1 has not detected a bottle for 20 seconds, stop the conveyor.",
    "If Sensor 1 detects nothing for 20 seconds, stop the conveyor.",
    "If nothing is detected by Sensor 1 for 20 seconds, stop the conveyor.",
    "If there is no bottle at Sensor 1 for 20 seconds, stop the conveyor.",
    "If no bottle has been detected by Sensor 1 for more than 20 seconds, stop the conveyor.",
    "If no bottles are detected by Sensor 1 for 20 seconds, stop the conveyor.",
    "If a bottle is not detected by Sensor 1 for 20 seconds, stop the conveyor.",
    "If bottles are not detected by Sensor 1 for 20 seconds, stop the conveyor.",
]


@pytest.mark.parametrize("text", NOT_SEEN)
def test_the_sensor_must_be_off_for_the_whole_time(text):
    p = Program(text + RUN)
    assert p.result["ir_validation"]["status"] == "valid"
    # a bottle until 2 s, a gap of 18 s, a bottle, then nothing any more
    t = p.play(50, START_BUTTON=[(1, 1.5)], SENSOR_1=[(0, 2), (20, 21)])
    assert t.is_like(CONVEYOR=[(1, 41)]), t


@pytest.mark.parametrize("missing", ["no bottle is detected by Sensor 1", "Sensor 1 stays off", "Sensor 1 does not detect a bottle"])
@pytest.mark.parametrize("rule", [
    "If {} for 20 seconds while the conveyor is running, stop the conveyor.",
    "If {} for 20 seconds while the conveyor is running, turn on the alarm.",
    "While the conveyor is running, if {} for 20 seconds, stop the conveyor.",
    "If the conveyor is running and {} for 20 seconds, stop the conveyor.",
    "Stop the conveyor if {} for 20 seconds while the conveyor is running.",
])
def test_a_time_that_only_counts_while_an_output_runs_is_refused_and_not_dropped(missing, rule):
    """Without the second part the 20 seconds also pass while the conveyor is stopped, and Start then does nothing."""
    p = Program(rule.format(missing) + RUN)
    assert p.result["ir_validation"]["status"] == "incomplete"
    assert "The time of 20 seconds may only count while" in told(p)


@pytest.mark.parametrize("text", [
    "While Sensor 2 is active, if Sensor 1 has been active for 5 seconds, start Motor 1.",
    "If Motor 1 is running and Sensor 1 has been active for 5 seconds, start Motor 2. Press Start to run Motor 1 and keep it running.",
])
def test_a_second_condition_that_is_read_stays_allowed(text):
    p = Program(text)
    assert p.result["ir_validation"]["status"] == "valid"
    motor = "MOTOR_2" if "Motor 2" in text else "MOTOR_1"
    assert p.play(20, START_BUTTON=[(1, 1.5)], SENSOR_2=[(1, 20)], SENSOR_1=[(4, 15)])[motor][0][0] == pytest.approx(9, abs=0.1)


def test_a_condition_without_a_time_is_still_immediate():
    t = Program("If no bottle is detected by Sensor 1, turn on the lamp.").play(6, SENSOR_1=[(2, 4)])
    assert t.is_like(0.1, INDICATOR_LAMP=[(0, 2), (4, 6)])


@pytest.mark.parametrize("seen", ["a bottle is detected by Sensor 1", "bottles are detected by Sensor 1", "Sensor 1 detects a bottle"])
def test_something_detected_is_the_sensor_being_on(seen):
    assert Program(f"When {seen}, turn on the lamp.").play(6, SENSOR_1=[(2, 4)]).is_like(0.1, INDICATOR_LAMP=[(2, 4)])


@pytest.mark.parametrize("known, sensor", [
    ("When the bottle sensor detects a bottle, start Motor 1.", "SENSOR"),
    ("When a bottle is detected by Sensor 3, start Motor 1.", "SENSOR_3"),
    ("Count the bottles with Sensor 2. After 12 bottles, start Motor 1. Reset clears the count.", "SENSOR_2"),
    ("When the bottle sensor is active, start Motor 1. When Sensor 4 detects a box, start Motor 2.", "BOTTLE_SENSOR"),
])
@pytest.mark.parametrize("missing", ["no bottle is detected", "no bottles are detected", "a bottle is not detected", "bottles are not detected"])
def test_the_sensor_is_taken_from_another_sentence_and_the_user_is_told(known, sensor, missing):
    p = Program(f"{known} If {missing} for 20 seconds, turn on the alarm.")
    assert p.result["ir_validation"]["status"] == "valid"
    assert "the only sensor that is said to detect a bottle" in messages(p.result, "warning")
    assert p.play(30, **{sensor: [(0, 5)]})["ALARM"] == pytest.approx([(25, 30)], abs=0.1)


@pytest.mark.parametrize("text", [
    "If no bottle is detected for 20 seconds, turn on the alarm.",
    "If no bottles are detected for 20 seconds, turn on the alarm.",
    "If a bottle is not detected for 20 seconds, turn on the alarm.",
    "If nothing is detected for 20 seconds, turn on the alarm.",
    "If nothing is detected, turn on the alarm.",
    "When Sensor 1 is active, start Motor 1. If no bottle is detected for 20 seconds, turn on the alarm.",
    "When Sensor 1 detects a box, start Motor 1. If no bottle is detected for 20 seconds, turn on the alarm.",
    "Count the bottles with push button 1. After 3 bottles, start Motor 1. Reset clears the count. If no bottle is detected for 20 seconds, turn on the alarm.",
    "When Sensor 1 detects a bottle, start Motor 1. When Sensor 2 detects a bottle, start Motor 2. "
    "If no bottle is detected for 20 seconds, turn on the alarm.",
])
def test_a_sensor_that_is_not_named_is_asked_for(text):
    p = Program(text)
    assert "ALARM" not in {r["outputs"][0]["name"] for r in p.result["program"]["rungs"]}
    assert p.result["ir_validation"]["status"] == "incomplete"
    assert "does not say which sensor detects the" in told(p) and "role is unclear" not in told(p)


def test_how_long_a_signal_or_an_output_lasts_is_still_asked():
    assert "can mean how long" in told(Program("When Sensor 1 detects a bottle for 5 seconds, turn on the alarm."))


# ── "Each filled bottle" ──

@pytest.mark.parametrize("count, after", [
    ("Count each filled bottle with Sensor 1.", "After 3 bottles"),
    ("Count each filled bottle detected by Sensor 1.", "After 3 filled bottles"),
    ("Sensor 1 counts packed boxes.", "After 3 boxes"),
    ("Count every filled and capped bottle with Sensor 1.", "After 3 bottles"),
])
def test_what_was_done_to_the_thing_is_not_what_is_counted(count, after):
    p = Program(f"{count} {after}, turn on the lamp. Reset clears the count.")
    t = p.play(12, SENSOR_1=[(1, 1.5), (2, 2.5), (3, 3.5), (8, 8.5)], RESET_BUTTON=[(6, 6.5)])
    assert t.is_like(0.1, INDICATOR_LAMP=[(3, 6)]), t


@pytest.mark.parametrize("text", [
    "Count each filled bottle. After 12 bottles, stop the conveyor. Press Start to run the conveyor. Reset clears the count.",
    "Count each filled bottle. Press Start to run the motor.",
    "When the bottle sensor detects a bottle, start the motor. Count each filled bottle. After 12 bottles, turn on the lamp. Reset clears the count.",
])
def test_the_missing_sensor_of_a_count_is_reported(text):
    p = Program(text)
    assert p.result["ir_validation"]["status"] == "incomplete"
    assert told(p).count("The sensor that detects each bottle is missing") > ("After" in text), "said about the count and about what waits for it"
    assert not {"CONVEYOR", "INDICATOR_LAMP"} & {r["outputs"][0]["name"] for r in p.result["program"]["rungs"]}


def test_two_counts_of_the_same_thing_are_not_mixed_up():
    p = Program("Count filled bottles with Sensor 1. Count capped bottles with Sensor 2. After 10 capped bottles, turn on the lamp. Reset clears the count.")
    assert "There are 2 things that are counted" in told(p)


# ── "Then" ──

@pytest.mark.parametrize("style", ["SEAL_IN", "SET_RESET"])
@pytest.mark.parametrize("fill", [
    "stop the conveyor and open the valve for 6 seconds. Then run the conveyor again.",
    "stop the conveyor and open the valve for 6 seconds, then run the conveyor again.",
    "stop the conveyor and open the valve for 6 seconds. After that, run the conveyor again.",
    "open the valve for 6 seconds and stop the conveyor. Then run the conveyor again."])
def test_then_waits_until_everything_before_it_is_over(fill, style):
    """The conveyor is named first, but it must not run again while the valve is still open."""
    p = Program(f"When Start is pressed, run the conveyor. When Sensor 1 detects a bottle, {fill} Repeat the cycle until Stop is pressed.", style)
    assert p.result["ir_validation"]["status"] == "valid", told(p)
    t = p.play(20, START_BUTTON=[(0, 0.4)], SENSOR_1=[(2, 8.5), (12, 18.5)])
    assert t.is_like(0.2, CONVEYOR=[(0, 2), (8, 12), (18, 20)], SOLENOID=[(2, 8), (12, 18)]), t


@pytest.mark.parametrize("step, second, third", [
    ("stop Motor 1 and run Motor 2 for 5 seconds. Then run Motor 3.", (2, 7), (7, 20)),
    ("run Motor 2 for 5 seconds and stop Motor 1. Then run Motor 3.", (2, 7), (7, 20)),
    ("stop Motor 1 and run Motor 2 for 5 seconds. Then after 2 seconds, run Motor 3.", (2, 7), (9, 20)),
    ("stop Motor 1 and start Motor 2 after 5 seconds. Then run Motor 3.", (7, 20), (7, 20)),
    ("stop Motor 1 and start Motor 2. Then run Motor 3.", (2, 20), (2, 20))])
def test_then_does_not_depend_on_which_device_is_named_first(step, second, third):
    p = Program(f"Press Start to run Motor 1. When Sensor 1 is active, {step} Press Stop to stop everything.")
    assert p.result["ir_validation"]["status"] == "valid", told(p)
    t = p.play(20, START_BUTTON=[(0, 0.4)], SENSOR_1=[(2, 3)])
    assert t.is_like(0.2, MOTOR_1=[(0, 2)], MOTOR_2=[second], MOTOR_3=[third]), t


def test_a_time_without_then_still_counts_from_the_signal():
    """'Open the valve for 6 seconds. After 6 seconds, ...' are the same six seconds."""
    p = Program("When Start is pressed, run the conveyor. When Sensor 1 detects a bottle, stop the conveyor and open the valve for 6 seconds. After 6 seconds, run "
                "the conveyor again. Repeat the cycle until Stop is pressed.")
    t = p.play(11, START_BUTTON=[(0, 0.4)], SENSOR_1=[(2, 8.5)])
    assert t.is_like(0.2, CONVEYOR=[(0, 2), (8, 11)], SOLENOID=[(2, 8)]), t
