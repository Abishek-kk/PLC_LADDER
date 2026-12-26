"""Everyday wordings that used to give a ladder with a different meaning. Each of them is now read as it is meant, or refused with a reason.

The ladders are run scan by scan by `ladder_reader`, which reads the rungs only. All of this is a simulation, no PLC is involved.
"""

import re

import pytest

from ladder_reader import Program
from plc.pipeline import process_text
from plc.unread import MUST_BE_USED, _JOINING, _READ_FOR_THE_SENTENCE


def told(result: dict) -> str:
    return "\n".join(f"{i['message']} {i['suggestion']}" for i in result["program"]["issues"])


def valid(text: str) -> dict[str, str]:
    result = process_text(text)
    assert result["ir_validation"]["status"] == "valid", told(result)
    return {e["target"]: e["text"].split(" = ", 1)[1] for e in result["logic"]}


def refused(text: str, *words: str) -> None:
    """The program is incomplete, no output of it is drawn, and all these words are in the messages."""
    result = process_text(text)
    assert result["ir_validation"]["status"] == "incomplete", [e["text"] for e in result["logic"]]
    assert not result["program"]["rungs"], [r["expression"] for r in result["program"]["rungs"]]
    assert all(w in told(result) for w in words), told(result)


BOTH_RUN = "Start starts both motors. Stop stops both motors."
TWO_OF_THREE = "(SENSOR_1 AND SENSOR_2) OR (SENSOR_1 AND SENSOR_3) OR (SENSOR_2 AND SENSOR_3)"
ANY_OF_THREE = "SENSOR_1 OR SENSOR_2 OR SENSOR_3"
ALL_OF_THREE = "SENSOR_1 AND SENSOR_2 AND SENSOR_3"


# ── How many of them ──

@pytest.mark.parametrize("words, logic", [
    ("at least two of the three sensors", TWO_OF_THREE), ("two of the three sensors", TWO_OF_THREE), ("two of the sensors", TWO_OF_THREE),
    ("a minimum of two of", TWO_OF_THREE), ("any of the three sensors", ANY_OF_THREE), ("one of the three sensors", ANY_OF_THREE),
    ("all three sensors", ALL_OF_THREE), ("all of the three sensors", ALL_OF_THREE), ("the three sensors", ALL_OF_THREE), ("all of", ALL_OF_THREE),
])
def test_a_number_of_sensors(words, logic):
    assert valid(f"Start the pump when {words} Sensor 1, Sensor 2 and Sensor 3 are active.") == {"PUMP": logic}


def test_only_one_of_two_sensors():
    assert valid("Start the pump when only one of the two sensors Sensor 1 and Sensor 2 is active.") == {"PUMP": "SENSOR_1 <> SENSOR_2"}


@pytest.mark.parametrize("text, words", [
    ("Start the pump when two of the three doors Sensor 1, Sensor 2 and Sensor 3 are active.", "'two of' means"),
    ("Start the pump when a maximum of two of Sensor 1, Sensor 2 and Sensor 3 are active.", "'maximum'"),
    ("Turn on the lamp if any sensor is active.", "does not name the devices"),
    ("Turn on the lamp if no sensor is active.", "does not name the devices"),
])
def test_a_number_that_is_not_clear_is_reported(text, words):
    refused(text, words)


def test_all_in_a_command_is_no_number_of_sensors():
    text = ("Start Motor 1 when Start is pressed. After 5 seconds stop Motor 1 and start Motor 2. After 3 seconds stop Motor 2. "
            "Clear all sequence states when Stop is pressed.")
    assert process_text(text)["ir_validation"]["status"] == "valid"


# ── The verb is only said once ──

def test_a_lamp_for_each_sensor():
    text = "Turn on Lamp 1 if Sensor 1 is on, Lamp 2 if Sensor 2 is on and Lamp 3 if Sensor 3 is on."
    assert valid(text) == {f"INDICATOR_LAMP_{n}": f"SENSOR_{n}" for n in (1, 2, 3)}


@pytest.mark.parametrize("later", ["5 seconds later", "after 5 seconds", "then after 5 seconds", "5 seconds later the"])
def test_only_the_second_motor_starts_later(later):
    plc = Program(f"When Start is pressed, start Motor 1 and {later} Motor 2. Stop stops everything.")
    assert plc.press("START_BUTTON") == {"MOTOR_1"}
    assert plc.run(4.5) == {"MOTOR_1"}
    assert plc.run(1) == {"MOTOR_1", "MOTOR_2"}
    assert plc.press("STOP_BUTTON") == set()


@pytest.mark.parametrize("text", [
    "When Start is pressed, start Motor 1 and Motor 2 5 seconds later.",
    "Start Motor 1 when Start is pressed and Motor 2 5 seconds later.",
    f"Stop Motor 2 first and Motor 1 five seconds later when Stop is pressed. {BOTH_RUN.split('.')[0]}.",
])
def test_a_time_that_may_be_for_one_or_both_is_asked_about(text):
    refused(text, "It is not clear for which of MOTOR_")


@pytest.mark.parametrize("text, plan", [
    ("Start Motor 1 and Motor 2 after 5 seconds when Start is pressed.", {"MOTOR_1", "MOTOR_2"}),
    ("When Start is pressed, after 5 seconds start Motor 1 and Motor 2.", {"MOTOR_1", "MOTOR_2"}),
])
def test_a_time_for_both_is_not_asked_about(text, plan):
    program = Program(text)
    assert program.press("START_BUTTON") == set()
    assert program.run(5.5) == plan


# ── What comes before what ──

@pytest.mark.parametrize("text", [
    "Motor 2 starts 5 seconds after Motor 1 and stops 5 seconds before Motor 1. Start starts Motor 1. Stop stops Motor 1.",
    "Start the lamp 3 seconds before the motor starts. Start starts the motor.",
])
def test_a_time_before_something_cannot_be_known(text):
    refused(text, "seconds before': a PLC cannot know in advance")


@pytest.mark.parametrize("text", [
    "After Start is pressed, wait 5 seconds before starting the motor.",
    "When Start is pressed, run the pump for 5 seconds before starting the conveyor. Stop stops everything.",
])
def test_a_wait_before_something_is_clear(text):
    valid(text)


def test_after_a_motor_does_not_say_whether_it_starts_or_stops():
    result = process_text("Stop Motor 1 5 seconds after Motor 2 when Stop is pressed. Start starts both motors.")
    assert "MOTOR_1" in result["ir_validation"]["withheld"] and "'after motor 2' can mean after it has started or after it has stopped" in told(result)


def test_an_order_of_signals_is_not_both_at_once():
    refused("When Sensor 1 and then Sensor 2 are active, start the motor.", "is an order of signals")


def test_after_the_emergency_stop_is_no_condition():
    refused("After the emergency stop, start the motor when Start is pressed.", "does not say whether it is over")


def test_start_does_not_wait_for_a_sensor_that_only_turns_on_a_lamp():
    text = "Start stops the lamp and starts the motor. Sensor 1 turns on the lamp."
    refused(text, "it is not clear whether START_BUTTON may also start MOTOR before SENSOR_1")
    assert valid(text.replace("lamp and starts", "lamp. Independently, Start starts"))["MOTOR"] == "START_BUTTON"


def test_both_when_and_when():
    refused("Turn on the lamp both when Sensor 1 turns on and when Sensor 2 turns on.", "each of the two is enough")


# ── How long ──

@pytest.mark.parametrize("words", ["has been active continuously for 5 seconds", "has been active for 5 seconds", "is held active for 5 seconds",
                                   "has been active for 5 seconds without interruption"])
@pytest.mark.parametrize("order", ["first", "last"])
def test_how_long_a_signal_has_to_last(words, order):
    text = f"Turn on the lamp once Sensor 1 {words}." if order == "last" else f"When Sensor 1 {words}, turn on the lamp."
    assert valid(text) == {"INDICATOR_LAMP": "TON 5 s of (SENSOR_1)"}


def test_a_button_that_is_held_down():
    assert valid("Turn on the lamp when Start is held down for 5 seconds.") == {"INDICATOR_LAMP": "TON 5 s of (START_BUTTON)"}


@pytest.mark.parametrize("signal", ["Sensor 1 sees a bottle", "Sensor 1 detects a box", "Sensor 1 is active", "Start is pressed"])
def test_a_time_that_may_belong_to_the_signal_or_the_lamp(signal):
    refused(f"Turn on the lamp when {signal} for 5 seconds.", "'for 5 seconds' can mean how long")


def test_longer_than_what():
    refused("Turn on the lamp when Sensor 1 is on and leave it on for 5 seconds longer.", "longer than what?")


@pytest.mark.parametrize("text", [
    "When Sensor 1 has been active twice for 4 seconds, turn on the lamp.",
    "When Sensor 1 has been active 3 times for 4 seconds and Sensor 2 is active, turn on the lamp.",
])
def test_a_count_with_a_time_is_reported_and_does_not_break_the_engine(text):
    refused(text, "it is not clear whether each signal has to last that long")


# ── What is counted ──

def test_twice_is_a_count():
    assert valid("When Sensor 1 has been active twice, turn on the lamp. Reset clears the count.") == {
        "INDICATOR_LAMP": "2 counts of (SENSOR_1), reset by RESET_BUTTON"}


@pytest.mark.parametrize("text", ["Turn on the buzzer three times when Sensor 1 is on.", "Extend the cylinder 3 times when Start is pressed.",
                                  "Run the fan at 50 percent when Sensor 1 is on."])
def test_a_number_of_times_is_no_number_of_a_device(text):
    refused(text)
    assert not re.search(r"(?:ALARM|CYLINDER|FAN)_\d", told(process_text(text)))


def test_a_count_that_clears_itself_at_once():
    count = "Reset the count when it reaches 10. Count the products with Sensor 1."
    refused(f"{count} Turn on the lamp when the count is 10.", "on for one scan only")
    plc = Program(f"{count} Turn on the lamp for 2 seconds when the count is 10.")
    for n in range(20):
        assert plc.run(0.2, SENSOR_1=True) == ({"INDICATOR_LAMP"} if n in (9, 19) else set())
        plc.run(3, SENSOR_1=False)


# ── On and off, start and stop ──

@pytest.mark.parametrize("text", ["Pump on with Start, pump off with Stop.", "The motor on Start, off on Stop.",
                                  "Motor 1 on, Motor 2 off when Start is pressed."])
def test_on_and_off_in_one_sentence_without_a_verb(text):
    refused(text)


@pytest.mark.parametrize("words", ["Seal in the motor when Start is pressed and stop it when Stop is pressed.",
                                   "Seal the motor in when Start is pressed. Stop the motor when Stop is pressed."])
def test_seal_in_is_an_order(words):
    assert valid(words) == {"MOTOR": "(START_BUTTON OR MOTOR) AND NOT STOP_BUTTON"}


@pytest.mark.parametrize("verb, logic", [("starts", "SENSOR_1 OR SENSOR_2"), ("stops", "(START_BUTTON OR FAN) AND NOT (SENSOR_1 OR SENSOR_2)"),
                                         ("turns off", "(START_BUTTON OR FAN) AND NOT (SENSOR_1 OR SENSOR_2)")])
def test_whichever_comes_first(verb, logic):
    start = "" if verb == "starts" else " Start starts the fan."
    assert valid(f"Whichever of Sensor 1 or Sensor 2 comes on first {verb} the fan.{start}") == {"FAN": logic}


def test_a_command_without_a_condition_does_not_hide_the_one_with():
    refused("Turn on the heater. Turn on the heater when Sensor 1 is active.", "which would then do nothing")


def test_an_alarm_that_nothing_turns_on():
    text = "If the guard door opens, stop the motor and {}keep {} on until Reset is pressed. Start starts the motor."
    result = process_text(text.format("", "the alarm"))
    assert set(result["ir_validation"]["withheld"]) == {"ALARM"} and "nothing turns it on" in told(result)
    assert valid(text.format("turn on the alarm and ", "it"))["ALARM"] == "(NOT SAFETY_DOOR OR ALARM) AND NOT RESET_BUTTON"


# ── A motor that trips, and an interlock ──

def test_a_motor_that_trips_is_not_a_motor_that_runs():
    result = process_text(f"If Motor 1 trips, stop Motor 2 as well. {BOTH_RUN}")
    assert "MOTOR_2" in result["ir_validation"]["withheld"] and "'motor 1 trips' does not say which signal reports it" in told(result)


def test_the_overload_of_a_motor():
    plc = Program("If the overload of Motor 1 trips, stop Motor 1. Start starts Motor 1 and Motor 2. Stop stops both motors.")
    assert plc.press("START_BUTTON") == {"MOTOR_1", "MOTOR_2"}
    assert plc.run(1, OVERLOAD_RELAY=True) == {"MOTOR_2"}


def test_interlock_as_an_order_is_no_input():
    each = "Start Motor 1 when Sensor 1 is active. Start Motor 2 when Sensor 2 is active."
    refused(f"Interlock Motor 1 and Motor 2. {each}", "does not say which one must wait for the other")
    said = "Motor 1 must not run while Motor 2 is running. Motor 2 must not run while Motor 1 is running."
    plc = Program(f"{said} {each}")
    assert plc.run(1, SENSOR_1=True) == {"MOTOR_1"} and plc.run(1, SENSOR_1=True, SENSOR_2=True) == {"MOTOR_1"}
    assert valid("Start Motor 1 when Sensor 1 is active and the interlock is closed.") == {"MOTOR_1": "SENSOR_1 AND SAFETY_INTERLOCK"}


# ── Words that decide something ──

@pytest.mark.parametrize("text, word", [
    ("Run Pump 1 and Pump 2 alternately when Start is pressed.", "'alternately'"),
    ("Start Motor 1 and Motor 2 one after the other when Start is pressed.", "'after the other'"),
    ("Start all motors except Motor 2 when Start is pressed. Stop stops Motor 1, Motor 2 and Motor 3.", "'except'"),
    ("When Sensor 1 is active, start the slowly motor.", "'slowly'"),
    ("When Sensor 1 is active, start the pump instead.", "'instead'"),
    ("Start the motor about 5 seconds after Sensor 1 turns on.", "'about'"),
    ("Stop the pump when Sensor 1 is active the third time only.", ""),
    ("Turn off the lamp blorp Reset is pressed.", "'blorp'"),
    ("Start the left pump min 15 s when Sensor 1 is active.", "'15 s'"),
    ("Press Start to run the conveyor. When Sensor 1 detects a missing part, stop the conveyor.", "'missing'"),
    ("Turn on the red light when Start is pressed, then turn it off and turn on the green light.", "'off'"),
])
def test_a_word_that_changes_the_meaning_is_not_dropped(text, word):
    refused(text, word)


@pytest.mark.parametrize("text, logic", [
    ("Start the pump when Sensor 1 is active. Alternatively, start the pump when Sensor 2 is active.", {"PUMP": "SENSOR_1 OR SENSOR_2"}),
    ("Start the pump when Sensor 1 differs from Sensor 2.", {"PUMP": "SENSOR_1 <> SENSOR_2"}),
    ("Start the pump momentarily while Start is pressed.", {"PUMP": "START_BUTTON"}),
    ("Cut off the pump when Sensor 1 is active. Start the pump when Start is pressed.", {"PUMP": "(START_BUTTON OR PUMP) AND NOT SENSOR_1"}),
    ("The conveyor stops if a jam is detected by Sensor 2. Start starts the conveyor.", {"CONVEYOR": "(START_BUTTON OR CONVEYOR) AND NOT SENSOR_2"}),
    ("When Start is pressed, the conveyor should begin moving.", {"CONVEYOR": "START_BUTTON"}),
    ("When the tank inlet pressure sensor is on, open the tank inlet valve. When the tank outlet pressure sensor is on, open the tank outlet valve.",
     {"TANK_INLET_VALVE": "TANK_INLET_PRESSURE_SENSOR", "TANK_OUTLET_VALVE": "TANK_OUTLET_PRESSURE_SENSOR"}),
])
def test_words_that_are_clear_are_accepted(text, logic):
    assert valid(text) == logic


@pytest.mark.parametrize("amount", ["a batch of 10 products has", "a quantity of 10 products has", "10 products have"])
def test_an_amount(amount):
    assert valid(f"Once {amount} been detected by Sensor 1, turn on the lamp. Reset clears the count.") == {
        "INDICATOR_LAMP": "10 counts of (SENSOR_1), reset by RESET_BUTTON"}


@pytest.mark.parametrize("joint", ["Afterwards, start Motor 2 after 5 seconds.", "After an additional 5 seconds, start Motor 2.",
                                   "Subsequently, wait 5 seconds and start Motor 2.", "After a further 5 seconds, start Motor 2."])
def test_words_for_the_next_step(joint):
    plc = Program(f"Press Start to run Motor 1. {joint} Press Stop to stop everything.")
    assert plc.press("START_BUTTON") == {"MOTOR_1"} and plc.run(5.5) == {"MOTOR_1", "MOTOR_2"} and plc.press("STOP_BUTTON") == set()


def test_a_light_that_was_on_for_a_time_is_off_after_it():
    plc = Program("When Start is pressed, turn on the red light for 5 seconds, then turn it off and turn on the green light.")
    assert plc.press("START_BUTTON") == {"RED_LIGHT"} and plc.run(4.5) == {"RED_LIGHT"} and plc.run(1) == {"GREEN_LIGHT"}


def test_no_word_is_both_free_and_important():
    assert not [w for w in _JOINING + _READ_FOR_THE_SENTENCE if MUST_BE_USED.fullmatch(w)]


# ── A press alone in a sentence ──

@pytest.mark.parametrize("press", ["Press Start again for the next bottle.", "Press Start again for each bottle.", "Press Start again."])
@pytest.mark.parametrize("next_one", ["Turn on the lamp.", "Turn on the lamp after 5 seconds.", "After that, turn on the lamp."])
def test_a_repeated_press_is_not_the_condition_of_the_next_sentence(press, next_one):
    result = process_text(f"Press Start to run the conveyor. Stop the conveyor when Sensor 1 detects a bottle. {press} {next_one}")
    assert result["ir_validation"]["status"] == "incomplete" and f'Could not interpret: "{press[:-1].lower()}"' in told(result)
    assert not [e["text"] for e in result["logic"] if e["target"] != "CONVEYOR" and "START_BUTTON" in e["text"]]


@pytest.mark.parametrize("count", ["After 12 bottles, turn on the lamp.", "When the count reaches 12, turn on the lamp."])
def test_a_press_before_a_count_is_not_a_second_condition(count):
    """It gave a lamp that was only on while Start was pressed after the twelfth bottle."""
    result = process_text(f"Press Start. Count the bottles with Sensor 1. {count}")
    assert result["ir_validation"]["status"] == "incomplete" and 'Could not interpret: "press start"' in told(result)
    assert not [e["text"] for e in result["logic"] if "START_BUTTON" in e["text"]]


def test_a_press_before_a_command_is_its_condition():
    assert valid("Press Start. Run the motor.") == {"MOTOR": "START_BUTTON"}
    plc = Program("Press Start. After 5 seconds, turn on the lamp.")
    assert plc.press("START_BUTTON") == set() and plc.run(5) == {"INDICATOR_LAMP"}


# ── What happens at a sensor ──

@pytest.mark.parametrize("words", [
    "When the bottle leaves Sensor 1", "When a box has left Sensor 1", "When the box has not left Sensor 1", "When the box exits Sensor 1",
    "After the box departs Sensor 1", "When the box ignores Sensor 1", "When the bottle leaves the bottle sensor",
    "When the box leaves Sensor 1 and Sensor 2 is active", "When the box leaves Sensor 1 or Sensor 2", "When Sensor 1 misses the box", "When Sensor 1 fails"])
def test_a_verb_that_is_not_known_is_no_detection(words):
    """Each of them was taken for the sensor being on, and that is the opposite for most of them."""
    text = f"{words}, start the conveyor."
    refused(text)
    assert re.search(r"'leaves'|'left'|'exits'|'departs'|'ignores'|'not' means|state in 'sensor 1 (?:misses|fails)'", told(process_text(text)))


@pytest.mark.parametrize("verb", ["enters", "reaches", "arrives at", "touches", "blocks", "passes", "activates"])
def test_what_comes_to_a_sensor_is_detected(verb):
    assert valid(f"When the box {verb} Sensor 1, start the conveyor.") == {"CONVEYOR": "SENSOR_1"}


@pytest.mark.parametrize("state, logic", [("is free", "NOT SENSOR_1"), ("becomes free", "NOT SENSOR_1"), ("is uncovered", "NOT SENSOR_1"),
                                          ("does not come on", "NOT SENSOR_1"), ("comes on", "SENSOR_1")])
def test_a_sensor_that_is_free_or_does_not_come_on_is_off(state, logic):
    assert valid(f"If Sensor 1 {state}, turn on the lamp.") == {"INDICATOR_LAMP": logic}


@pytest.mark.parametrize("text", ["Press Start to run Motor 1. Leave it running until Stop is pressed.",
                                  "When Start is pressed, Motor 1 comes on and remains on until Stop is pressed."])
def test_leave_it_on_and_come_on_are_still_orders(text):
    assert valid(text) == {"MOTOR_1": "(START_BUTTON OR MOTOR_1) AND NOT STOP_BUTTON"}
