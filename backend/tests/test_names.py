"""'Stop all the motors' stops every motor, 'the motor' is no guess, and devices with different names stay separate.

The ladders are run scan by scan by `ladder_reader`, which reads the rungs only. All of this is a simulation, no PLC is involved.
"""

import re

import pytest

from ladder_reader import Program
from plc.dictionary import INPUTS, OUTPUTS
from plc.names import KINDS, kind_of, tell_devices_apart
from plc.pipeline import process_text


def ladder(text: str) -> dict[str, str]:
    result = process_text(text)
    assert result["ir_validation"]["status"] == "valid", [i["message"] for i in result["program"]["issues"]]
    return {e["target"]: e["text"].split(" = ", 1)[1] for e in result["logic"]}


def refused(text: str, *words: str) -> dict:
    """The program is incomplete, and one message holds all these words."""
    result = process_text(text)
    assert result["ir_validation"]["status"] != "valid", [e["text"] for e in result["logic"]]
    messages = [f"{i['message']} {i['suggestion']}" for i in result["program"]["issues"]]
    assert any(all(w in m for w in words) for m in messages), messages
    return result


# ── "all the motors" ──

GROUPS = ["all motors", "all the motors", "all of the motors", "both motors", "both the motors", "both of the motors", "every motor", "each motor",
          "every single motor", "each of the motors", "every one of the motors", "the motors", "the two motors", "all two motors", "motors", "everything"]


@pytest.mark.parametrize("order", ["start first", "stop first"])
@pytest.mark.parametrize("group", GROUPS)
def test_stop_stops_every_motor(group, order):
    sentences = ["Press Start to run Motor 1 and Motor 2 and keep them running.", f"Press Stop to stop {group}."]
    program = Program(" ".join(sentences if order == "start first" else sentences[::-1]))
    program.press("START_BUTTON")
    assert program.run(5) == {"MOTOR_1", "MOTOR_2"}
    assert program.press("STOP_BUTTON") == set()
    assert program.run(5) == set()


@pytest.mark.parametrize("kind, plural, device", [
    ("pump", "pumps", "PUMP"), ("valve", "valves", "SOLENOID"), ("fan", "fans", "FAN"), ("conveyor", "conveyors", "CONVEYOR"),
    ("heater", "heaters", "HEATER"), ("cylinder", "cylinders", "CYLINDER"), ("lamp", "lamps", "INDICATOR_LAMP"),
])
@pytest.mark.parametrize("group", ["all the {}", "all of the {}", "both {}", "all {}"])
def test_every_kind_of_device_can_be_a_group(kind, plural, device, group):
    program = Program(f"Press Start to turn on {kind} 1 and {kind} 2 and keep them on. Press Stop to turn off {group.format(plural)}.")
    program.press("START_BUTTON")
    assert program.run(5) == {f"{device}_1", f"{device}_2"}
    assert program.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("group", ["all the motors", "all three motors", "every motor", "the motors", "all of the 3 motors"])
def test_three_motors(group):
    program = Program(f"Press Start to run Motor 1, Motor 2 and Motor 5 and keep them running. Press Stop to stop {group}.")
    program.press("START_BUTTON")
    assert program.run(5) == {"MOTOR_1", "MOTOR_2", "MOTOR_5"}
    assert program.press("STOP_BUTTON") == set()


def test_both_motors_need_not_be_motor_1_and_motor_2():
    program = Program("Press Stop to stop both motors. Press Start to run Motor 3 and Motor 4 and keep them running.")
    program.press("START_BUTTON")
    assert program.run(5) == {"MOTOR_3", "MOTOR_4"}
    assert program.press("STOP_BUTTON") == set()


def test_two_groups_in_one_sentence():
    program = Program("Press Start to run Motor 1, Motor 2, Pump 1 and Pump 2 and keep them running. Press Stop to stop all the motors and all the pumps.")
    program.press("START_BUTTON")
    assert len(program.run(5)) == 4
    assert program.press("STOP_BUTTON") == set()


def test_a_group_leaves_other_devices_alone():
    program = Program("Press Start to run Motor 1, Motor 2 and Pump 1 and keep them running. Press Stop to stop all the motors.")
    program.press("START_BUTTON")
    assert program.press("STOP_BUTTON") == {"PUMP_1"}


def test_named_devices_are_in_the_group():
    program = Program("Press Start to run the left pump and the right pump and keep them running. Press Stop to stop all the pumps.")
    program.press("START_BUTTON")
    assert program.run(5) == {"LEFT_PUMP", "RIGHT_PUMP"}
    assert program.press("STOP_BUTTON") == set()


def test_a_number_of_motors_without_names():
    assert set(ladder("Start all three motors when Sensor 1 is active.")) == {"MOTOR_1", "MOTOR_2", "MOTOR_3"}


@pytest.mark.parametrize("text, words", [
    ("Press Start to run Motor 1, Motor 2 and Motor 3. Press Stop to stop both motors.", "3 motors are named"),
    ("Press Start to run Motor 1 and Motor 2. Press Stop to stop all three motors.", "2 motors are named"),
    ("Press Start to run Motor 1. Press Stop to stop both motors.", "only one motor is named"),
    ("Press Start to run Motor 1, Motor 2 and Motor 3. Each motor stops when its overload trips.", "something else for each motor"),
    ("When Sensor 1 is active, start Motor 1, Motor 2 and Motor 3. Press Stop to stop the other motors.", "'other motors'"),
])
def test_a_group_that_is_not_clear(text, words):
    refused(text, words)


@pytest.mark.parametrize("devices, group, running", [
    ("the conveyor motor and Motor 2", "all motors", {"CONVEYOR", "MOTOR_2"}),
    ("the conveyor motor", "all motors", {"CONVEYOR"}),
    ("the drill motor and the conveyor motor", "every motor", {"MOTOR", "CONVEYOR"}),
    ("the drill motor and the conveyor motor", "both motors", {"MOTOR", "CONVEYOR"}),
    ("the left motor, the right motor and the conveyor motor", "all three motors", {"LEFT_MOTOR", "RIGHT_MOTOR", "CONVEYOR"}),
    ("the infeed conveyor motor and the outfeed conveyor motor", "all the motors", {"INFEED_CONVEYOR", "OUTFEED_CONVEYOR"}),
    ("the pump motor and the fan motor", "all the motors", {"PUMP_MOTOR", "FAN_MOTOR"}),
])
def test_a_conveyor_motor_is_a_motor(devices, group, running):
    program = Program(f"Press Start to run {devices}. Press Stop to stop {group}.")
    program.press("START_BUTTON")
    assert program.run(5) == running
    assert program.press("STOP_BUTTON") == set() and program.run(5) == set()


@pytest.mark.parametrize("text, words", [
    ("Press Start to run the conveyor. Press Stop to stop all motors.", "no motor is named"),
    ("Press Start to run the pump and the fan. Press Stop to stop both motors.", "no motor is named"),
    ("Press Start to run the conveyor and Motor 1. Press Stop to stop all motors.", "whether 'all motors' includes CONVEYOR"),
    ("Press Start to run Motor 1, Motor 2 and the conveyor motor. Press Stop to stop both motors.", "3 motors are named"),
])
def test_a_conveyor_that_may_be_meant_is_asked_about(text, words):
    refused(text, words)


def test_a_pump_with_a_condition_of_its_own_is_not_asked_about():
    assert ladder("Press Start to run Motor 1. Press Stop to stop all motors. Independently, run the pump when Sensor 1 is active.")["PUMP"] == "SENSOR_1"


# ── "the motor" beside several ──

@pytest.mark.parametrize("text", [
    "Press Start to run Motor 1 and Motor 2. Press Stop to stop the motor.",
    "Press Stop to stop the motor. Press Start to run Motor 1 and Motor 2.",
    "When Sensor 1 is active, start Motor 1. When Sensor 2 is active, start Motor 2. When Sensor 3 is active, stop the motor.",
    "When Sensor 1 is active, start Motor 1. When Sensor 2 is active, start Motor 2. If the temperature sensor is active, stop the running motor.",
])
def test_the_motor_is_not_motor_1(text):
    result = refused(text, "motor' ", "Give each motor a name or a number of its own")
    assert not result["logic"]


@pytest.mark.parametrize("kind, plural", [("pump", "pumps"), ("valve", "valves"), ("fan", "fans"), ("conveyor", "conveyors"), ("heater", "heaters")])
def test_no_device_is_guessed(kind, plural):
    refused(f"Press Start to turn on {kind} 1 and {kind} 2. Press Stop to turn off the {kind}.", f"'the {kind}' can mean '{kind} 1' and '{kind} 2'")


@pytest.mark.parametrize("kind", ["sensor", "limit switch", "pressure sensor"])
def test_no_input_is_guessed(kind):
    refused(f"When {kind} 1 is active, start Motor 1. When {kind} 2 is active, start Motor 2. When the {kind} is active, sound the alarm.",
            f"'the {kind}' can mean")


def test_the_start_button_is_not_guessed():
    refused("Press start button 1 to run Motor 1. Press start button 2 to run Motor 2. When Start is pressed, sound the alarm.", "'start' can mean")


@pytest.mark.parametrize("text, expected", [
    ("Press Start to run Motor 2. Press Stop to stop the motor.", {"MOTOR_2": "(START_BUTTON OR MOTOR_2) AND NOT STOP_BUTTON"}),
    ("Start Motor 2 when Sensor 1 is active and stop the motor when Sensor 2 is active. Start Motor 1 when Sensor 3 is active.",
     {"MOTOR_1": "SENSOR_3", "MOTOR_2": "SENSOR_1 AND NOT SENSOR_2"}),
    ("Press Start to run the mixer motor. Press Stop to stop the motor.", {"MOTOR": "(START_BUTTON OR MOTOR) AND NOT STOP_BUTTON"}),
])
def test_the_motor_that_is_clear(text, expected):
    assert ladder(text) == expected


def test_the_other_motor():
    text = ("When Sensor 1 is active, run Motor 1. When Sensor 2 is active, run Motor 2. "
            "When Motor 1 is running, stop the other motor.")
    assert ladder(text)["MOTOR_2"] == "SENSOR_2 AND NOT MOTOR_1"


def test_another_motor_is_the_second_one():
    assert set(ladder("When Sensor 1 is active, start the motor. When Sensor 2 is active, start another motor.")) == {"MOTOR_1", "MOTOR_2"}


# ── Different names, different devices ──

@pytest.mark.parametrize("text, expected", [
    ("When the bottle sensor is active, open the fill valve. When the cap sensor is active, open the drain valve.",
     {"FILL_VALVE": "BOTTLE_SENSOR", "DRAIN_VALVE": "CAP_SENSOR"}),
    ("When the left limit switch is active, start the left motor. When the right limit switch is active, start the right motor.",
     {"LEFT_MOTOR": "LEFT_LIMIT_SWITCH", "RIGHT_MOTOR": "RIGHT_LIMIT_SWITCH"}),
    ("When the inlet pressure sensor is active, run the feed pump. When the outlet pressure sensor is active, run the drain pump.",
     {"FEED_PUMP": "INLET_PRESSURE_SENSOR", "DRAIN_PUMP": "OUTLET_PRESSURE_SENSOR"}),
    ("When the high level sensor is active, open the drain valve. When the low level sensor is active, open the fill valve.",
     {"DRAIN_VALVE": "HIGH_LEVEL_SENSOR", "FILL_VALVE": "LOW_LEVEL_SENSOR"}),
    ("Run the cooling fan when Sensor 1 is active. Run the exhaust fan when Sensor 2 is active.", {"COOLING_FAN": "SENSOR_1", "EXHAUST_FAN": "SENSOR_2"}),
    ("Sound the horn when Sensor 1 is active. Sound the buzzer when Sensor 2 is active.", {"HORN": "SENSOR_1", "BUZZER": "SENSOR_2"}),
    ("Run the infeed conveyor when Sensor 1 is active. Run the outfeed conveyor when Sensor 2 is active.",
     {"INFEED_CONVEYOR": "SENSOR_1", "OUTFEED_CONVEYOR": "SENSOR_2"}),
    ("Extend the clamp cylinder when Sensor 1 is active. Extend the push cylinder when Sensor 2 is active.",
     {"CLAMP_CYLINDER": "SENSOR_1", "PUSH_CYLINDER": "SENSOR_2"}),
])
def test_devices_with_different_names(text, expected):
    assert ladder(text) == expected


def test_buttons_with_different_names():
    program = Program("Press the forward button to run Motor 1. Press the reverse button to run Motor 2.")
    assert program.run(1, FORWARD_BUTTON=True) == {"MOTOR_1"}
    assert program.run(1, FORWARD_BUTTON=False, REVERSE_BUTTON=True) == {"MOTOR_2"}


def test_start_and_stop_buttons_with_names():
    program = Program("Press the left start button to run Motor 1 and keep it running. Press the right start button to run Motor 2 and keep it running. "
                      "Press Stop to stop both motors.")
    assert program.press("LEFT_START_BUTTON") == {"MOTOR_1"}
    assert program.press("RIGHT_START_BUTTON") == {"MOTOR_1", "MOTOR_2"}
    assert program.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("the", ["the ", ""])
def test_each_motor_has_its_own_overload(the):
    program = Program(f"Press Start to run Motor 1 and Motor 2 and keep them running. If {the}motor 1 overload trips, stop Motor 1. "
                      f"If {the}motor 2 overload trips, stop Motor 2. Press Stop to stop both motors.")
    program.press("START_BUTTON")
    assert program.run(1, MOTOR_1_OVERLOAD_RELAY=True) == {"MOTOR_2"}


@pytest.mark.parametrize("text, devices", [
    ("When Sensor 1 is active, open the fill and drain valves.", {"FILL_VALVE", "DRAIN_VALVE"}),
    ("When Sensor 1 is active, run the left and right pumps.", {"LEFT_PUMP", "RIGHT_PUMP"}),
    ("When Sensor 1 is active, run the infeed, transfer and outfeed conveyors.", {"INFEED_CONVEYOR", "TRANSFER_CONVEYOR", "OUTFEED_CONVEYOR"}),
])
def test_a_list_of_names(text, devices):
    assert set(ladder(text)) == devices


def test_a_device_that_describes_another_one_is_no_device():
    assert set(ladder("When the pump pressure sensor is active, open the tank valve.")) == {"SOLENOID"}
    result = process_text("When Sensor 1 is active, start the pump motor.")
    assert {d["id"] for d in result["ir"]["devices"]} == {"SENSOR_1", "MOTOR"}


@pytest.mark.parametrize("text", [
    "When Sensor 1 is active, open the fill valve. When Sensor 2 is active, open the drain valve. When Sensor 3 is active, close the valve.",
    "When Sensor 1 is active, run the left pump. When Sensor 2 is active, run the right pump. Press Stop to stop the pump.",
    "When the bottle sensor is active, start Motor 1. When the cap sensor is active, start Motor 2. When the sensor is active, sound the alarm.",
    "Press the forward button to run Motor 1. Press the reverse button to run Motor 2. Press the button to sound the alarm.",
])
def test_a_name_that_is_left_out(text):
    refused(text, "can mean")


def test_a_different_word_may_be_another_device():
    refused("Run the fan when Sensor 1 is active. Run the blower when Sensor 2 is active.", "'the fan' and 'blower' are the same fan")


@pytest.mark.parametrize("text, expected", [
    ("Start the pump when the pressure sensor is active. Stop the pump when the sensor is off.", {"PUMP": "PRESSURE_SENSOR"}),
    ("When the start button is pressed, run the fan and keep it running after the button is released. Press Stop to stop the fan.",
     {"FAN": "(START_BUTTON OR FAN) AND NOT STOP_BUTTON"}),
])
def test_the_sensor_and_the_button_of_the_text(text, expected):
    assert ladder(text) == expected


def test_a_single_device_keeps_its_plain_name():
    assert ladder("When the bottle sensor is active, open the fill valve.") == {"SOLENOID": "SENSOR"}


@pytest.mark.parametrize("text", [
    "When the bottle sensor is active, open the fill valve. When the cap sensor is active, close the valve and open the drain valve.",
    "When no bottle is detected by the bottle sensor for 5 seconds, open the fill valve. When the cap sensor is active, open the drain valve.",
    "Count each bottle detected by the bottle sensor. After 5 bottles, run the left pump. When the cap sensor is active, run the right pump.",
    "Press Start to run Motor 1 and Motor 2. Press Stop to stop the motor.",
    "If the motor 1 overload trips, turn on the red light. If the motor 2 overload trips, turn on the green light.",
])
def test_the_numbers_of_the_names_are_never_shown(text):
    assert not re.search(r"(?<!\d)90\d(?!\d)", str(process_text(text)))


def test_the_words_of_the_user_are_shown():
    text = "When Sensor 1 is active, start Motor 2 and stop the motor when Sensor 2 is active"
    assert text.lower() in [s["text"] for s in process_text(text)["ir"]["statements"]]


@pytest.mark.parametrize("words", ["next red light", "same red light", "current red light"])
def test_the_next_red_light_is_the_red_light(words):
    assert ladder(f"Turn on the red light when Sensor 1 is active. Turn on the green light when Sensor 2 is active. "
                  f"Turn off the {words} when Sensor 3 is active.") == {"RED_LIGHT": "SENSOR_1 AND NOT SENSOR_3", "GREEN_LIGHT": "SENSOR_2"}


def test_the_next_red_light_in_a_cycle():
    text = ("When Start is pressed, turn on the red light. After 5 seconds, turn off the red light and turn on the green light. After 5 seconds, "
            "turn off the green light and turn on the next red light. Repeat the cycle until Stop is pressed. Press Stop to turn off all the lights.")
    assert {o["target"] for o in process_text(text)["ir"]["operations"]} == {"RED_LIGHT", "GREEN_LIGHT"}


@pytest.mark.parametrize("text, words", [
    ("Turn on the red light when Sensor 1 is active. Turn on the next light when Sensor 2 is active.", "'the next light' does not say which light"),
    ("Run Motor 1 when Sensor 1 is active. Run the next motor when Sensor 2 is active.", "'the next motor' does not say which motor"),
    ("Run the left motor when Sensor 1 is active. Run the next motor when Sensor 2 is active.", "'the next motor' does not say which motor"),
])
def test_the_next_one_without_a_name_is_asked_about(text, words):
    refused(text, words)


def test_both_motors_are_the_two_that_were_named_so_far():
    program = Program("Press Start to run the left motor and the right motor. When Sensor 3 is active, stop both motors. After 5 seconds, start the "
                      "main motor. Press Stop to stop everything.")
    assert program.press("START_BUTTON") == {"LEFT_MOTOR", "RIGHT_MOTOR"}
    assert program.run(1, SENSOR_3=True) == set() and program.run(5.5) == {"MAIN_MOTOR"}
    assert program.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("text", [
    "Start the motors when Start is pressed. Press Stop to stop the motors.", "Press Start to open the valves. Press Stop to close all valves.",
    "Turn on the lights when Sensor 1 is active.", "Run all the pumps while Sensor 1 is active."])
def test_a_number_of_devices_that_is_not_said_is_asked_about(text):
    refused(text, "does not say how many", "Name each of them")


def test_two_places_may_be_two_lamps():
    refused("Turn on the lamp above the door when Sensor 1 is on. Turn on the lamp at the exit when Sensor 2 is on.",
            "whether 'lamp above the door' and 'lamp at the exit' are the same light")
    assert ladder("Turn on the red lamp above the door when Sensor 1 is on. Turn on the green lamp at the exit when Sensor 2 is on.") == {
        "RED_LIGHT": "SENSOR_1", "GREEN_LIGHT": "SENSOR_2"}


@pytest.mark.parametrize("text, reason", [
    ("Start the pump. Start the right pump when Sensor 1 is active.", "whether 'the pump' and 'right pump' are the same pump"),
    ("Turn on the light when Sensor 1 is active. Turn on the red light when Sensor 2 is active.", "whether 'the light' and 'red light' are the same light")])
def test_a_device_with_and_without_a_name_may_be_the_same(text, reason):
    refused(text, reason)


def test_named_motors_need_a_new_start_after_a_trip():
    plc = Program("Start the left motor and the right motor when Start is pressed. If the overload trips, stop both motors. "
                  "Start must be pressed again before the motors can run.")
    both = {"LEFT_MOTOR", "RIGHT_MOTOR"}
    assert plc.run(1, START_BUTTON=True) == both and plc.run(1, OVERLOAD_RELAY=True) == set()
    assert plc.run(1, OVERLOAD_RELAY=False) == set(), "Start is still held"
    assert plc.run(1, START_BUTTON=False) == set() and plc.press("START_BUTTON") == both


@pytest.mark.parametrize("rule, locked", [
    ("A new press of Start 1 is required before the sequence can run again.", {"MOTOR_1_LOCK"}),
    ("A new Start press is required before the sequence can run again.", {"MOTOR_1_LOCK", "MOTOR_2_LOCK"})])
def test_a_rule_about_the_start_buttons(rule, locked):
    found = ladder(f"Press Start 1 to run Motor 1. Press Start 2 to run Motor 2. Press Stop to stop everything. {rule}")
    assert {name for name in found if name.endswith("LOCK")} == locked


def test_drilling_belongs_to_the_drilling_motor():
    program = Program("Press Start to run the feed motor. When Sensor 1 is active, stop the feed motor and start the drilling motor. After 5 seconds, stop "
                      "the drilling motor. Once drilling is completed, start the fan. Press Stop to stop everything.")
    assert program.press("START_BUTTON") == {"FEED_MOTOR"}
    assert program.run(1, SENSOR_1=True) == {"DRILLING_MOTOR"} and program.run(5, SENSOR_1=False) == {"FAN"}


# ── The names themselves ──

def test_ids_say_which_kind_of_device_it_is():
    for kind in KINDS:
        assert kind_of(kind.device) == kind_of(f"{kind.device}_2") == kind.device
    known = {"FILL_VALVE": "SOLENOID", "LEFT_PUMP": "PUMP", "FORWARD_BUTTON": "PUSH_BUTTON", "LEFT_START_BUTTON": "START_BUTTON", "HORN": "ALARM",
             "BOTTLE_SENSOR": "SENSOR", "INLET_PRESSURE_SENSOR": "PRESSURE_SENSOR", "MOTOR_1_OVERLOAD_RELAY": "OVERLOAD_RELAY", "RED_LIGHT_2": "INDICATOR_LAMP",
             "MIXING_LEVEL_LOW": "LEVEL_LOW"}
    assert {name: kind_of(name) for name in known} == known


def test_every_device_of_the_dictionary_has_a_kind():
    assert {k.device for k in KINDS} == {*INPUTS, *OUTPUTS}


def test_a_number_of_the_user_is_not_taken_for_a_name():
    names = tell_devices_apart(["run the left pump when sensor 901 is active", "run the right pump when sensor 2 is active"])
    assert not {901, 902} & set(names.names)
