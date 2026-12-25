"""Automated regression tests for PLC parsing, logic generation, and validation."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from plc.pipeline import process_text
from plc.preprocessor import preprocess
from plc.parser import parse_instruction, parse_compound_instruction, _detect_latching, _detect_momentary
from plc.logic_engine import build_rungs


def _get_rung(text: str, rung_index: int = 0):
    """Helper: run full pipeline and return a specific rung."""
    result = process_text(text)
    rungs = result["program"]["rungs"]
    if rung_index >= len(rungs):
        return None
    return rungs[rung_index]


def _rung_contacts(rung) -> list[tuple[str, str]]:
    """Extract (name, contact_type) pairs from rung inputs."""
    return [(c["name"], c["contact"].value) for c in rung["inputs"]]


def _rung_coils(rung) -> list[str]:
    return [c["name"] for c in rung["outputs"]]


def _rung_branches(rung) -> list[list[tuple[str, str]]]:
    return [[(c["name"], c["contact"].value) for c in br] for br in rung["branches"]]


# ============================================================
# PART A: Three equivalent sentences produce identical output
# ============================================================

class TestEquivalentSentences:
    SENTENCES = [
        "Start the motor when I press Start.",
        "When the start button is activated, switch ON the motor.",
        "Motor should run after pressing the start push button.",
    ]

    @pytest.mark.parametrize("sentence", SENTENCES)
    def test_single_start_button(self, sentence):
        rung = _get_rung(sentence)
        assert rung is not None
        contacts = _rung_contacts(rung)
        assert len(contacts) == 1
        assert contacts[0] == ("START_BUTTON", "NO")

    @pytest.mark.parametrize("sentence", SENTENCES)
    def test_single_motor_coil(self, sentence):
        rung = _get_rung(sentence)
        assert _rung_coils(rung) == ["MOTOR"]

    @pytest.mark.parametrize("sentence", SENTENCES)
    def test_no_latching(self, sentence):
        rung = _get_rung(sentence)
        assert rung["logic"]["latching"] is False
        assert _rung_branches(rung) == []

    def test_combined_produces_one_rung(self):
        combined = " ".join(self.SENTENCES)
        result = process_text(combined)
        assert len(result["program"]["rungs"]) == 1

    def test_combined_no_duplicates(self):
        combined = " ".join(self.SENTENCES)
        rung = _get_rung(combined)
        contacts = _rung_contacts(rung)
        assert len(contacts) == 1
        assert contacts[0] == ("START_BUTTON", "NO")

    def test_combined_no_stop_button(self):
        combined = " ".join(self.SENTENCES)
        result = process_text(combined)
        all_inputs = [i["name"] for i in result["program"]["all_inputs"]]
        assert "STOP_BUTTON" not in all_inputs


# ============================================================
# PART B: Latching / seal-in circuits
# ============================================================

class TestLatching:
    def test_three_sentence_latching(self):
        text = (
            "Press the Start button to turn ON the motor. "
            "The motor should continue running after releasing the Start button. "
            "Press the Stop button to turn OFF the motor."
        )
        rung = _get_rung(text)
        assert rung is not None
        contacts = _rung_contacts(rung)
        names = [c[0] for c in contacts]
        assert "START_BUTTON" in names
        assert "STOP_BUTTON" in names
        stop_contact = [c for c in contacts if c[0] == "STOP_BUTTON"][0]
        assert stop_contact[1] == "NC"
        assert rung["logic"]["latching"] is True
        branches = _rung_branches(rung)
        assert len(branches) == 1
        assert branches[0][0] == ("MOTOR", "NO")

    def test_keep_running_until_stop(self):
        text = "Press Start to turn ON the motor and keep it running until Stop is pressed."
        rung = _get_rung(text)
        assert rung["logic"]["latching"] is True
        branches = _rung_branches(rung)
        assert len(branches) == 1
        assert branches[0][0] == ("MOTOR", "NO")

    def test_explicit_seal_in(self):
        text = "Start the motor with seal-in when start button is pressed, stop when stop button is pressed."
        rung = _get_rung(text)
        assert rung["logic"]["latching"] is True

    def test_keep_motor_running_until_stop(self):
        text = "Keep the motor running until the Stop button is pressed."
        rung = _get_rung(text)
        assert rung is not None
        assert rung["logic"]["latching"] is True
        branches = _rung_branches(rung)
        assert len(branches) == 1
        assert branches[0][0] == ("MOTOR", "NO")

    def test_continue_running_after_releasing(self):
        text = "Press Start to turn on the motor and keep it running after releasing Start until Stop is pressed."
        rung = _get_rung(text)
        assert rung["logic"]["latching"] is True


# ============================================================
# PART C: Momentary / direct control — NO latching
# ============================================================

class TestMomentary:
    def test_simple_start(self):
        rung = _get_rung("Start the motor when I press Start.")
        assert rung["logic"]["latching"] is False
        assert _rung_branches(rung) == []

    def test_only_while(self):
        rung = _get_rung("Keep the motor ON only while the Start button is being pressed.")
        assert rung is not None
        assert rung["logic"]["latching"] is False
        assert _rung_branches(rung) == []

    def test_only_while_pressed(self):
        rung = _get_rung("Start the motor only while Start is pressed.")
        assert rung["logic"]["latching"] is False

    def test_start_button_with_separate_stop_latches(self):
        """Changed with Problem 8: a stop of its own only makes sense if the motor outlasts the press."""
        text = "Turn ON the motor when Start is pressed. Turn OFF the motor when Stop is pressed."
        rung = _get_rung(text)
        assert rung["logic"]["latching"] is True
        assert _rung_branches(rung) == [[("MOTOR", "NO")]]


# ============================================================
# PART D: Latching detection patterns
# ============================================================

class TestLatchingDetection:
    @pytest.mark.parametrize("text,expected", [
        ("keep the motor running", True),
        ("continue running after releasing", True),
        ("motor should continue running", True),
        ("after releasing the start button", True),
        ("seal-in circuit", True),
        ("latch the motor", True),
        ("self-holding circuit", True),
        ("remain on after releasing", True),
        ("stay on until stop is pressed", True),
        ("start the motor when I press start", False),
        ("turn on the motor", False),
        ("press start", False),
    ])
    def test_detect_latching(self, text, expected):
        assert _detect_latching(text) == expected

    @pytest.mark.parametrize("text,expected", [
        ("only while pressed", True),
        ("only while the button is pressed", True),
        ("only as long as the sensor is active", True),
        ("while the button is being pressed", True),
        ("start the motor when start is pressed", False),
        ("keep it running", False),
    ])
    def test_detect_momentary(self, text, expected):
        assert _detect_momentary(text) == expected

    def test_momentary_overrides_latching(self):
        text = "keep the motor on only while the start button is being pressed"
        assert _detect_latching(text) is False


# ============================================================
# PART E: AND / OR logic
# ============================================================

class TestLogicOperators:
    def test_and_two_inputs(self):
        text = "Start the motor when Start is pressed and the safety interlock is active."
        rung = _get_rung(text)
        contacts = _rung_contacts(rung)
        names = {c[0] for c in contacts}
        assert "START_BUTTON" in names
        assert "SAFETY_INTERLOCK" in names
        assert len(contacts) == 2

    def test_and_three_inputs(self):
        text = "Start the motor only when Start is pressed, the safety interlock is active and the overload condition is healthy."
        rung = _get_rung(text)
        contacts = _rung_contacts(rung)
        names = {c[0] for c in contacts}
        assert "START_BUTTON" in names
        assert "SAFETY_INTERLOCK" in names
        assert "OVERLOAD_RELAY" in names

    def test_or_logic(self):
        text = "Turn on the pump when limit switch or proximity sensor is activated."
        rung = _get_rung(text)
        branches = _rung_branches(rung)
        assert len(branches) >= 1


# ============================================================
# PART F: Timer and counter
# ============================================================

class TestTimerCounter:
    def test_timer_ton(self):
        text = "Turn on the fan after 5 seconds when the temperature sensor is active."
        rung = _get_rung(text)
        assert rung["logic"]["timer"] is not None
        assert rung["logic"]["timer"]["preset"] == 5.0

    def test_timer_with_sensor(self):
        rung = _get_rung("Start the motor after a delay of 10 seconds when the pressure sensor activates.")
        assert rung is not None
        assert rung["logic"]["timer"] is not None


# ============================================================
# PART G: Edge cases
# ============================================================

class TestEdgeCases:
    def test_duplicate_instructions_consolidated(self):
        text = "Start the motor when Start is pressed. Activate the motor using the Start push button."
        result = process_text(text)
        assert len(result["program"]["rungs"]) == 1
        rung = result["program"]["rungs"][0]
        contacts = _rung_contacts(rung)
        assert len(contacts) == 1

    def test_missing_output_flagged(self):
        text = "Press the Start button."
        result = process_text(text)
        ambig = [s for s in result["parsed_sentences"] if s.get("is_ambiguous")]
        assert len(ambig) >= 1

    def test_emergency_stop_no_spurious_stop_button(self):
        text = "Immediately stop the motor when the emergency stop is activated."
        result = process_text(text)
        all_input_names = [i["name"] for i in result["program"]["all_inputs"]]
        assert "EMERGENCY_STOP" in all_input_names
        assert "STOP_BUTTON" not in all_input_names

    def test_emergency_stop_nc_contact(self):
        text = "Immediately stop the motor when the emergency stop is activated."
        rung = _get_rung(text)
        contacts = _rung_contacts(rung)
        estop = [c for c in contacts if c[0] == "EMERGENCY_STOP"]
        assert len(estop) == 1
        assert estop[0][1] == "NC"


# ============================================================
# PART H: Validation
# ============================================================

class TestValidation:
    def test_no_false_warnings_simple(self):
        result = process_text("Start the motor when I press Start.")
        errors = [i for i in result["program"]["issues"] if i["severity"] == "error"]
        assert len(errors) == 0

    def test_no_false_ambiguity_combined(self):
        text = "Start the motor when I press Start. When the start button is activated, switch on the motor."
        result = process_text(text)
        ambig = [s for s in result["parsed_sentences"] if s.get("is_ambiguous")]
        assert len(ambig) == 0

    @pytest.mark.parametrize("device, advised", [
        ("the motor", True), ("Motor 1", True), ("Motor 12", True), ("Pump 2", True), ("Conveyor 1", True), ("Fan 3", True),
        ("Lamp 1", False), ("the lamp", False)])
    def test_emergency_stop_advice_does_not_depend_on_a_number(self, device, advised):
        text = f"Turn on {device} when Start is pressed. Turn off {device} when Stop is pressed"
        def warned(t):
            return any("no emergency stop circuit" in i["message"] for i in process_text(t)["program"]["issues"])
        assert warned(text + ".") == advised
        assert not warned(text + " or the emergency stop is pressed.")

    def test_safety_warning_is_advisory_only(self):
        result = process_text("Start the motor when I press Start.")
        prog = result["program"]
        warnings = [i for i in prog["issues"] if i["severity"] == "warning"]
        safety = [w for w in warnings if "emergency" in w["message"].lower() or "safety" in w["message"].lower()]
        assert len(prog["rungs"]) == 1
        rung = prog["rungs"][0]
        contacts = _rung_contacts(rung)
        names = [c[0] for c in contacts]
        assert "EMERGENCY_STOP" not in names
        assert "STOP_BUTTON" not in names


# ============================================================
# PART I: Preprocessing
# ============================================================

class TestPreprocessing:
    def test_contraction_expansion(self):
        result = preprocess("Don't start the motor.")
        assert "do not" in result[0]

    def test_multi_sentence_split(self):
        result = preprocess("Start the motor. Stop the pump.")
        assert len(result) == 2

    def test_case_normalization(self):
        result = preprocess("START THE MOTOR")
        assert result[0] == "start the motor"


# ============================================================
# PART J: Timer-based logic
# ============================================================

class TestTimerBasic:
    """Test 1–3: Basic timer generation and sequence merging."""

    def test_main_timer_sequence(self):
        """The critical 3-sentence timer test from the spec."""
        text = (
            "Press the Start button to activate the system. "
            "Wait for 5 seconds, then automatically turn ON the motor. "
            "Press the Stop button at any time to turn OFF the motor and reset the timer."
        )
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 2

        rung1 = rungs[0]
        names1 = [c["name"] for c in rung1["inputs"]]
        assert "START_BUTTON" in names1
        assert "STOP_BUTTON" in names1
        stop = [c for c in rung1["inputs"] if c["name"] == "STOP_BUTTON"][0]
        assert stop["contact"].value == "NC"
        assert rung1["logic"]["latching"] is True
        assert _rung_branches(rung1) != []
        assert rung1["outputs"][0]["name"] == "RUN_SEQ"

        rung2 = rungs[1]
        assert rung2["logic"]["timer"] is not None
        assert rung2["logic"]["timer"]["type"].value == "TON"
        assert rung2["logic"]["timer"]["preset"] == 5.0
        assert rung2["outputs"][0]["name"] == "MOTOR"
        assert any(c["name"] == "RUN_SEQ" for c in rung2["inputs"])

    def test_main_timer_no_errors(self):
        text = (
            "Press the Start button to activate the system. "
            "Wait for 5 seconds, then automatically turn ON the motor. "
            "Press the Stop button at any time to turn OFF the motor and reset the timer."
        )
        result = process_text(text)
        errors = [i for i in result["program"]["issues"] if i["severity"] == "error"]
        assert len(errors) == 0

    def test_main_timer_no_ambiguous(self):
        text = (
            "Press the Start button to activate the system. "
            "Wait for 5 seconds, then automatically turn ON the motor. "
            "Press the Stop button at any time to turn OFF the motor and reset the timer."
        )
        result = process_text(text)
        ambig = [s for s in result["parsed_sentences"] if s.get("is_ambiguous")]
        assert len(ambig) == 0

    def test_basic_on_delay(self):
        """Test 1: Press Start and turn ON the motor after 5 seconds."""
        text = "Press Start and turn ON the motor after 5 seconds."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 2
        assert rungs[0]["outputs"][0]["name"] == "RUN_SEQ"
        assert rungs[1]["logic"]["timer"]["type"].value == "TON"
        assert rungs[1]["logic"]["timer"]["preset"] == 5.0
        assert rungs[1]["outputs"][0]["name"] == "MOTOR"


class TestTimerTypes:
    """Test 4–6: Off-delay, duration variants, timer type selection."""

    def test_off_delay(self):
        """Test 4: TOF when motor should keep running after stop."""
        text = "When the Stop button is pressed, keep the motor running for another 3 seconds before switching it OFF."
        rung = _get_rung(text)
        assert rung is not None
        assert rung["logic"]["timer"]["type"].value == "TOF"
        assert rung["logic"]["timer"]["preset"] == 3.0
        contacts = _rung_contacts(rung)
        stop = [c for c in contacts if c[0] == "STOP_BUTTON"]
        assert stop[0][1] == "NC"

    def test_different_duration(self):
        """Test 5: 10-second conveyor delay."""
        text = "Start the conveyor 10 seconds after pressing Start."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        timer_rung = [r for r in rungs if r["logic"].get("timer")][0]
        assert timer_rung["logic"]["timer"]["preset"] == 10.0
        assert timer_rung["outputs"][0]["name"] == "CONVEYOR"

    def test_timer_reset(self):
        """Test 6: Timer with explicit reset language."""
        text = "Press Start to begin a 5 second delay before starting the motor. If Stop is pressed, reset the timer to zero."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert any(r["logic"].get("timer") for r in rungs)


class TestTimerEdgeCases:
    """Test 7–10: Restart, sensor interlock, ambiguity."""

    def test_restart_after_cancel(self):
        """Test 7: Fresh timer on restart."""
        text = (
            "Press Start to begin a 5 second delay before starting the motor. "
            "If Stop is pressed, cancel the motor. "
            "A new Start press should begin a fresh 5 second delay."
        )
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert any(r["logic"].get("timer") for r in rungs)

    def test_timer_with_sensor_interlock(self):
        """Test 8: Safety sensor must remain active during timer."""
        text = "Start the motor after five seconds only if the safety sensor remains active."
        rung = _get_rung(text)
        assert rung is not None
        assert rung["logic"]["timer"]["type"].value == "TON"
        assert rung["logic"]["timer"]["preset"] == 5.0
        contacts = _rung_contacts(rung)
        names = [c[0] for c in contacts]
        assert "SAFETY_INTERLOCK" in names

    def test_ambiguous_duration_flagged(self):
        """Test 10: No specific duration → validation warning."""
        text = "Start the motor after some time."
        result = process_text(text)
        issues = result["program"]["issues"]
        timer_warnings = [i for i in issues if "duration" in i["message"].lower() or "timer" in i["message"].lower()]
        assert len(timer_warnings) >= 1


class TestNumberWordConversion:
    """Number-word-to-digit conversion for timer durations."""

    @pytest.mark.parametrize("text,expected_preset", [
        ("When Start is pressed, start the motor after five seconds.", 5.0),
        ("When Start is pressed, wait for ten seconds then start the fan.", 10.0),
        ("When Start is pressed, start the pump after fifteen seconds.", 15.0),
        ("When Start is pressed, delay the motor by twenty seconds.", 20.0),
        ("When Start is pressed, turn on the fan after thirty seconds.", 30.0),
    ])
    def test_word_to_number(self, text, expected_preset):
        result = process_text(text)
        rungs = result["program"]["rungs"]
        timer_rungs = [r for r in rungs if r["logic"].get("timer")]
        assert len(timer_rungs) >= 1
        assert timer_rungs[0]["logic"]["timer"]["preset"] == expected_preset

    def test_numeric_formats(self):
        """Standard numeric format still works."""
        for text, expected in [
            ("When Start is pressed, start the motor after 5 seconds.", 5.0),
            ("When Start is pressed, start the motor after 5000 milliseconds.", 5.0),
            ("When Start is pressed, start the motor after 0.5 minutes.", 30.0),
        ]:
            result = process_text(text)
            rungs = result["program"]["rungs"]
            timer_rungs = [r for r in rungs if r["logic"].get("timer")]
            assert len(timer_rungs) >= 1, f"No timer rung for: {text}"
            assert timer_rungs[0]["logic"]["timer"]["preset"] == expected, f"Wrong preset for: {text}"


class TestTimerSequenceMerge:
    """Cross-sentence timer context merging."""

    def test_timer_absorbs_output_from_neighbor(self):
        text = "When Start is pressed, wait for 5 seconds. Then turn ON the motor."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert any(r["logic"].get("timer") for r in rungs)
        motor_rungs = [r for r in rungs if any(o["name"] == "MOTOR" for o in r["outputs"])]
        assert len(motor_rungs) >= 1

    def test_trigger_merges_with_output(self):
        text = "Press the Start button. Turn ON the motor."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        all_inputs = [i["name"] for i in result["program"]["all_inputs"]]
        assert "START_BUTTON" in all_inputs

    def test_stop_context_inferred(self):
        text = "Start the motor after 5 seconds. Press Stop to cancel."
        result = process_text(text)
        all_inputs = [i["name"] for i in result["program"]["all_inputs"]]
        assert "STOP_BUTTON" in all_inputs


class TestTimerSimulation:
    """Verify state transitions match the expected truth table."""

    def test_ton_sequence_state_table(self):
        """Simulate the main timer sequence through its state transitions."""
        text = (
            "Press the Start button to activate the system. "
            "Wait for 5 seconds, then automatically turn ON the motor. "
            "Press the Stop button at any time to turn OFF the motor and reset the timer."
        )
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 2

        seq_rung = rungs[0]
        timer_rung = rungs[1]

        assert seq_rung["logic"]["latching"] is True
        assert timer_rung["logic"]["timer"]["type"].value == "TON"
        assert timer_rung["logic"]["timer"]["preset"] == 5.0

        states = _simulate_ton_sequence(
            timer_preset=5.0,
            events=[
                (0, "INITIAL"),
                (1, "START_PRESS"),
                (2, "START_RELEASE"),
                (3, "TIMER_COUNTING"),
                (6, "TIMER_DONE"),
                (7, "STOP_PRESS"),
                (8, "STOP_RELEASE"),
                (9, "START_PRESS_AGAIN"),
                (10, "START_RELEASE_AGAIN"),
                (15, "TIMER_DONE_AGAIN"),
            ],
        )

        assert states[0] == {"seq": False, "timer": 0, "motor": False}
        assert states[1] == {"seq": True, "timer": 0, "motor": False}
        assert states[2] == {"seq": True, "timer": 1, "motor": False}
        assert states[3] == {"seq": True, "timer": 2, "motor": False}
        assert states[4] == {"seq": True, "timer": 5, "motor": True}
        assert states[5] == {"seq": False, "timer": 0, "motor": False}
        assert states[6] == {"seq": False, "timer": 0, "motor": False}
        assert states[7] == {"seq": True, "timer": 0, "motor": False}
        assert states[8] == {"seq": True, "timer": 1, "motor": False}
        assert states[9] == {"seq": True, "timer": 5, "motor": True}

    def test_tof_state_table(self):
        """Simulate off-delay behavior."""
        text = "When the Stop button is pressed, keep the motor running for another 3 seconds before switching it OFF."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert rungs[0]["logic"]["timer"]["type"].value == "TOF"
        assert rungs[0]["logic"]["timer"]["preset"] == 3.0


def _simulate_ton_sequence(timer_preset: float, events: list[tuple[float, str]]) -> list[dict]:
    """Simple state machine simulation of a TON timer sequence."""
    seq = False
    timer_elapsed = 0.0
    motor = False
    start_pressed = False
    stop_pressed = False
    prev_time = 0.0
    prev_seq = False
    results = []

    for time, event in events:
        dt = time - prev_time
        prev_time = time

        if prev_seq and not stop_pressed:
            timer_elapsed = min(timer_elapsed + dt, timer_preset)

        if event == "START_PRESS" or event == "START_PRESS_AGAIN":
            start_pressed = True
        elif event == "START_RELEASE" or event == "START_RELEASE_AGAIN":
            start_pressed = False
        elif event == "STOP_PRESS":
            stop_pressed = True
        elif event == "STOP_RELEASE":
            stop_pressed = False

        if stop_pressed:
            seq = False
            timer_elapsed = 0
            motor = False
        elif start_pressed or seq:
            seq = True

        if event == "TIMER_DONE" or event == "TIMER_DONE_AGAIN":
            timer_elapsed = timer_preset

        motor = seq and timer_elapsed >= timer_preset
        prev_seq = seq

        results.append({"seq": seq, "timer": timer_elapsed, "motor": motor})

    return results


class TestTimerValidation:
    """Timer-specific validation checks."""

    def test_no_false_start_warning_for_timer_sequence(self):
        text = (
            "Press the Start button to activate the system. "
            "Wait for 5 seconds, then automatically turn ON the motor. "
            "Press the Stop button at any time to turn OFF the motor."
        )
        result = process_text(text)
        issues = result["program"]["issues"]
        start_warnings = [i for i in issues if "no start condition" in i["message"].lower()]
        assert len(start_warnings) == 0

    def test_no_duplicate_output_warning_for_timer_rungs(self):
        text = (
            "Press the Start button to activate the system. "
            "Wait for 5 seconds, then automatically turn ON the motor. "
            "Press the Stop button at any time to turn OFF the motor."
        )
        result = process_text(text)
        issues = result["program"]["issues"]
        dup_warnings = [i for i in issues if "controlled by both" in i["message"].lower()]
        assert len(dup_warnings) == 0

    def test_internal_relay_no_missing_stop_warning(self):
        text = "Press Start and turn ON the motor after 5 seconds."
        result = process_text(text)
        issues = result["program"]["issues"]
        stop_warnings = [i for i in issues if "no explicit stop" in i["message"].lower() and "RUN_SEQ" in i["message"]]
        assert len(stop_warnings) == 0


# ── PART K: Context-Aware Multi-Sentence Parsing ──────────────────────


class TestNumberedDevices:

    def test_temporal_sequence_numbered_motors(self):
        """TEST 1: Turn ON Motor 1. After 5 seconds, turn ON Motor 2."""
        text = "Turn ON Motor 1. After 5 seconds, turn ON Motor 2."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 2
        assert rungs[0]["outputs"][0]["name"] == "MOTOR_1"
        assert rungs[1]["outputs"][0]["name"] == "MOTOR_2"
        timer = rungs[1]["logic"].get("timer")
        assert timer is not None
        assert timer["preset"] == 5.0

    def test_sequential_then(self):
        """TEST 2: Start Motor 1, then start Motor 2."""
        text = "Start Motor 1, then start Motor 2."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 2
        assert rungs[0]["outputs"][0]["name"] == "MOTOR_1"
        assert rungs[1]["outputs"][0]["name"] == "MOTOR_2"
        dep_input = rungs[1]["inputs"]
        assert any(i["name"] == "MOTOR_1" for i in dep_input)

    def test_product_sensor_conveyor(self):
        """TEST 3: Start the conveyor when the product sensor detects an object."""
        text = "Start the conveyor when the product sensor detects an object."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        assert any(o["name"] == "CONVEYOR" for o in rungs[0]["outputs"])
        assert any(i["name"] == "PRODUCT_SENSOR" for i in rungs[0]["inputs"])


class TestCrossSentenceContext:

    def test_condition_device_while_active(self):
        """TEST 4: Start Motor 1. Keep it running while Motor 2 is active."""
        text = "Start Motor 1. Keep it running while Motor 2 is active."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        rung = rungs[0]
        assert any(o["name"] == "MOTOR_1" for o in rung["outputs"])
        all_in_names = [i["name"] for i in rung["inputs"]]
        assert "MOTOR_2" in all_in_names

    def test_simultaneous_outputs(self):
        """TEST 5: Start Motor 1 and Motor 2 simultaneously."""
        text = "Start Motor 1 and Motor 2 simultaneously."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        out_names = {o["name"] for r in rungs for o in r["outputs"]}
        assert "MOTOR_1" in out_names
        assert "MOTOR_2" in out_names

    def test_level_sensor_start_stop(self):
        """TEST 6: When the tank is empty, start the pump. When the tank becomes full, stop the pump."""
        text = "When the tank is empty, start the pump. When the tank becomes full, stop the pump."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        rung = rungs[0]
        assert any(o["name"] == "PUMP" for o in rung["outputs"])
        in_names = {i["name"]: i["contact"] for i in rung["inputs"]}
        assert "LEVEL_LOW" in in_names
        assert in_names["LEVEL_LOW"] == "NO"
        assert "LEVEL_HIGH" in in_names
        assert in_names["LEVEL_HIGH"] == "NC"


class TestMixedActions:

    def test_split_stop_and_start(self):
        """TEST 7: When Sensor 1 activates, stop the conveyor and activate the cylinder."""
        text = "When Sensor 1 activates, stop the conveyor and activate the cylinder."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        out_names = [o["name"] for r in rungs for o in r["outputs"]]
        assert "CONVEYOR" in out_names
        assert "CYLINDER" in out_names
        assert len(rungs) == 2
        for rung in rungs:
            assert any(i["name"] == "SENSOR_1" for i in rung["inputs"])

    def test_and_logic_start_safety(self):
        """TEST 8: Start the motor only when both the Start button is pressed and the safety interlock is active."""
        text = "Start the motor only when both the Start button is pressed and the safety interlock is active."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 1
        in_names = [i["name"] for i in rungs[0]["inputs"]]
        assert "START_BUTTON" in in_names
        assert "SAFETY_INTERLOCK" in in_names
        assert rungs[0]["outputs"][0]["name"] == "MOTOR"


class TestDependencyChaining:

    def test_nc_dependency_after_stops(self):
        """TEST 9: Start Motor 1. After Motor 1 stops, activate Motor 2."""
        text = "Start Motor 1. After Motor 1 stops, activate Motor 2."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 2
        assert rungs[0]["outputs"][0]["name"] == "MOTOR_1"
        assert rungs[1]["outputs"][0]["name"] == "MOTOR_2"
        dep_input = [i for i in rungs[1]["inputs"] if i["name"] == "MOTOR_1"]
        assert len(dep_input) == 1
        assert dep_input[0]["contact"] == "NC"

    def test_classic_start_stop_latching(self):
        """TEST 10: Press Start to run Motor 1. Press Stop to stop it. Keep it running until stop is pressed."""
        text = "Press Start to run Motor 1. Press Stop to stop it. Keep it running until stop is pressed."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        rung = rungs[0]
        assert any(o["name"] == "MOTOR_1" for o in rung["outputs"])
        in_names = {i["name"]: i["contact"] for i in rung["inputs"]}
        assert "START_BUTTON" in in_names
        assert in_names["START_BUTTON"] == "NO"
        assert "STOP_BUTTON" in in_names
        assert in_names["STOP_BUTTON"] == "NC"
        seal_names = [c["name"] for br in rung.get("branches", []) for c in br]
        assert "MOTOR_1" in seal_names


class TestNumberedLevelSensors:

    def test_numbered_tank_pump(self):
        """TEST 11: When Tank 1 is empty, start Pump 1. When Tank 1 becomes full, stop Pump 1."""
        text = "When Tank 1 is empty, start Pump 1. When Tank 1 becomes full, stop Pump 1."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        rung = rungs[0]
        assert any(o["name"] == "PUMP_1" for o in rung["outputs"])
        in_names = {i["name"]: i["contact"] for i in rung["inputs"]}
        assert "LEVEL_LOW_1" in in_names
        assert in_names["LEVEL_LOW_1"] == "NO"
        assert "LEVEL_HIGH_1" in in_names
        assert in_names["LEVEL_HIGH_1"] == "NC"

    def test_latching_with_stop_sensor(self):
        """'Until Sensor 2 deactivates': the motor may only run while Sensor 2 is still active."""
        text = "When Sensor 1 activates, start the motor. Keep it running until Sensor 2 deactivates."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        rung = rungs[0]
        assert any(o["name"] == "MOTOR" for o in rung["outputs"])
        in_map = {i["name"]: i["contact"] for i in rung["inputs"]}
        assert "SENSOR_1" in in_map
        assert in_map["SENSOR_1"] == "NO"
        assert "SENSOR_2" in in_map
        assert in_map["SENSOR_2"] == "NO"
        seal_names = [c["name"] for br in rung.get("branches", []) for c in br]
        assert "MOTOR" in seal_names

    def test_latching_until_sensor_detects(self):
        """TEST 12: Start Motor 1 and keep it running until Sensor 2 detects an object."""
        result = process_text("Start Motor 1 and keep it running until Sensor 2 detects an object.")
        rung = next(r for r in result["program"]["rungs"] if r["outputs"][0]["name"] == "MOTOR_1")
        assert [(i["name"], i["contact"]) for i in rung["inputs"]] == [("SENSOR_2", "NC")]


# ── PART L: Comprehensive NLU Test Suite ──────────────────────────────


class TestSequentialRelationships:

    def test_then_keyword(self):
        text = "Start Motor 1, then Start Motor 2."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 2
        assert rungs[0]["outputs"][0]["name"] == "MOTOR_1"
        assert rungs[1]["outputs"][0]["name"] == "MOTOR_2"
        assert any(i["name"] == "MOTOR_1" for i in rungs[1]["inputs"])

    def test_timer_delay_sequence(self):
        text = "Start Motor 1 5 seconds after Sensor 1 turns on."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 1
        assert rungs[0]["logic"].get("timer") is not None
        assert rungs[0]["logic"]["timer"]["preset"] == 5.0
        assert rungs[0]["outputs"][0]["name"] == "MOTOR_1"

    def test_dependency_with_timer(self):
        text = "Press Start to run Motor 1. Stop Motor 1 when Sensor 1 is active. After Motor 1 stops, wait 3 seconds and activate Motor 2."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        assert any(o["name"] == "MOTOR_2" for r in rungs for o in r["outputs"])
        timer_rungs = [r for r in rungs if r["logic"].get("timer")]
        assert len(timer_rungs) >= 1
        assert timer_rungs[0]["logic"]["timer"]["preset"] == 3.0
        assert any(i["name"] == "MOTOR_1" and i["contact"] == "NC" for i in timer_rungs[0]["inputs"])


class TestConcurrentRelationships:

    def test_keep_running_while(self):
        text = "Keep Motor 1 running while Motor 2 operates."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        assert any(o["name"] == "MOTOR_1" for o in rungs[0]["outputs"])
        assert any(i["name"] == "MOTOR_2" for i in rungs[0]["inputs"])

    def test_simultaneous_activation(self):
        text = "Activate Motor 1 and Motor 2 simultaneously."
        result = process_text(text)
        out_names = {o["name"] for r in result["program"]["rungs"] for o in r["outputs"]}
        assert "MOTOR_1" in out_names
        assert "MOTOR_2" in out_names


class TestConditionalRelationships:

    def test_stop_on_sensor(self):
        text = "Stop the conveyor when Sensor 1 detects an object."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 1
        assert rungs[0]["outputs"][0]["name"] == "CONVEYOR"
        assert any(i["name"] == "SENSOR_1" for i in rungs[0]["inputs"])

    def test_both_sensors_and_logic(self):
        text = "Start the pump only when both sensors are active."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) == 1
        in_names = [i["name"] for i in rungs[0]["inputs"]]
        assert "SENSOR_1" in in_names
        assert "SENSOR_2" in in_names
        assert rungs[0]["outputs"][0]["name"] == "PUMP"


class TestMultiStepSequence:

    def test_conveyor_detect_stop_cylinder(self):
        text = "Start the conveyor, detect the product, stop the conveyor and activate the cylinder."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        out_names = [o["name"] for r in rungs for o in r["outputs"]]
        assert "CONVEYOR" in out_names
        assert "CYLINDER" in out_names
        assert any("PRODUCT_SENSOR" in i["name"] for r in rungs for i in r["inputs"])


class TestBothMotorsLatching:

    def test_both_motors_until_stop(self):
        text = "Keep both motors running until Stop is pressed."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        out_names = {o["name"] for r in rungs for o in r["outputs"]}
        assert "MOTOR_1" in out_names
        assert "MOTOR_2" in out_names
        for rung in rungs:
            assert any(i["name"] == "STOP_BUTTON" and i["contact"] == "NC" for i in rung["inputs"])
            seal = [c["name"] for br in rung.get("branches", []) for c in br]
            assert len(seal) > 0


class TestSelectiveStop:

    def test_stop_one_keep_other(self):
        text = "Turn OFF Motor 2 when Sensor 1 activates but keep Motor 1 running."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        motor2_rungs = [r for r in rungs if any(o["name"] == "MOTOR_2" for o in r["outputs"])]
        assert len(motor2_rungs) >= 1
        assert any(i["name"] == "SENSOR_1" for i in motor2_rungs[0]["inputs"])


class TestComplexMultiSentence:

    def test_full_sequence_motor1_motor2_sensor_stop(self):
        text = (
            "Press Start to activate Motor 1. After 5 seconds, activate Motor 2 "
            "while keeping Motor 1 running. When Sensor 1 detects an object, "
            "turn OFF Motor 2 but keep Motor 1 running until Stop is pressed."
        )
        result = process_text(text)
        rungs = result["program"]["rungs"]
        out_names = {o["name"] for r in rungs for o in r["outputs"]}
        assert "MOTOR_1" in out_names
        assert "MOTOR_2" in out_names
        all_in = {i["name"] for r in rungs for i in r["inputs"]}
        assert "START_BUTTON" in all_in
        timer_rungs = [r for r in rungs if r["logic"].get("timer")]
        assert len(timer_rungs) >= 1
        assert timer_rungs[0]["logic"]["timer"]["preset"] == 5.0


class TestEquivalentExpressions:

    @pytest.mark.parametrize("text", [
        "Start the motor when the start button is pressed.",
        "Switch ON the motor when the start button is pressed.",
        "Activate the motor when the start button is pressed.",
        "Turn the motor ON when the start button is pressed.",
        "Run the motor when the start button is pressed.",
    ])
    def test_start_synonyms(self, text):
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        assert any(o["name"] == "MOTOR" for o in rungs[0]["outputs"])
        assert any(i["name"] == "START_BUTTON" for i in rungs[0]["inputs"])

    @pytest.mark.parametrize("text", [
        "Stop the motor when the stop button is pressed.",
        "Turn OFF the motor when the stop button is pressed.",
        "Deactivate the motor when the stop button is pressed.",
        "Switch OFF the motor when the stop button is pressed.",
    ])
    def test_stop_synonyms(self, text):
        result = process_text(text)
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 1
        assert any(o["name"] == "MOTOR" for o in rungs[0]["outputs"])


class TestAmbiguityDetection:

    def test_unknown_trigger(self):
        text = "Start the motor when the machine is ready."
        result = process_text(text)
        issues = result["program"]["issues"]
        has_warning = any("warning" in i["severity"] for i in issues)
        assert has_warning or len(result["program"]["rungs"]) >= 1

    def test_missing_timer_duration(self):
        text = "Start Motor 2 after a delay."
        result = process_text(text)
        rungs = result["program"]["rungs"]
        if rungs:
            timer_rungs = [r for r in rungs if r["logic"].get("timer")]
            if timer_rungs:
                assert timer_rungs[0]["logic"]["timer"]["preset"] is None


# ═══════════════════════════════════════════════════════════════════════
# PART M — Device Identification & Mapping (Problem 2)
# ═══════════════════════════════════════════════════════════════════════


def _all_output_names(result: dict) -> list[str]:
    return [o["name"] for o in result["program"]["all_outputs"]]


def _all_input_names(result: dict) -> list[str]:
    return [i["name"] for i in result["program"]["all_inputs"]]


class TestExplicitNumberedDevices:

    def test_numbered_motors_sequential(self):
        """P2-T1: Motor 1 and Motor 2 are distinct outputs."""
        result = process_text("Start Motor 1 and then Motor 2.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs

    def test_three_motors_simultaneous(self):
        """P2-T2: Three explicitly numbered motors."""
        result = process_text("Start Motor 1, Motor 2 and Motor 3 simultaneously.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        assert "MOTOR_3" in outs

    def test_numbered_sensors(self):
        """P2-T3: SENSOR_2 and MOTOR_1 correctly numbered even when SENSOR_1 is ambiguous."""
        result = process_text("Activate Sensor 1. When Sensor 2 activates, stop Motor 1.")
        outs = _all_output_names(result)
        ins = _all_input_names(result)
        assert "MOTOR_1" in outs
        assert "SENSOR_2" in ins


class TestOrdinalResolution:

    def test_first_second_conveyor(self):
        """P2-T4: 'first conveyor' → CONVEYOR_1, 'second conveyor' → CONVEYOR_2."""
        result = process_text("Start the first conveyor and stop the second conveyor.")
        outs = _all_output_names(result)
        assert "CONVEYOR_1" in outs
        assert "CONVEYOR_2" in outs

    def test_first_and_third_motor(self):
        """P2-T12: 'first motor' and 'third motor' skip MOTOR_2."""
        result = process_text("Activate the first motor and the third motor.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_3" in outs
        assert "MOTOR_2" not in outs

    def test_second_motor_in_stop(self):
        """P2-T7: 'second motor' → MOTOR_2 in a stop instruction."""
        result = process_text("Turn OFF the second motor after Sensor 2 detects an object.")
        outs = _all_output_names(result)
        ins = _all_input_names(result)
        assert "MOTOR_2" in outs
        assert "SENSOR_2" in ins


class TestWordNumberResolution:

    def test_motor_one(self):
        """P2-T6: 'Motor One' → MOTOR_1."""
        result = process_text("Start Motor One. Keep the first motor running while the second motor operates.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs

    def test_motor_one_with_condition_device(self):
        """P2-T6 extended: 'second motor operates' makes MOTOR_2 an input (condition device)."""
        result = process_text("Start Motor One. Keep the first motor running while the second motor operates.")
        ins = _all_input_names(result)
        assert "MOTOR_2" in ins


class TestAnotherDeviceResolution:

    def test_another_motor_creates_new(self):
        """P2-T8: 'another motor' creates MOTOR_2, plain motor upgrades to MOTOR_1."""
        result = process_text("Start the motor. After 5 seconds, start another motor.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        assert "MOTOR" not in outs

    def test_another_motor_timer_chain(self):
        """P2-T8 extended: timer dependency chain between MOTOR_1 and MOTOR_2."""
        result = process_text("Start the motor. After 5 seconds, start another motor.")
        rungs = result["program"]["rungs"]
        timer_rungs = [r for r in rungs if r["logic"].get("timer")]
        assert len(timer_rungs) >= 1
        assert timer_rungs[0]["logic"]["timer"]["preset"] == 5.0


class TestBothResolution:

    def test_both_pumps(self):
        """P2-T5: 'both pumps' resolves to PUMP_1 and PUMP_2."""
        result = process_text("Start both pumps and stop Pump 2 when Sensor 1 becomes active.")
        outs = _all_output_names(result)
        assert "PUMP_1" in outs
        assert "PUMP_2" in outs

    def test_both_sensors_as_inputs(self):
        """P2-T9: 'both sensors' resolves to SENSOR_1 and SENSOR_2 as inputs."""
        result = process_text("Activate both sensors and turn ON the pump.")
        ins = _all_input_names(result)
        assert "SENSOR_1" in ins
        assert "SENSOR_2" in ins

    def test_stop_both_with_emergency(self):
        """P2-T11: 'stop both' resolves to both MOTOR_1 and MOTOR_2."""
        result = process_text("Start Motor 1, then Motor 2. Stop both when the emergency stop is activated.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        ins = _all_input_names(result)
        assert "EMERGENCY_STOP" in ins


class TestCrossInstructionContext:

    def test_it_resolution_with_stop(self):
        """P2-T10: 'it' resolves to MOTOR_1, MOTOR_2 from separate sentence."""
        result = process_text("Start Motor 1. Turn it OFF when Sensor 1 activates. Keep Motor 2 running.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs

    def test_sequential_then_creates_rung(self):
        """P2-T11 extended: 'then Motor 2' in sequential context produces a rung."""
        result = process_text("Start Motor 1, then Motor 2. Stop both when the emergency stop is activated.")
        rungs = result["program"]["rungs"]
        all_rung_outputs = [o["name"] for r in rungs for o in r["outputs"]]
        assert "MOTOR_2" in all_rung_outputs

    def test_unnumbered_upgrade_across_instructions(self):
        """Plain device upgrades to _1 when numbered siblings exist in other instructions."""
        result = process_text("Start the pump. Start Pump 2 when Sensor 1 activates.")
        outs = _all_output_names(result)
        assert "PUMP_1" in outs
        assert "PUMP_2" in outs
        assert "PUMP" not in outs


# ============================================================
# PART N: Problem 3 – Relationship Extraction Engine
# ============================================================


def _graph_edges(result: dict) -> list[dict]:
    return result.get("relationship_graph", {}).get("edges", [])


def _graph_validation(result: dict) -> dict:
    return result.get("relationship_graph", {}).get("validation", {})


def _rung_timer(rung) -> dict | None:
    return rung.get("logic", {}).get("timer")


class TestSequentialRelationship:

    def test_then_keyword(self):
        """P3-T1: 'then' creates sequential relationship MOTOR_1 → MOTOR_2."""
        result = process_text("Start Motor 1, then start Motor 2.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        rung2 = result["program"]["rungs"][1]
        contacts = _rung_contacts(rung2)
        assert ("MOTOR_1", "NO") in contacts
        edges = _graph_edges(result)
        seq = [e for e in edges if e["type"] == "sequential"]
        assert len(seq) >= 1
        assert seq[0]["source"] == "MOTOR_1"
        assert seq[0]["target"] == "MOTOR_2"


class TestTemporalRelationship:

    def test_after_seconds(self):
        """P3-T2: 'After 5 seconds' creates temporal edge with TON timer."""
        result = process_text("Start Motor 1. After 5 seconds, start Motor 2.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        rung2 = result["program"]["rungs"][1]
        timer = _rung_timer(rung2)
        assert timer is not None
        assert timer["preset"] == 5.0
        edges = _graph_edges(result)
        temp = [e for e in edges if e["type"] == "temporal"]
        assert len(temp) >= 1
        assert temp[0]["timing"] == 5.0


class TestSimultaneousRelationship:

    def test_both_motors(self):
        """P3-T3: 'Start both motors' resolves to MOTOR_1, MOTOR_2 in parallel."""
        result = process_text("Start both motors simultaneously.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 2


class TestConditionalRelationship:

    def test_only_when(self):
        """P3-T4: 'only when Sensor 1 is active' creates conditional relationship."""
        result = process_text("Start Motor 2 only when Sensor 1 is active.")
        outs = _all_output_names(result)
        assert "MOTOR_2" in outs
        ins = _all_input_names(result)
        assert "SENSOR_1" in ins
        rung = result["program"]["rungs"][0]
        contacts = _rung_contacts(rung)
        assert ("SENSOR_1", "NO") in contacts
        edges = _graph_edges(result)
        cond = [e for e in edges if e["type"] == "conditional"]
        assert any(e["source"] == "SENSOR_1" and e["target"] == "MOTOR_2" for e in cond)


class TestANDCondition:

    def test_both_sensors_and(self):
        """P3-T5: 'both Sensor 1 and Sensor 2' creates AND (series contacts)."""
        result = process_text("Start the pump when both Sensor 1 and Sensor 2 are active.")
        ins = _all_input_names(result)
        assert "SENSOR_1" in ins
        assert "SENSOR_2" in ins
        rung = result["program"]["rungs"][0]
        contacts = _rung_contacts(rung)
        assert ("SENSOR_1", "NO") in contacts
        assert ("SENSOR_2", "NO") in contacts
        assert len(rung.get("branches", [])) == 0


class TestORCondition:

    def test_sensor_or_sensor(self):
        """P3-T6: 'Sensor 1 or Sensor 2' creates OR (parallel branches)."""
        result = process_text("Start the alarm when Sensor 1 or Sensor 2 becomes active.")
        ins = _all_input_names(result)
        assert "SENSOR_1" in ins
        assert "SENSOR_2" in ins
        rung = result["program"]["rungs"][0]
        branches = _rung_branches(rung)
        assert len(branches) >= 1


class TestConcurrentRelationship:

    def test_while_operates(self):
        """P3-T7: 'while Motor 2 operates' keeps Motor 1 running concurrently."""
        result = process_text("Keep Motor 1 running while Motor 2 operates.")
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        rung = result["program"]["rungs"][0]
        contacts = _rung_contacts(rung)
        assert ("MOTOR_2", "NO") in contacts
        edges = _graph_edges(result)
        conc = [e for e in edges if e["type"] == "concurrent"]
        assert len(conc) >= 1


class TestDependencyNCRelationship:

    def test_after_stops(self):
        """P3-T8: 'after Motor 1 stops' uses NC contact for dependency."""
        result = process_text("Start Motor 2 after Motor 1 stops.")
        outs = _all_output_names(result)
        assert "MOTOR_2" in outs
        rung = result["program"]["rungs"][0]
        contacts = _rung_contacts(rung)
        assert ("MOTOR_1", "NC") in contacts
        edges = _graph_edges(result)
        dep = [e for e in edges if e["contact_type"] == "NC"]
        assert any(e["source"] == "MOTOR_1" and e["target"] == "MOTOR_2" for e in dep)


class TestSelectiveStopGraph:

    def test_stop_one_keep_other(self):
        """P3-T9: Stop Motor 2 selectively, Motor 1 keeps running."""
        result = process_text("Stop Motor 2 when Sensor 1 activates, but keep Motor 1 running.")
        outs = _all_output_names(result)
        assert "MOTOR_2" in outs
        assert "MOTOR_1" in outs
        edges = _graph_edges(result)
        term = [e for e in edges if e["type"] == "termination"]
        assert any(e["source"] == "SENSOR_1" and e["target"] == "MOTOR_2" for e in term)


class TestMultiStepChain:

    def test_three_motor_chain(self):
        """P3-T10: Multi-step: M1 → 3s → M2, then 'once M2 stops' → 2s → M3."""
        result = process_text(
            "Start Motor 1. After 3 seconds, activate Motor 2. "
            "Once Motor 2 stops, wait 2 seconds and activate Motor 3."
        )
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        assert "MOTOR_3" in outs
        rungs = result["program"]["rungs"]
        assert len(rungs) == 3
        rung2 = rungs[1]
        t2 = _rung_timer(rung2)
        assert t2 is not None and t2["preset"] == 3.0
        rung3 = rungs[2]
        t3 = _rung_timer(rung3)
        assert t3 is not None and t3["preset"] == 2.0
        contacts3 = _rung_contacts(rung3)
        assert ("MOTOR_2", "NC") in contacts3
        edges = _graph_edges(result)
        temp = [e for e in edges if e["type"] == "temporal"]
        assert any(e["source"] == "MOTOR_1" and e["timing"] == 3.0 for e in temp)
        assert any(e["source"] == "MOTOR_2" and e["timing"] == 2.0 for e in temp)


class TestConveyorCylinder:

    def test_start_stop_and_activate(self):
        """P3-T11: Conveyor start/stop + cylinder activation on sensor."""
        result = process_text(
            "Start the conveyor when Start is pressed. "
            "Stop it when Sensor 1 detects a product and activate the cylinder."
        )
        outs = _all_output_names(result)
        assert "CONVEYOR" in outs
        assert "CYLINDER" in outs
        ins = _all_input_names(result)
        assert "START_BUTTON" in ins
        assert "SENSOR_1" in ins
        rungs = result["program"]["rungs"]
        assert len(rungs) >= 2


class TestEmergencyStopAll:

    def test_stop_all_motors(self):
        """P3-T12: 'Stop all motors' with emergency stop uses NC contact."""
        result = process_text("Stop all motors immediately when the emergency stop is activated.")
        ins = _all_input_names(result)
        assert "EMERGENCY_STOP" in ins
        rung = result["program"]["rungs"][0]
        contacts = _rung_contacts(rung)
        assert ("EMERGENCY_STOP", "NC") in contacts
        edges = _graph_edges(result)
        term = [e for e in edges if e["type"] == "termination"]
        assert len(term) >= 1


class TestRelationshipGraph:

    def test_graph_has_nodes_and_edges(self):
        """Graph is populated with nodes and edges for multi-instruction input."""
        result = process_text("Start Motor 1, then start Motor 2.")
        graph = result.get("relationship_graph", {})
        assert len(graph.get("nodes", [])) >= 2
        assert len(graph.get("edges", [])) >= 1

    def test_graph_valid_no_cycles(self):
        """Simple sequential graph has no invalid cycles."""
        result = process_text("Start Motor 1. After 5 seconds, start Motor 2.")
        graph = result.get("relationship_graph", {})
        assert len(graph.get("issues", [])) == 0

    def test_complex_timer_concurrent_stop(self):
        """P3-COMPLEX: Timer + concurrent + stop chain."""
        result = process_text(
            "Start Motor 1. After 5 seconds, activate Motor 2 while keeping Motor 1 running. "
            "When Sensor 1 detects an object, turn OFF Motor 2."
        )
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        ins = _all_input_names(result)
        assert "SENSOR_1" in ins
        edges = _graph_edges(result)
        types = {e["type"] for e in edges}
        assert "concurrent" in types or "conditional" in types
        assert "termination" in types

    def test_full_process_sequence(self):
        """P3-MULTI: Complete process with start/stop buttons and timer."""
        result = process_text(
            "Press Start to begin the process. Start Motor 1. After 5 seconds, start Motor 2. "
            "Keep both motors running. Stop both motors when Stop is pressed."
        )
        outs = _all_output_names(result)
        assert "MOTOR_1" in outs
        assert "MOTOR_2" in outs
        ins = _all_input_names(result)
        assert "START_BUTTON" in ins
        assert "STOP_BUTTON" in ins
        edges = _graph_edges(result)
        term = [e for e in edges if e["type"] == "termination"]
        assert len(term) >= 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
