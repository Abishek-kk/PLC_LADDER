"""A light that is told to flash really flashes. If nothing says how, it is asked for, and no light is switched on instead."""

import pytest

from plc.boolean_engine import add_flashing, build_equations
from plc.boolean_validator import check_flashing
from plc.pipeline import process_text
from plc.program_ir import ProgramIR
from ladder_reader import Program
from test_ir import messages

STYLES = ["SEAL_IN", "SET_RESET"]


def ladder(text: str) -> dict[str, str]:
    result = process_text(text)
    assert result["ir_validation"]["status"] == "valid", messages(result, "error")
    return {e["target"]: e["text"].split(" = ", 1)[1] for e in result["logic"]}


def refused(text: str) -> str:
    """What the user is told about a program that has no rung for any of its lights."""
    result = process_text(text)
    assert result["ir_validation"]["status"] == "incomplete"
    assert not [e for e in result["logic"] if "LIGHT" in e["target"] or "LAMP" in e["target"]]
    return "\n".join(f"{i['message']} {i['suggestion']}" for i in result["program"]["issues"])


def times(text: str, light: str = "INDICATOR_LAMP") -> tuple[float, float]:
    """How long the light is on and off in each flash."""
    result = process_text(text)
    assert result["ir_validation"]["status"] == "valid", messages(result, "error")
    preset = {t["id"]: t["preset"] for t in result["timers_counters"]}
    return preset[f"{light}_ON"], preset[f"{light}_OFF"]


# ── It flashes ──

@pytest.mark.parametrize("latching", STYLES)
def test_the_light_goes_on_and_off_until_it_is_stopped(latching):
    program = Program("When Start is pressed, flash the lamp, 1 second on and 2 seconds off. When Stop is pressed, stop flashing the lamp.", latching)
    program.press("START_BUTTON")
    seen = program.play(10, STOP_BUTTON=[(6.5, 6.7)])
    assert seen.is_like(0.1, INDICATOR_LAMP=[(0, 1), (3, 4), (6, 6.5)])


@pytest.mark.parametrize("latching", STYLES)
def test_every_flashing_begins_with_a_whole_flash(latching):
    program = Program("Flash the red light 1 second on, 1 second off while Sensor 1 is active. Turn on the green light when Sensor 2 is active.", latching)
    seen = program.play(12, SENSOR_1=[(1, 4.5), (6, 6.4), (7, 9.5)], SENSOR_2=[(2, 5)])
    assert seen.is_like(0.1, RED_LIGHT=[(1, 2), (3, 4), (6, 6.4), (7, 8), (9, 9.5)], GREEN_LIGHT=[(2, 5)])


@pytest.mark.parametrize("latching", STYLES)
def test_flashing_as_a_step_of_a_sequence(latching):
    program = Program("When Start is pressed, flash the lamp for 6 seconds, 1 second on and 1 second off. Then start the motor. "
                      "Press Stop to stop everything.", latching)
    seen = program.play(12, START_BUTTON=[(1, 1.2)], STOP_BUTTON=[(10, 10.2)])
    assert seen.is_like(0.2, INDICATOR_LAMP=[(1, 2), (3, 4), (5, 6)], MOTOR=[(7, 10)])


def test_two_lights_flash_on_their_own():
    program = Program("Flash the red light 1 second on and 1 second off when Sensor 1 is active. "
                      "Flash the yellow light 2 seconds on and 1 second off when Sensor 2 is active.")
    seen = program.play(7, SENSOR_1=[(0.5, 4)], SENSOR_2=[(1, 6.5)])
    assert seen.is_like(0.1, RED_LIGHT=[(0.5, 1.5), (2.5, 3.5)], YELLOW_LIGHT=[(1, 3), (4, 6)])


def test_what_depends_on_a_flashing_light_waits_for_the_flashing():
    text = "Flash the red light 1 second on and 1 second off while Sensor 1 is active. Run the fan while the red light is flashing."
    program = Program(text)
    seen = program.play(7, SENSOR_1=[(1, 6)])
    assert seen.is_like(0.1, INDICATOR_LAMP=[(1, 2), (3, 4), (5, 6)], FAN=[(1, 6)])
    assert "FAN waits for the flashing of INDICATOR_LAMP as a whole, not for a single flash." in messages(process_text(text), "warning")


# ── Wordings ──

@pytest.mark.parametrize("command", [
    "Flash the lamp, 1 second on and 2 seconds off, when Sensor 1 is active.",
    "Flash the lamp 1 second on, 2 seconds off when Sensor 1 is active.",
    "Flash the lamp for 1 second on and 2 seconds off when Sensor 1 is active.",
    "Flash the lamp (1 s on, 2 s off) when Sensor 1 is active.",
    "Flash the lamp on for 1 second and off for 2 seconds when Sensor 1 is active.",
    "When Sensor 1 is active, flash the lamp with 1 second on and 2 seconds off.",
    "When Sensor 1 is active, blink the lamp, 2 seconds off and 1 second on.",
    "When Sensor 1 is active, the lamp flashes 1 second on and 2 seconds off.",
    "When Sensor 1 is active, the lamp should flash, 1 second on and 2 seconds off.",
    "When Sensor 1 is active, the lamp must start flashing with 1 second on and 2 seconds off.",
    "When Sensor 1 is active, start flashing the lamp, 1 second on and 2 seconds off.",
    "When Sensor 1 is active, make the lamp blink, 1 second on and 2 seconds off.",
    "When Sensor 1 is active, turn on the flashing lamp, 1 second on and 2 seconds off.",
    "When Sensor 1 is active, turn on a flashing lamp with 1 second on and 2 seconds off.",
    "Keep the lamp flashing, 1 second on and 2 seconds off, while Sensor 1 is active.",
])
def test_ways_to_say_it(command):
    assert times(command) == (1, 2)
    seen = Program(command).play(9, SENSOR_1=[(1, 6)])
    assert seen.is_like(0.1, INDICATOR_LAMP=[(1, 2), (4, 5)])


@pytest.mark.parametrize("rate, expected", [
    ("once per second", (0.5, 0.5)),
    ("twice a second", (0.25, 0.25)),
    ("2 times per second", (0.25, 0.25)),
    ("at 2 Hz", (0.25, 0.25)),
    ("once every 4 seconds", (2, 2)),
    ("30 times per minute", (1, 1)),
])
def test_a_frequency_is_read_as_half_on_and_half_off_and_the_user_is_told(rate, expected):
    text = f"Flash the lamp {rate} while Sensor 1 is active."
    assert times(text) == expected
    assert f"was read as {expected[0]:g} s on and {expected[1]:g} s off." in messages(process_text(text), "warning")


def test_the_same_time_for_on_and_off():
    assert times("Flash the lamp 0.5 seconds on and off while Sensor 1 is active.") == (0.5, 0.5)


def test_the_times_are_said_once_for_a_light():
    text = ("Flash the red light, 1 second on and 1 second off, when Sensor 1 is active. Flash the red light when Sensor 2 is active. "
            "Turn on the green light when Sensor 3 is active.")
    assert ladder(text)["RED_LIGHT_FLASH"] == "SENSOR_1 OR SENSOR_2"


def test_a_warning_light_after_a_trip_until_reset():
    text = "If the overload trips, the red light flashes with 0.5 seconds on and 0.5 seconds off until Reset is pressed."
    assert ladder(text)["INDICATOR_LAMP_FLASH"] == "(OVERLOAD_RELAY OR INDICATOR_LAMP_FLASH) AND NOT RESET_BUTTON"


# ── It is asked for ──

@pytest.mark.parametrize("text", [
    "Flash the lamp when Sensor 1 is active.",
    "Blink the lamp when Sensor 1 is active.",
    "Turn on a flashing red light when Sensor 1 is active.",
    "The red light flashes while the motor is running. Press Start to run the motor. Press Stop to stop the motor.",
    "Flash the lamp for 2 seconds when Start is pressed.",
    "When Start is pressed, flash the lamp. When Stop is pressed, stop flashing the lamp.",
    "Turn on the red light and flash the green light when Sensor 1 is active.",
    "Flash the lamp 5 seconds after Sensor 1 is active.",
    "Flash the lamp 1 second on when Sensor 1 is active.",
])
def test_without_times_they_are_asked_for(text):
    assert "Say how long it is on and how long it is off each time" in refused(text)


@pytest.mark.parametrize("text, reason", [
    ("When Sensor 1 is active, blink the lamp every second.", "'every second' does not say how long the light is on"),
    ("Flash the lamp 3 times when Sensor 1 is active.", "the flashes are not counted"),
    ("Flash the lamp slowly when Sensor 1 is active.", "'slowly' does not say how fast"),
    ("Flash the lamp quickly when Sensor 1 is active.", "'quickly' does not say how fast"),
    ("Flash the red and green lights alternately, 1 second on and 1 second off, when Sensor 1 is active.", "'alternately' cannot be built"),
    ("Flash the lamp 0 seconds on and 1 second off when Sensor 1 is active.", "cannot flash with a time of zero"),
    ("Flash the red light 1 second on and 1 second off when Sensor 1 is active. Flash the red light 2 seconds on and 2 seconds off when Sensor 2 is active.",
     "is told to flash in two different ways"),
    ("Turn on the lamp when Sensor 1 is active. Flash the lamp 1 second on and 1 second off when Sensor 2 is active.",
     "One light cannot do both."),
])
def test_what_is_unclear_is_refused(text, reason):
    assert reason in refused(text)


def test_lights_that_take_turns_can_be_given_as_steps():
    """What the user is told to say instead of 'alternately'."""
    program = Program("When Start is pressed, turn on the red light for 1 second, then turn it off and turn on the green light for 1 second. "
                      "Repeat the cycle until Stop is pressed.")
    seen = program.play(6, START_BUTTON=[(1, 1.2)], STOP_BUTTON=[(4.5, 4.7)])
    assert seen.is_like(0.2, RED_LIGHT=[(1, 2), (3, 4)], GREEN_LIGHT=[(2, 3), (4, 4.5)])


@pytest.mark.parametrize("text", ["Flash the alarm when Sensor 1 is active.", "Flash the motor 1 second on and 1 second off when Sensor 1 is active."])
def test_only_a_light_can_flash(text):
    result = process_text(text)
    assert result["ir_validation"]["status"] == "incomplete" and not result["logic"]
    assert "Only a light can flash." in "\n".join(f"{i['message']} {i['suggestion']}" for i in result["program"]["issues"])


def test_other_devices_keep_their_rungs():
    result = process_text("Flash the lamp when Sensor 1 is active. Press Start to run the motor. Press Stop to stop the motor.")
    assert [e["text"] for e in result["logic"]] == ["MOTOR = (START_BUTTON OR MOTOR) AND NOT STOP_BUTTON"]
    assert result["ir_validation"]["status"] == "incomplete" and list(result["ir_validation"]["withheld"]) == ["INDICATOR_LAMP"]


# ── What is shown ──

def test_the_timers_and_the_bit_are_explained():
    result = process_text("Flash the red light 1 second on and 2 seconds off while Sensor 1 is active. Turn on the green light when Sensor 2 is active.")
    assert [(t["id"], t["type"], t["preset"]) for t in result["timers_counters"]] == [("RED_LIGHT_ON", "TON", 1), ("RED_LIGHT_OFF", "TON", 2)]
    purposes = {e["id"]: e["purpose"] for e in result["memory"]["elements"]}
    assert purposes["RED_LIGHT_FLASH"] == "on for as long as RED_LIGHT is to flash"


def test_the_words_of_the_user_are_kept():
    result = process_text("Turn on a flashing red light, 1 second on and 1 second off, when Sensor 1 is active. Turn on the green light when Sensor 2 is active.")
    assert result["parsed_sentences"][0]["original"].startswith("turn on a flashing red light, 1 second on and 1 second off")


def test_the_check_finds_rungs_that_do_not_flash_as_asked():
    ir = ProgramIR.model_validate(process_text("Flash the lamp 1 second on and 2 seconds off while Sensor 1 is active.")["ir"])
    steady = build_equations(ir, (), [])
    flashing = add_flashing(ir, steady)
    assert not check_flashing(ir, flashing)
    assert check_flashing(ir, steady)
    for damaged in (
        [e.model_copy(update={"timer": e.timer.model_copy(update={"preset": 5.0})}) if e.timer else e for e in flashing],
        [e.model_copy(update={"blocks": ()}) if e.target == "INDICATOR_LAMP" else e for e in flashing],
        [e for e in flashing if e.target != "INDICATOR_LAMP_OFF_TIME"],
    ):
        assert list(check_flashing(ir, damaged)) == ["INDICATOR_LAMP"]
