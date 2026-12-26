"""A count that something waits for can be reached. If nothing brings the next product to the sensor, the user is told instead.

Every program runs scan by scan in front of a simulated line: the conveyor brings a bottle to the sensor with every two seconds that it
runs. All of this is a simulation, no PLC is involved.
"""

import pytest

from ladder_reader import Program
from plc import ir_validator
from test_incomplete import refused, told, valid
from plc.pipeline import process_text

STEP, GAP, SEEN = 0.1, 2.0, 0.6  # one scan; the running time from bottle to bottle; for how long of it the sensor sees one


def finishes(text: str, seconds: float = 45, taken_away: bool = False, start_again: bool = False, sensor: str = "SENSOR_1",
             brings: tuple[str, ...] = ("CONVEYOR",), goal: str = "INDICATOR_LAMP", **signals) -> bool:
    """Whether the count is reached. `taken_away`: somebody takes every bottle that has waited at the sensor for a second. `start_again`:
    Start is pressed every four seconds, not only once. Other signals are on when their function of the time says so."""
    program = Program(text)
    way = waited = 0.0
    on: set[str] = set()
    for scan in range(round(seconds / STEP)):
        time, runs = scan * STEP, bool(on & set(brings))
        way += STEP if runs else 0
        there = way % GAP >= GAP - SEEN
        waited = waited + STEP if there and not runs else 0
        if taken_away and waited > 1:
            way, there = (way // GAP + 1) * GAP, False
        pressed = (time % 4 if start_again else time) < 0.4
        on = program.scan(STEP, **{sensor: there, "START_BUTTON": pressed, **{name: when(time) for name, when in signals.items()}})[1]
        if goal in on:
            return True
    return False


def not_drawn(text: str, *words: str, output: str = "INDICATOR_LAMP") -> dict:
    """Neither the output nor the lamp has a rung, the program is incomplete, and all these words are in the messages."""
    result = process_text(text)
    assert result["ir_validation"]["status"] == "incomplete", [e["text"] for e in result["logic"]]
    assert {output, "INDICATOR_LAMP"} <= set(result["ir_validation"]["withheld"]) and not {output, "INDICATOR_LAMP"} & {e["target"] for e in result["logic"]}
    assert all(w in told(result) for w in words), told(result)
    return result


def without_the_check(monkeypatch) -> None:
    monkeypatch.setattr(ir_validator, "check_counts", lambda *_: None)


# ── The next product never comes ──

NEVER = {
    "the example": (
        "When Start is pressed, run the conveyor. Count each bottle detected by the bottle sensor. When the bottle sensor detects a bottle, stop the "
        "conveyor. After 12 bottles, turn on the lamp. Press Stop to stop everything. Reset clears the count.",
        ["SENSOR stops CONVEYOR", "never reaches 12"], {"sensor": "SENSOR"}),
    "in another order": (
        "Count the boxes with Sensor 1. After 3 boxes, turn on the lamp. Press Start to run the conveyor. Stop the conveyor when Sensor 1 is active.",
        ["SENSOR_1 stops CONVEYOR", "never reaches 3"], {}),
    "with a pulse": (
        "When Start is pressed, run the conveyor. When Sensor 1 detects a bottle, stop the conveyor and open the fill valve for 2 seconds. Count each "
        "bottle detected by Sensor 1. After 3 bottles, turn on the lamp.", ["SENSOR_1 stops CONVEYOR", "never reaches 3"], {}),
    "with a step": (
        "Press Start to run the conveyor. When Sensor 1 detects a box, stop the conveyor and start the pump. After 2 seconds, stop the pump. Count the "
        "boxes with Sensor 1. After 3 boxes, turn on the lamp.", ["SENSOR_1 stops CONVEYOR", "never reaches 3"], {}),
    "with a step and Stop": (
        "When Start is pressed, run the conveyor. When Sensor 1 detects a bottle, stop the conveyor and open the valve. After 2 seconds, close the valve. "
        "Press Stop to stop everything. Count the bottles with Sensor 1. After 3 bottles, turn on the lamp.",
        ["SENSOR_1 stops CONVEYOR", "never reaches 3"], {}),
    "counting down": (
        "Press Start to run the conveyor. Stop the conveyor when Sensor 1 is active. Count down from 3 with Sensor 1. When the count reaches zero, turn on "
        "the lamp.", ["SENSOR_1 stops CONVEYOR", "never reaches 3"], {}),
    "a motor": (
        "Press Start to run Motor 1. Stop Motor 1 when Sensor 1 is active. Count the parts detected by Sensor 1. After 3 parts, turn on the lamp.",
        ["SENSOR_1 stops MOTOR_1", "never reaches 3"], {"brings": ("MOTOR_1",)}),
    "everything stops": (
        "Press Start to run the conveyor. When Sensor 1 detects a bottle, stop everything. Count the bottles with Sensor 1. After 3 bottles, turn on the "
        "lamp.", ["SENSOR_1 stops CONVEYOR"], {}),
    "a condition for running": (
        "Press Start to run the conveyor and keep it running. The conveyor must not run while Sensor 1 is active. Count the bottles with Sensor 1. After 3 "
        "bottles, turn on the lamp.", ["SENSOR_1 stops CONVEYOR"], {}),
    "through another output": (
        "Press Start to run Motor 1. When Motor 1 is running, run the conveyor. When Sensor 1 detects a bottle, stop Motor 1. Count the bottles with "
        "Sensor 1. After 3 bottles, turn on the lamp.", ["CONVEYOR", "never reaches 3"], {}),
    "another motor does not help": (
        "Press Start to run Motor 1 and the conveyor. When Sensor 1 detects a bottle, stop the conveyor. Count the bottles with Sensor 1. After 3 bottles, "
        "turn on the lamp.", ["SENSOR_1 stops CONVEYOR"], {}),
    "the restart waits for the count": (
        "Press Start to run the conveyor and keep it running. When Sensor 1 detects a bottle, stop the conveyor. Count the bottles with Sensor 1. After 3 "
        "bottles, start the conveyor and turn on the lamp.", ["SENSOR_1 stops CONVEYOR", "never reaches 3"], {}),
    "a smaller count stops it": (
        "Press Start to run the conveyor. Count the bottles with Sensor 1. After 2 bottles, stop the conveyor. After 4 bottles, turn on the lamp.",
        ["CONVEYOR stops at a count of 2", "never reaches 4"], {}),
    "it stands still while they are counted": (
        "When Start is pressed, run the conveyor. After 2 bottles are detected by Sensor 1, stop the conveyor and start the pump. After another 3 bottles, stop "
        "the pump. Then turn on the lamp. Press Stop to stop everything.", ["CONVEYOR stands still while the bottles are counted", "never reaches 3"], {}),
    "the sensor blocks the button": (
        "Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor. When Button 2 is pressed, run the conveyor again. Count the "
        "bottles with Sensor 1. After 3 bottles, turn on the lamp.",
        ["keeps it off while the bottle is there", "PUSH_BUTTON_2 cannot", "On the rising edge of"], {"PUSH_BUTTON_2": lambda t: t % 3 < 0.4}),
    "the sensor blocks the new start": (
        "Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor. It must not restart until Start is pressed again. Count the "
        "bottles with Sensor 1. After 3 bottles, turn on the lamp.", ["keeps it off while the bottle is there", "START_BUTTON cannot"], {}),
}


@pytest.mark.parametrize("name", NEVER)
def test_a_count_that_can_never_finish_is_refused(name, monkeypatch):
    text, words, plant = NEVER[name]
    not_drawn(text, *words, output=plant.get("brings", ["CONVEYOR"])[0])
    without_the_check(monkeypatch)  # the ladder that was drawn before
    assert process_text(text)["ir_validation"]["status"] == "valid"
    assert not finishes(text, **plant)
    assert not finishes(text, start_again=True, **plant)
    assert "PUSH_BUTTON_2" in plant or not finishes(text, taken_away=True, **plant)


@pytest.mark.parametrize("stop", ["On the rising edge of Sensor 1, stop the conveyor.", "The conveyor stops 1 second after Sensor 1 detects a bottle."])
def test_it_is_asked_whether_start_is_pressed_for_every_bottle(stop, monkeypatch):
    line = f"Press Start to run the conveyor. {stop} Count the bottles with Sensor 1. After 3 bottles, turn on the lamp."
    not_drawn(line, "SENSOR_1 stops CONVEYOR", "nothing starts it again by itself")
    by_hand = line.replace(stop, f"{stop} It must not restart until Start is pressed again.")
    valid(by_hand)
    assert finishes(by_hand, start_again=True) and not finishes(by_hand)
    without_the_check(monkeypatch)
    assert not finishes(line)


# ── Something brings the next product ──

FINISHES = {
    "it runs on": (
        "Press Start to run the conveyor. Count the bottles with Sensor 1. After 12 bottles, stop the conveyor and turn on the lamp. Reset clears the "
        "count.", {}),
    "it runs on after a pause": (
        "Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor. After 2 seconds, run the conveyor again. Repeat the cycle until "
        "Stop is pressed. Count the bottles with Sensor 1. After 3 bottles, turn on the lamp.", {}),
    "it runs on after a step": (
        "Press Start to run the conveyor. When Sensor 1 detects a box, stop the conveyor and start the pump. After 2 seconds, stop the pump and run the "
        "conveyor again. Repeat the cycle until Stop is pressed. Count the boxes with Sensor 1. After 3 boxes, turn on the lamp.", {}),
    "a bottle is taken away": (
        "Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor. When Sensor 1 is not active, run the conveyor again. Count the "
        "bottles with Sensor 1. After 3 bottles, turn on the lamp.", {"taken_away": True}),
    "it runs while the place is free": (
        "Run the conveyor while Sensor 1 is not active. Count the boxes with Sensor 1. After 3 boxes, turn on the lamp.", {"taken_away": True}),
    "a switch keeps it running": (
        "Run the conveyor while the selector switch is on. When Sensor 1 detects a box, stop the conveyor. Count the boxes with Sensor 1. After 3 boxes, turn "
        "on the lamp.", {"taken_away": True, "SELECTOR_SWITCH": lambda t: True}),
    "a sensor starts it": (
        "Start the conveyor when Sensor 2 is active. Stop the conveyor when Sensor 1 is active. Count the boxes with Sensor 1. After 3 boxes, turn on the "
        "lamp.", {"taken_away": True, "SENSOR_2": lambda t: t % 3 < 2.5}),
    "the button is held": (
        "Run the conveyor while Button 1 is pressed. When Sensor 1 detects a bottle, stop the conveyor. Count the bottles with Sensor 1. After 3 bottles, turn "
        "on the lamp.", {"taken_away": True, "PUSH_BUTTON_1": lambda t: True}),
    "another sensor stops it": (
        "Press Start to run the conveyor. When Sensor 2 is active, stop the conveyor. Count the boxes with Sensor 1. After 3 boxes, turn on the lamp.", {}),
    "it only stops at a jam": (
        "Press Start to run the conveyor. Count the boxes with Sensor 1. If Sensor 1 stays active for 5 seconds, stop the conveyor and turn on the alarm. After "
        "3 boxes, turn on the lamp.", {}),
    "a button lets it go": (
        "Press Start to run the conveyor. On the rising edge of Sensor 1, stop the conveyor. When Button 2 is pressed, run the conveyor again. Count the "
        "bottles with Sensor 1. After 3 bottles, turn on the lamp.", {"PUSH_BUTTON_2": lambda t: t % 3 < 0.4}),
    "it runs for some time": (
        "Press Start to run the conveyor for 10 seconds. Count the bottles with Sensor 1. After 3 bottles, turn on the lamp.", {}),
    "the next motor brings them": (
        "When Start is pressed, run Motor 1. After 2 parts are detected by Sensor 1, stop Motor 1 and start Motor 2. After another 3 parts, stop Motor 2. Then "
        "start the pump. Press Stop to stop everything.", {"brings": ("MOTOR_1", "MOTOR_2"), "goal": "PUMP"}),
}


@pytest.mark.parametrize("name", FINISHES)
def test_a_count_that_can_finish_does(name):
    text, plant = FINISHES[name]
    valid(text)
    assert finishes(text, **plant)


def test_no_product_has_to_be_brought_for_a_fault_a_door_or_a_button():
    for text in ("Press Start to run the motor. If the overload trips, stop the motor. Count the overload trips. After 3 trips, turn on the alarm.",
                 "Press Start to run the conveyor. Press Stop to stop the conveyor. After Stop is pressed 3 times, turn on the lamp.",
                 "Press Start to run the conveyor. When the level sensor is active, stop the conveyor. After the level sensor has been activated 3 times, turn on "
                 "the alarm."):
        valid(text)


def test_a_motor_may_wait_for_a_new_press_if_no_product_is_counted():
    """'After Sensor 1 has been activated 3 times': that need not be a part which the motor brings."""
    result = process_text("Press Start to run Motor 1. Stop Motor 1 when Sensor 1 is active. After Sensor 1 has been activated 3 times, turn on the alarm.")
    assert result["ir_validation"]["status"] == "valid"
    assert "has to be given again each time" in told(result)


def test_another_conveyor_may_bring_the_boxes():
    result = process_text("Press Start to run Conveyor 1 and Conveyor 2. When Sensor 1 detects a box, stop Conveyor 1. Count the boxes with Sensor 1. "
                          "After 10 boxes, turn on the lamp.")
    assert result["ir_validation"]["status"] == "valid"
    assert "only if CONVEYOR_2 brings" in told(result)


# ── The suggestions work ──

@pytest.mark.parametrize("line, plant", [
    ("Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the conveyor.{} Count the bottles with Sensor 1. After 3 bottles, turn on the "
     "lamp.", {}),
    ("Press Start to run Motor 1. When Sensor 1 detects a part, stop Motor 1.{} Count the parts with Sensor 1. After 3 parts, turn on the lamp.",
     {"brings": ("MOTOR_1",)}),
    ("Press Start to run the conveyor. When the limit switch is reached, stop the conveyor.{} Count the boxes with the limit switch. After 3 boxes, turn on "
     "the lamp.", {"sensor": "LIMIT_SWITCH"}),
    ("When Start is pressed, run the conveyor. When the bottle sensor detects a bottle, stop the conveyor and open the fill valve for 2 seconds.{} Count each "
     "bottle detected by the bottle sensor. After 3 bottles, turn on the batch complete light.", {"sensor": "SENSOR"}),
    ("Press Start to run the conveyor. When Sensor 1 detects a box, stop the conveyor and start the pump. After 2 seconds, stop the pump.{} Count the boxes "
     "with Sensor 1. After 3 boxes, turn on the lamp.", {}),
])
def test_what_is_suggested_is_understood_and_the_count_finishes(line, plant):
    result = not_drawn(line.format(""), "nothing starts it again by itself", output=plant.get("brings", ["CONVEYOR"])[0])
    suggestion = next(i["suggestion"] for i in result["program"]["issues"] if "nothing starts it again by itself" in i["message"])
    answers = [a for a in suggestion.split("'")[1::2]]
    assert answers
    for answer in answers:
        valid(line.format(" " + answer))
        assert finishes(line.format(" " + answer), taken_away="not active" in answer, **plant)


# ── The count is set back too early ──

@pytest.mark.parametrize("text, words", [
    ("Press Start to run the conveyor. Press Stop to stop the conveyor. Count the bottles with Sensor 1. Reset the count when Sensor 1 is active. After 3 "
     "bottles, turn on the lamp.", "goes back to zero at every bottle"),
    ("Press Start to run the conveyor. Press Stop to stop the conveyor. Count the bottles with Sensor 1. Reset the count when Sensor 1 is not active. After "
     "3 bottles, turn on the lamp.", "goes back to zero between two bottles"),
    ("Press Start to run the conveyor. Press Stop to stop the conveyor. Count the bottles with Sensor 1. Reset the count when the conveyor starts. After 3 "
     "bottles, turn on the lamp.", "is held at zero while CONVEYOR runs"),
    ("Press Start to run the conveyor. Count the bottles with Sensor 1. Reset the count when Start is pressed. After 3 bottles, turn on the lamp.",
     "is held at zero while CONVEYOR runs"),
    ("Press Start to run the conveyor. Count the bottles with Sensor 1. After 3 bottles, turn on the lamp and stop the conveyor. Reset the count when the lamp "
     "turns off.", "is held at zero all the time"),
    ("Press Start to run the conveyor. When Sensor 1 is active, stop the conveyor. When Sensor 1 is inactive, start the conveyor. "
     "Count the boxes with Sensor 1. Reset the count when the conveyor stops. After 3 boxes, turn on the lamp.", "goes back to zero at every box, because SENSOR_1 stops CONVEYOR"),
])
def test_a_count_that_is_set_back_too_early_is_refused(text, words, monkeypatch):
    result = process_text(text)
    assert result["ir_validation"]["status"] == "incomplete" and "INDICATOR_LAMP" in result["ir_validation"]["withheld"]
    assert words in told(result) and "Reset the count when Reset is pressed" in told(result)
    without_the_check(monkeypatch)
    assert process_text(text)["ir_validation"]["status"] == "valid"
    assert not any(finishes(text, taken_away=t, start_again=s) for t in (False, True) for s in (False, True))


def test_a_button_can_be_set_back_too_early_as_well():
    refused("Count the presses of Button 1. Reset the count when Button 1 is released. After 5 presses, turn on the lamp.", "goes back to zero between")
    valid("Count the presses of Button 1. Reset the count when Button 2 is pressed. After 5 presses, turn on the lamp.")


@pytest.mark.parametrize("reset", ["Reset the count when Reset is pressed.", "Reset the count when the conveyor stops.", "Reset the count when Start is pressed.",
                                   "Reset the count when Sensor 2 is active."])
def test_a_reset_at_another_moment_is_fine(reset):
    text = ("Press Start to run the conveyor. Press Stop to stop the conveyor. Count the bottles with Sensor 1. After 3 bottles, turn on the lamp. " + reset)
    valid(text)
    assert finishes(text)


# ── Nothing is counted at all ──

@pytest.mark.parametrize("line", [
    "Run the conveyor while Sensor 1 is not active. Count the boxes with Sensor 1{}. After 3 boxes, turn on the lamp.",
    "Press Start to run the conveyor. When Sensor 1 detects a box, stop the conveyor. After 2 seconds, run the conveyor again. Repeat the cycle until Stop is "
    "pressed. Count the boxes with Sensor 1{}. After 3 boxes, turn on the lamp.",
])
def test_a_box_is_not_counted_while_the_conveyor_runs_if_the_box_stops_it(line, monkeypatch):
    said = line.format(" while the conveyor is running")
    result = process_text(said)
    assert result["ir_validation"]["status"] == "incomplete" and "INDICATOR_LAMP" in result["ir_validation"]["withheld"]
    assert "never counted while CONVEYOR is on" in told(result)
    valid(line.format(""))
    assert finishes(line.format(""), taken_away=True)
    without_the_check(monkeypatch)
    assert not finishes(said, taken_away=True)


def test_a_box_is_counted_while_the_conveyor_runs_if_it_runs_on():
    text = ("Press Start to run the conveyor. Press Stop to stop the conveyor. Count the boxes with Sensor 1 while the conveyor is running. After 3 boxes, turn "
            "on the lamp.")
    valid(text)
    assert finishes(text)


# ── The count is cleared by what it switches on ──

TEN = "Count the products with Sensor 1. After 10 products, "


def ten_products(plc: Program) -> list[set[str]]:
    """What is on after every single scan until the tenth product has gone."""
    return [plc.scan(STEP, SENSOR_1=n % 4 < 2)[1] for n in range(40)]


@pytest.mark.parametrize("then", [
    "turn on the lamp. Reset the count when the lamp turns on.", "turn on the lamp. When the lamp turns on, reset the counter.",
    "turn on the lamp until Reset is pressed. Reset the count when the lamp is on.", "turn on the lamp and start Motor 1. Reset the count when the lamp is on.",
    "turn on the lamp and reset the count."])
def test_a_lamp_that_clears_its_own_count_is_refused(then, monkeypatch):
    refused(TEN + then, "in the moment it reaches 10, so INDICATOR_LAMP would be on for one scan only")
    without_the_check(monkeypatch)
    assert sum("INDICATOR_LAMP" in on for on in ten_products(Program(TEN + then))) == 1


def test_what_is_held_may_clear_its_own_count():
    plc = Program(TEN + "turn on the lamp and keep it on until Reset is pressed. Reset the count when the lamp turns on.")
    assert ten_products(plc) and plc.run() == {"INDICATOR_LAMP"} and plc.press("RESET_BUTTON") == set()
    assert ten_products(plc) and plc.run() == {"INDICATOR_LAMP"}
    for clear in ("Reset the count when it reaches 10.", "Reset the count when the pump starts."):
        plc = Program(f"{TEN}run the pump for 5 seconds. Then run the fan for 5 seconds. {clear}")
        for _ in range(3):
            assert ten_products(plc) and plc.run() == {"PUMP"} and plc.run(5.2) == {"FAN"} and plc.run(5) == set()


@pytest.mark.parametrize("clear", ["Reset the count when the pump stops.", "Then reset the count."])
def test_a_count_that_is_held_at_zero_from_the_beginning_is_refused(clear, monkeypatch):
    refused(f"{TEN}run the pump for 5 seconds. {clear}", "its count is held at zero all the time, so it never reaches 10")
    without_the_check(monkeypatch)
    assert not any("PUMP" in on for on in ten_products(Program(f"{TEN}run the pump for 5 seconds. {clear}")))
