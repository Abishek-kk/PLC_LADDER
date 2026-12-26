"""Nothing that was said is dropped in silence, and a ladder that lacks something says so itself.

The ladders are run scan by scan by `ladder_reader`, which reads the rungs only. All of this is a simulation, no PLC is involved.
"""

import json
import pathlib
import re
import shutil
import subprocess

import pytest

from ladder_reader import Program
from plc import pipeline
from plc.ladder_generator import generate_diagram
from plc.pipeline import process_text

MOTOR = "Press Start to run Motor 1. Press Stop to stop Motor 1."


def told(result: dict) -> str:
    return "\n".join(f"{i['message']} {i['suggestion']}" for i in result["program"]["issues"])


def refused(text: str, *words: str) -> dict:
    """The program is incomplete, no output of it is drawn, and all these words are in the messages."""
    result = process_text(text)
    assert result["ir_validation"]["status"] == "incomplete", [e["text"] for e in result["logic"]]
    assert not result["program"]["rungs"], [r["expression"] for r in result["program"]["rungs"]]
    assert all(w in told(result) for w in words), told(result)
    return result


def valid(text: str) -> dict[str, str]:
    result = process_text(text)
    assert result["ir_validation"]["status"] == "valid", told(result)
    return {e["target"]: e["text"].split(" = ", 1)[1] for e in result["logic"]}


# ── The mark on the drawing ──

def warnings(result: dict) -> list[str]:
    """The warnings on the drawing. A long one takes several lines."""
    lines = [e for e in result["diagram"]["elements"] if e.get("role") == "warning"]
    blocks: list[list[dict]] = []
    for e in lines:
        if blocks and e["y"] - blocks[-1][-1]["y"] < 30:
            blocks[-1].append(e)
        else:
            blocks.append([e])
    return [" ".join(e["text"] for e in b) for b in blocks]


@pytest.mark.parametrize("missing, withheld", [
    ("Flash the lamp when Sensor 1 is on.", ["INDICATOR_LAMP"]),
    ("Independently, run the pump at half speed when Sensor 1 is on.", ["PUMP"]),
    ("Turn on the fan and the heater after blorp.", ["FAN", "HEATER"]),
])
def test_a_withheld_output_marks_the_drawing_above_and_below_the_rungs(missing, withheld):
    result = process_text(f"{MOTOR} {missing}")
    assert result["ir_validation"]["status"] == "incomplete" and set(result["ir_validation"]["withheld"]) == set(withheld)
    assert result["diagram"]["incomplete"] and result["program"]["incomplete"] and set(result["program"]["withheld"]) == set(withheld)
    first, last = warnings(result)
    assert first == last and first.startswith("INCOMPLETE - DO NOT USE.") and all(w in first for w in withheld)
    drawn = [e["y"] for e in result["diagram"]["elements"] if e["type"] == "coil"]
    where = [e["y"] for e in result["diagram"]["elements"] if e.get("role") == "warning"]
    assert drawn and min(where) < min(drawn) and max(where) > max(drawn)


def test_a_sentence_that_is_not_understood_marks_the_drawing_as_well():
    result = process_text(f"{MOTOR} Blorp the wizzle.")
    assert [r["outputs"][0]["name"] for r in result["program"]["rungs"]] == ["MOTOR_1"] and not result["ir_validation"]["withheld"]
    assert len(warnings(result)) == 2 and "Not every instruction was understood." in warnings(result)[0]


def test_a_complete_ladder_carries_no_mark():
    result = process_text(MOTOR)
    assert result["ir_validation"]["status"] == "valid"
    assert not result["diagram"]["incomplete"] and not result["program"]["incomplete"] and not warnings(result)


def test_a_rung_that_was_drawn_wrongly_is_withheld_and_marked(monkeypatch):
    real = pipeline.draw_rungs

    def broken(*args):
        rungs = real(*args)
        return [r for r in rungs if r.outputs[0].name != "FAN"] if any(r.outputs[0].name == "FAN" for r in rungs) else rungs
    monkeypatch.setattr(pipeline, "draw_rungs", broken)
    result = process_text(f"{MOTOR} Independently, turn on the fan when Sensor 1 is active.")
    assert "FAN" in result["ir_validation"]["withheld"] and "FAN" in warnings(result)[0]


@pytest.mark.parametrize("text", [
    MOTOR, f"{MOTOR} Flash the lamp when Sensor 1 is on.", f"{MOTOR} Run the pump at half speed.", "Flash the lamp when Sensor 1 is on.", "Blorp."])
def test_status_program_and_drawing_say_the_same(text):
    result = process_text(text)
    incomplete = result["ir_validation"]["status"] != "valid"
    assert result["program"]["incomplete"] == incomplete
    assert result["diagram"]["incomplete"] == bool(incomplete and result["program"]["rungs"]) == bool(warnings(result))
    assert not incomplete or any(i["severity"] == "error" for i in result["program"]["issues"])


CLIENT = pathlib.Path(__file__).resolve().parents[2] / "client"
needs_client = pytest.mark.skipif(not shutil.which("node") or not (CLIENT / "node_modules" / "esbuild").exists(),
                                  reason="needs node and the installed client packages")


@needs_client
def test_the_browser_shows_the_mark_instead_of_the_check():
    """In the picture as well, so that an exported SVG or PNG carries it."""
    results = [process_text(t) for t in (f"{MOTOR} Flash the lamp when Sensor 1 is on.", MOTOR)]
    properties = [{"diagram": r["diagram"], "checkedRungs": r["ladder_validation"]["checked_rungs"]} for r in results]
    run = subprocess.run(["node", str(pathlib.Path(__file__).with_name("render_diagram.mjs"))], input=json.dumps(properties),
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    incomplete, complete = json.loads(run.stdout)
    picture = re.search(r'<svg[^>]*role="img".*?</svg>', incomplete, re.S).group()
    assert picture.count("INCOMPLETE - DO NOT USE.") == 2 and "INDICATOR_LAMP" in picture and 'class="frame"' in picture
    assert "INCOMPLETE: do not use this ladder" in incomplete and "matches its Boolean equation" not in incomplete
    assert "INCOMPLETE" not in complete and "matches its Boolean equation" in complete


@needs_client
def test_every_drawing_says_that_it_is_a_draft():
    """On the page and in the picture itself, so that an exported SVG or PNG carries it."""
    results = [process_text(t) for t in (f"{MOTOR} Flash the lamp when Sensor 1 is on.", MOTOR)]
    run = subprocess.run(["node", str(pathlib.Path(__file__).with_name("render_diagram.mjs"))], input=json.dumps([{"diagram": r["diagram"]} for r in results]),
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    for result, page in zip(results, json.loads(run.stdout)):
        picture = re.search(r'<svg[^>]*role="img".*?</svg>', page, re.S).group()
        height = float(re.search(r'viewBox="0 0 [\d.]+ ([\d.]+)"', picture).group(1))
        for line in ("Draft only. A qualified PLC engineer must check and test this before use.", "Emergency stops need separate safety-rated hardware."):
            assert page.count(line) == 2 and picture.count(line) == 1
            y = float(re.search(rf'y="([\d.]+)">{re.escape(line)}', picture).group(1))
            assert result["diagram"]["height"] < y < height  # below the ladder, and inside the picture


# ── No word is dropped ──

@pytest.mark.parametrize("text, word", [
    ("Run the pump at half speed when Sensor 1 is active.", "'half speed'"),
    ("Tan on the motor.", "'tan'"),
    ("When Sensor 1 is active, blorp the pump and start the fan.", "'blorp'"),
    ("Start the pump when Sensor 1 is active and the wind blows.", "wind"),
    ("Press Start to run the motor backwards. Press Stop to stop the motor.", "'backwards'"),
    ("Press Start to run the pump and keep it blorp running. Press Stop to stop the pump.", "'blorp'"),
    ("Count each bottle detected by Sensor 1 blorp. After 3 bottles, turn on the lamp. Reset clears the count.", "'blorp'"),
    ("Press Start to run the conveyor. When Sensor 1 detects a missing part, stop the conveyor.", "'missing'"),
    ("Stop the conveyor at the exit when Sensor 1 is on. Press Start to run the conveyor.", "'exit'"),
])
def test_a_word_that_nobody_read_is_reported(text, word):
    result = process_text(text)
    assert result["ir_validation"]["status"] == "incomplete", [e["text"] for e in result["logic"]]
    assert word in told(result), told(result)


@pytest.mark.parametrize("text", [
    "When the button is blorp, start the pump. When Sensor 1 is on, stop the pump.",
    "When Start is blorp, start the pump. When Sensor 1 is on, stop the pump.",
])
def test_an_unknown_state_of_a_button_is_reported(text):
    refused(text, "blorp")


def test_two_conditions_without_and_or_or_are_reported():
    refused("Start the pump when Sensor 1 is active Sensor 2 is active.", "say 'and' or 'or' between the two")


@pytest.mark.parametrize("words", [
    "please", "now", "immediately", "just", "simply"])
def test_words_that_change_nothing_are_accepted(words):
    assert valid(f"When Sensor 1 is active, {words} start the pump.") == {"PUMP": "SENSOR_1"}


@pytest.mark.parametrize("text, logic", [
    ("Independently, turn on the fan when Sensor 1 is active.", {"FAN": "SENSOR_1"}),
    ("Turn on the lamp above the door when Sensor 1 is active.", {"INDICATOR_LAMP": "SENSOR_1"}),
    ("Run the pump at full speed when Sensor 1 is active.", {"PUMP": "SENSOR_1"}),
    ("When Sensor 1 detects water, start the pump.", {"PUMP": "SENSOR_1"}),
    ("When Start is pressed briefly, start the pump. Stop turns the pump off.", {"PUMP": "(START_BUTTON OR PUMP) AND NOT STOP_BUTTON"}),
])
def test_words_that_say_where_or_how_are_accepted(text, logic):
    assert valid(text) == logic


# ── A number is no time without its unit ──

@pytest.mark.parametrize("device, name", [("pump", "PUMP"), ("fan", "FAN"), ("motor", "MOTOR"), ("heater", "HEATER")])
def test_a_number_that_may_be_a_time_is_asked_about(device, name):
    refused(f"Start the {device} 5 after Start is pressed.", f"whether '5' in 'the {device} 5 after' is the number of the {device} or a time without its unit")


@pytest.mark.parametrize("text, logic", [
    ("Start the pump 5 seconds after Sensor 1 is active.", {"PUMP": "TON 5 s of (SENSOR_1)"}),
    ("Start Pump 5 when Sensor 1 is active.", {"PUMP_5": "SENSOR_1"}),
])
def test_a_number_that_is_clear_is_not_asked_about(text, logic):
    assert valid(text) == logic


# ── What stops it, and what starts it again ──

AGAIN = "Press Start to run the conveyor. When Sensor 1 is active, stop the conveyor. When Sensor 1 is inactive, start the conveyor. Press Stop to stop the conveyor."


@pytest.mark.parametrize("style", ["SEAL_IN", "SET_RESET"])
def test_a_conveyor_that_starts_again_still_needs_start(style):
    plc = Program(AGAIN, style)
    assert plc.run(30) == set(), "nobody has pressed Start"
    assert plc.run(2, SENSOR_1=True) == set() and plc.run(5, SENSOR_1=False) == set(), "the sensor alone starts nothing"
    assert plc.press("START_BUTTON") == {"CONVEYOR"}
    for _ in range(3):
        assert plc.run(4, SENSOR_1=True) == set() and plc.run(4, SENSOR_1=False) == {"CONVEYOR"}
    assert plc.press("STOP_BUTTON") == set() and plc.run(5) == set()
    assert plc.run(2, SENSOR_1=True) == set() and plc.run(5, SENSOR_1=False) == set(), "not after Stop either"
    assert plc.press("START_BUTTON") == {"CONVEYOR"}


def test_stop_while_the_conveyor_waits_is_not_forgotten():
    plc = Program(AGAIN)
    plc.press("START_BUTTON")
    assert plc.run(2, SENSOR_1=True) == set()
    plc.press("STOP_BUTTON")
    assert plc.run(10, SENSOR_1=False) == set()


FAN = "Start the fan when Motor 1 starts and stop it when Sensor 2 is active. Start Motor 1 when Start is pressed and keep it running until Stop is pressed."


def test_a_stop_that_may_end_is_asked_about():
    refused(FAN, "whether it may run again by itself when SENSOR_2 is no longer on")


# ── Programs that broke the engine ──

@pytest.mark.parametrize("text", [
    "The counter counts up each time blorp 1 turns on.",
    "The counter counts up each time Sensor 1 turns on. When the counter reaches 5, the counter counts up.",
])
def test_a_counter_that_counts_itself_does_not_break_the_engine(text):
    assert process_text(text)["ir_validation"]["status"] in ("valid", "incomplete")


def test_the_empty_drawing_is_not_marked():
    assert not generate_diagram(pipeline.LadderProgram(incomplete=True, withheld=["FAN"]))["incomplete"]
