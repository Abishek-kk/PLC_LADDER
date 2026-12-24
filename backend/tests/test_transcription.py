"""Tests for plc.transcription – PLC vocabulary correction."""

import sys
sys.path.insert(0, ".")

import pytest
from plc.transcription import (
    suggest_corrections,
    _find_suggestion,
    _replace_preserving_case,
    WHISPER_PROMPT,
    PLC_VOCAB_LIST,
    _PLC_WORDS,
    _KNOWN_MISRECOGNITIONS,
    _COMMON_ENGLISH,
)


class TestSuggestCorrections:
    def test_no_corrections_needed(self):
        result = suggest_corrections("Turn on the motor")
        assert result["has_corrections"] is False
        assert result["corrections"] == []
        assert result["corrected_text"] == "Turn on the motor"

    def test_known_misrecognition_tan_to_turn(self):
        result = suggest_corrections("Tan on the motor")
        assert result["has_corrections"] is True
        assert len(result["corrections"]) == 1
        assert result["corrections"][0]["original"] == "Tan"
        assert result["corrections"][0]["suggested"] == "Turn"
        assert result["corrected_text"] == "Turn on the motor"

    def test_known_misrecognition_muter_to_motor(self):
        result = suggest_corrections("Turn on the muter")
        assert result["has_corrections"] is True
        assert result["corrections"][0]["suggested"] == "motor"

    def test_known_misrecognition_facing_to_releasing(self):
        result = suggest_corrections("facing the start button")
        assert result["has_corrections"] is True
        corr = result["corrections"][0]
        assert corr["suggested"] == "releasing"

    def test_known_misrecognition_matching_to_latching(self):
        result = suggest_corrections("use matching circuit")
        assert result["has_corrections"] is True
        assert result["corrections"][0]["suggested"] == "latching"

    def test_multiple_corrections(self):
        result = suggest_corrections("Tan on the muter")
        assert result["has_corrections"] is True
        assert len(result["corrections"]) == 2
        assert result["corrected_text"] == "Turn on the motor"

    def test_preserves_correct_words(self):
        result = suggest_corrections("Press the start button to activate the motor")
        assert result["has_corrections"] is False
        assert result["corrected_text"] == "Press the start button to activate the motor"

    def test_short_words_skipped(self):
        result = suggest_corrections("a on to")
        assert result["has_corrections"] is False

    def test_common_english_not_corrected(self):
        result = suggest_corrections("after the water is running")
        words_corrected = [c["original"].lower() for c in result["corrections"]]
        assert "after" not in words_corrected
        assert "water" not in words_corrected

    def test_empty_string(self):
        result = suggest_corrections("")
        assert result["has_corrections"] is False
        assert result["corrected_text"] == ""

    def test_position_tracking(self):
        result = suggest_corrections("Tan on the motor")
        assert result["corrections"][0]["position"] == 0

    def test_position_mid_sentence(self):
        result = suggest_corrections("Press the muter button")
        corr = [c for c in result["corrections"] if c["suggested"] == "motor"]
        assert len(corr) == 1
        assert corr[0]["position"] == len("Press the ")

    def test_punctuation_preserved(self):
        result = suggest_corrections("Tan, on the muter.")
        assert result["has_corrections"] is True
        assert "Turn," in result["corrected_text"]
        assert "motor." in result["corrected_text"]


class TestFindSuggestion:
    def test_exact_known_misrecognition(self):
        assert _find_suggestion("tan") == "turn"
        assert _find_suggestion("muter") == "motor"
        assert _find_suggestion("censor") == "sensor"

    def test_fuzzy_match(self):
        suggestion = _find_suggestion("mottor")
        assert suggestion is not None

    def test_no_match_for_unrelated(self):
        assert _find_suggestion("elephant") is None

    def test_known_plc_words_not_suggested(self):
        assert _find_suggestion("motor") is None
        assert _find_suggestion("sensor") is None
        assert _find_suggestion("relay") is None

    def test_common_english_not_suggested(self):
        assert _find_suggestion("after") is None
        assert _find_suggestion("water") is None
        assert _find_suggestion("place") is None


class TestReplacePreservingCase:
    def test_uppercase_preserved(self):
        result = _replace_preserving_case("TAN", "tan", "turn")
        assert result == "TURN"

    def test_title_case_preserved(self):
        result = _replace_preserving_case("Tan", "tan", "turn")
        assert result == "Turn"

    def test_lowercase_preserved(self):
        result = _replace_preserving_case("tan", "tan", "turn")
        assert result == "turn"

    def test_punctuation_kept(self):
        result = _replace_preserving_case("tan,", "tan", "turn")
        assert result == "turn,"

    def test_leading_punctuation(self):
        result = _replace_preserving_case("(tan)", "tan", "turn")
        assert result == "(turn)"


class TestVocabulary:
    def test_whisper_prompt_not_empty(self):
        assert len(WHISPER_PROMPT) > 50

    def test_whisper_prompt_contains_key_terms(self):
        for term in ["motor", "sensor", "relay", "button", "timer", "conveyor"]:
            assert term in WHISPER_PROMPT.lower()

    def test_plc_vocab_list_sorted(self):
        assert PLC_VOCAB_LIST == sorted(PLC_VOCAB_LIST)

    def test_core_words_in_vocabulary(self):
        core = {"motor", "sensor", "relay", "button", "timer", "counter",
                "switch", "pump", "heater", "fan", "alarm", "valve"}
        assert core.issubset(_PLC_WORDS)

    def test_known_misrecognitions_all_map_to_vocab(self):
        for target in _KNOWN_MISRECOGNITIONS.values():
            words = target.split()
            for w in words:
                assert w in _PLC_WORDS, f"misrecognition target '{target}' (word '{w}') not in PLC vocab"

    def test_known_misrecognitions_keys_not_plc_words(self):
        for key in _KNOWN_MISRECOGNITIONS:
            if key in _PLC_WORDS:
                pytest.fail(f"misrecognition key '{key}' is already in PLC vocab — it won't trigger")


class TestKnownMisrecognitions:
    @pytest.mark.parametrize("misheard,expected", [
        ("tan", "turn"),
        ("tarn", "turn"),
        ("torn", "turn"),
        ("stall", "start"),
        ("top", "stop"),
        ("shop", "stop"),
        ("muter", "motor"),
        ("moter", "motor"),
        ("censor", "sensor"),
        ("relaxing", "releasing"),
        ("facing", "releasing"),
        ("pricing", "pressing"),
        ("matching", "latching"),
        ("catching", "latching"),
    ])
    def test_known_pair(self, misheard, expected):
        result = suggest_corrections(f"the {misheard} is active")
        assert result["has_corrections"] is True
        assert any(c["suggested"].lower() == expected for c in result["corrections"])
