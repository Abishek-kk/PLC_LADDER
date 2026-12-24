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

    def test_start_stop_pair_no_latch(self):
        text = "Turn ON the motor when Start is pressed. Turn OFF the motor when Stop is pressed."
        rung = _get_rung(text)
        assert rung["logic"]["latching"] is False
        assert _rung_branches(rung) == []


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


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
