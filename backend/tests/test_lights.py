"""Lights are told apart by number, colour and name. Lights that cannot be told apart are refused."""

import pytest

from plc.names import is_light, tell_devices_apart as tell_lights_apart
from plc.pipeline import process_text
from ladder_reader import Program
from test_ir import messages


def ladder(text: str) -> dict[str, str]:
    result = process_text(text)
    assert result["ir_validation"]["status"] == "valid", messages(result, "error")
    return {e["target"]: e["text"].split(" = ", 1)[1] for e in result["logic"]}


def refused(text: str) -> str:
    """Everything the user is told about a program that has no rung for any of its lights."""
    result = process_text(text)
    assert result["ir_validation"]["status"] == "incomplete"
    assert not [r for r in result["program"]["rungs"] if "LIGHT" in r["outputs"][0]["name"] or "LAMP" in r["outputs"][0]["name"]]
    return "\n".join(f"{i['message']} {i['suggestion']}" for i in result["program"]["issues"])


# ── Colours, names and numbers ──

@pytest.mark.parametrize("text, expected", [
    ("Turn on the red light when Sensor 1 is active. Turn on the green light when Sensor 2 is active.",
     {"RED_LIGHT": "SENSOR_1", "GREEN_LIGHT": "SENSOR_2"}),
    ("Turn on red light when Sensor 1 is active and yellow light when Sensor 2 is active.",
     {"RED_LIGHT": "SENSOR_1", "YELLOW_LIGHT": "SENSOR_2"}),
    ("Turn on the red lamp when Sensor 1 is active. Turn on the green pilot light when Sensor 2 is active. Turn on Lamp 3 when the red light is on.",
     {"RED_LIGHT": "SENSOR_1", "GREEN_LIGHT": "SENSOR_2", "INDICATOR_LAMP_3": "RED_LIGHT"}),
    ("Turn on the green light when the motor is running and the red light when it is stopped. Start the motor when Start is pressed.",
     {"GREEN_LIGHT": "MOTOR", "RED_LIGHT": "NOT MOTOR", "MOTOR": "START_BUTTON"}),
    ("Turn on the run light when Sensor 1 is active. Turn on the fault light when the overload relay is active.",
     {"RUN_LIGHT": "SENSOR_1", "FAULT_LIGHT": "OVERLOAD_RELAY"}),
    ("Turn on run light when Sensor 1 is active. Turn on stop light when Sensor 2 is active.",
     {"RUN_LIGHT": "SENSOR_1", "STOP_LIGHT": "SENSOR_2"}),
    ("Turn on the pump 1 light when pump 1 is running. Turn on the pump 2 light when pump 2 is running. "
     "Start pump 1 when Sensor 1 is active. Start pump 2 when Sensor 2 is active.",
     {"PUMP_1_LIGHT": "PUMP_1", "PUMP_2_LIGHT": "PUMP_2", "PUMP_1": "SENSOR_1", "PUMP_2": "SENSOR_2"}),
    ("Turn on red light 1 when Sensor 1 is active. Turn on red light 2 when Sensor 2 is active. Turn on green light 1 when Sensor 3 is active.",
     {"RED_LIGHT_1": "SENSOR_1", "RED_LIGHT_2": "SENSOR_2", "GREEN_LIGHT_1": "SENSOR_3"}),
    ("Turn on the first red light when Sensor 1 is active. Turn on the second red light when Sensor 2 is active. Turn on the green light when Sensor 3 is active.",
     {"RED_LIGHT_1": "SENSOR_1", "RED_LIGHT_2": "SENSOR_2", "GREEN_LIGHT": "SENSOR_3"}),
    ("Turn on Lamp 1 when Sensor 1 is active. Turn on the red light when Sensor 2 is active.",
     {"INDICATOR_LAMP_1": "SENSOR_1", "RED_LIGHT": "SENSOR_2"}),
    ("Turn on red light and fault light when Sensor 1 is active.", {"RED_LIGHT": "SENSOR_1", "FAULT_LIGHT": "SENSOR_1"}),
    ("Turn on the start button light when Sensor 1 is active. Turn on the red light when the start light is on.",
     {"START_LIGHT": "SENSOR_1", "RED_LIGHT": "START_LIGHT"}),
    ("Turn on the red fault light when Sensor 1 is active. Turn on the green light when the fault light is off.",
     {"RED_FAULT_LIGHT": "SENSOR_1", "GREEN_LIGHT": "NOT RED_FAULT_LIGHT"}),
])
def test_every_light_has_its_own_output(text, expected):
    assert ladder(text) == expected


@pytest.mark.parametrize("text", [
    "Turn on the red light when Sensor 1 is active. When Sensor 2 is active, turn on the light.",
    "Turn on the run light when Sensor 1 is active. When Sensor 2 is active, turn on the run light.",
    "Turn on the lamp when Sensor 1 is active. When Sensor 2 is active, turn on the light.",
])
def test_a_single_light_keeps_its_name(text):
    assert ladder(text) == {"INDICATOR_LAMP": "SENSOR_1 OR SENSOR_2"}


@pytest.mark.parametrize("name", ["motor", "alarm", "tank full", "cycle complete", "start button", "motor running"])
def test_the_name_of_a_light_is_no_other_device(name):
    assert ladder(f"Turn on the {name} light when Sensor 1 is active.") == {"INDICATOR_LAMP": "SENSOR_1"}


def test_the_lamp_after_lamp_2_is_lamp_2():
    assert ladder("Press Start to turn on Lamp 2. Press Stop to turn off the lamp.") == {
        "INDICATOR_LAMP_2": "(START_BUTTON OR INDICATOR_LAMP_2) AND NOT STOP_BUTTON"}


# ── All of them, and "lights" as a verb ──

@pytest.mark.parametrize("words", ["all lights", "all the lights", "all of the lights", "all three lights", "all lamps"])
def test_all_lights(words):
    p = Program(f"When Start is pressed, turn on the red, yellow and green lights and keep them on. When Stop is pressed, turn off {words}.")
    assert p.press("START_BUTTON") == {"RED_LIGHT", "YELLOW_LIGHT", "GREEN_LIGHT"}
    assert p.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("words", ["both lights", "both of the lights", "all lights", "all the lights"])
def test_all_numbered_lamps(words):
    p = Program(f"When Start is pressed, turn on Lamp 1 and Lamp 2 and keep them on. When Stop is pressed, turn off {words}.")
    assert p.press("START_BUTTON") == {"INDICATOR_LAMP_1", "INDICATOR_LAMP_2"}
    assert p.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("text", [
    "Lamp 1 lights when Sensor 1 is active. Lamp 2 lights when Sensor 2 is active.",
    "Lamp 1 lights up when Sensor 1 is active. Lamp 2 lights up when Sensor 2 is active.",
    "When Sensor 1 is active, light Lamp 1. When Sensor 2 is active, light Lamp 2.",
])
def test_a_verb_is_no_third_light(text):
    assert ladder(text) == {"INDICATOR_LAMP_1": "SENSOR_1", "INDICATOR_LAMP_2": "SENSOR_2"}


# ── A light shows a state ──

@pytest.mark.parametrize("text", [
    "Turn on the green light when the motor is running and the red light when it is stopped.",
    "Turn on the green light when the motor is running and the red light when the motor is stopped.",
    "Turn on the green light when the motor is running. Turn on the red light when the motor is stopped.",
    "Turn on the green light when the motor is running and turn on the red light when it is off.",
])
def test_run_and_stop_light_over_time(text):
    t = Program(text + " Start the motor when Start is pressed. Stop the motor when Stop is pressed.").play(
        10, START_BUTTON=[(2, 2.5)], STOP_BUTTON=[(7, 7.5)])
    assert t.is_like(0.1, MOTOR=[(2, 7)], GREEN_LIGHT=[(2, 7)], RED_LIGHT=[(0, 2), (7, 10)]), t


def test_it_is_read_like_this_only_between_two_lights():
    """'Start the fan when it is running' can be about the motor, so the sensor must not be taken for it."""
    result = process_text("Start Motor 1 when Sensor 1 is active and start the fan when it is on.")
    assert "FAN" not in {r["outputs"][0]["name"] for r in result["program"]["rungs"]}


def test_a_motor_still_waits_for_the_moment_of_the_stop():
    assert "it waits for MOTOR_1 to stop" in "\n".join(i["message"] for i in process_text(
        "Start Motor 1 when Start is pressed. Start Motor 2 when Motor 1 is stopped.")["program"]["issues"])


def test_a_light_that_is_kept_on_remembers_the_stop():
    p = Program("When the motor is stopped, turn on the lamp and keep it on until Reset is pressed. Start the motor when Start is pressed. "
                "Stop the motor when Stop is pressed.")
    t = p.play(12, START_BUTTON=[(2, 2.5)], STOP_BUTTON=[(5, 5.5)], RESET_BUTTON=[(9, 9.5)])
    assert t.is_like(0.1, MOTOR=[(2, 5)], INDICATOR_LAMP=[(5, 9)]), t


def test_a_traffic_light_over_time():
    p = Program("When Start is pressed, turn on the green light for 6 seconds, then turn on the yellow light for 2 seconds, "
                "then turn on the red light for 4 seconds. Repeat until Stop is pressed.")
    t = p.play(30, START_BUTTON=[(1, 1.5)], STOP_BUTTON=[(27, 27.5)])
    assert t.is_like(GREEN_LIGHT=[(1, 7), (13, 19), (25, 27)], YELLOW_LIGHT=[(7, 9), (19, 21)], RED_LIGHT=[(9, 13), (21, 25)]), t


# ── Lights that cannot be told apart ──

@pytest.mark.parametrize("text, reason", [
    ("Turn on a light when Sensor 1 is active. Turn on another light when Sensor 2 is active.", "does not say which light is meant"),
    ("Turn on a light when Sensor 1 is active. Turn on the other light when Sensor 2 is active.", "does not say which light is meant"),
    ("Turn on a light when Sensor 1 is active. Turn on a light when Sensor 2 is active.", "or another one"),
    ("Turn on two lights when Sensor 1 is active.", "does not name each light"),
    ("Turn on the run and fault lights when Sensor 1 is active.", "does not name each light"),
    ("Turn on the red light when Sensor 1 is active. Turn on the green light when Sensor 2 is active. When Sensor 3 is active, turn on the light.",
     "can mean 'red light' and 'green light'"),
    ("Turn on Lamp 1 when Sensor 1 is active. Turn on Lamp 2 when Sensor 2 is active. When Sensor 3 is active, turn on the lamp.",
     "can mean 'lamp 1' and 'lamp 2'"),
    ("Turn on the red light when Sensor 1 is active. Turn on the red fault light when Sensor 2 is active.", "are the same light"),
    ("Turn on the fault light when Sensor 1 is active. Turn on the motor fault light when Sensor 2 is active.", "are the same light"),
    ("Turn on the yellow light when Sensor 1 is active. Turn on the amber light when Sensor 2 is active.", "Use one colour name"),
    ("Turn on the red light when Sensor 1 is active. Turn on the green light when Sensor 2 is active. "
     "Turn on Lamp 1 when Sensor 3 is active. Press Stop to turn off both lights.", "3 lights are named"),
    ("Turn on fault light when Sensor 1 is active and run light when Sensor 2 is active.", "names a light or a command"),
    ("When the light sensor is active, turn on the red light.", "is no light that can be switched"),
])
def test_lights_that_cannot_be_told_apart_are_refused(text, reason):
    assert reason in refused(text)


def test_a_light_curtain_is_reported_once():
    said = refused("When the light curtain is active, start the motor. Turn on the red light when Sensor 1 is active. Turn on the green light when Sensor 2 is active.")
    assert "The light curtain is no light" in said and "can mean" not in said


def test_an_unknown_word_is_no_name():
    result = process_text("Kill lamp 1 when Sensor 1 is active. Turn on lamp 2 when Sensor 2 is active.")
    assert [r["outputs"][0]["name"] for r in result["program"]["rungs"]] == ["INDICATOR_LAMP_2"]


# ── What the user sees ──

def test_the_numbers_used_inside_are_never_shown():
    result = process_text("When Start is pressed, turn on the batch complete light and the red light. Turn off all lights after 5 seconds. "
                          "If Sensor 1 is active, blink the red light. When Sensor 2 is active, turn it off.")
    shown = str({k: v for k, v in result.items()})
    assert "BATCH_COMPLETE_LIGHT" in shown and "batch complete light" in shown
    assert "901" not in shown and "902" not in shown


def test_a_number_of_the_user_is_not_taken():
    lights = tell_lights_apart(["turn on the red light when sensor 901 is active", "turn on the green light when sensor 2 is active"])
    assert not {901, 902} & set(lights.names)


def test_ids_of_lights():
    assert is_light("RED_LIGHT") and is_light("PUMP_1_LIGHT") and is_light("RED_LIGHT_2")
    assert not is_light("INDICATOR_LAMP") and not is_light("MOTOR_1") and not is_light("LIGHT")
