"""Post-processing for speech-to-text: PLC vocabulary correction suggestions."""

from __future__ import annotations

import re
from difflib import get_close_matches

from .dictionary import INPUTS, OUTPUTS, ACTIONS_START, ACTIONS_STOP

# Whisper initial_prompt: natural sentences containing PLC technical vocabulary.
# Whisper uses this to bias its decoder toward domain-specific words.
WHISPER_PROMPT = (
    "Turn on the motor. Start the conveyor belt. Press the stop button. "
    "Activate the sensor. Release the start button. Deactivate the relay. "
    "The safety interlock is engaged. Set the timer to five seconds. "
    "Counter preset is ten. Emergency stop activated. Keep running. "
    "Switch on the pump. Turn off the heater. Pressing the push button. "
    "The proximity sensor detects the part. The motor should continue running. "
    "Start the motor after a delay. Stop the motor when the limit switch is activated. "
    "The overload relay has tripped. Open the solenoid valve. "
    "The temperature sensor reads high. The pressure switch is active."
)

# Build a flat vocabulary set from all PLC dictionaries.
_PLC_WORDS: set[str] = set()

for _synonyms in INPUTS.values():
    for _syn in _synonyms:
        _PLC_WORDS.update(_syn.split())
for _synonyms in OUTPUTS.values():
    for _syn in _synonyms:
        _PLC_WORDS.update(_syn.split())
for _phrase in ACTIONS_START + ACTIONS_STOP:
    _PLC_WORDS.update(_phrase.split())

_PLC_WORDS.update({
    "turn", "start", "stop", "motor", "conveyor", "sensor", "relay",
    "timer", "counter", "activate", "deactivate", "release", "releasing",
    "press", "pressing", "pressed", "switch", "interlock", "latching",
    "latch", "emergency", "pump", "heater", "fan", "alarm", "button",
    "valve", "solenoid", "overload", "proximity", "temperature",
    "pressure", "level", "indicator", "lamp", "light", "coil",
    "contact", "normally", "open", "closed", "energize", "energized",
    "circuit", "running", "holding", "seal", "maintaining",
})

# Common phonetic misrecognitions: whisper_output → intended_word.
# Only used as a secondary signal alongside edit-distance matching.
_KNOWN_MISRECOGNITIONS: dict[str, str] = {
    "tan": "turn",
    "tarn": "turn",
    "torn": "turn",
    "ton": "turn",
    "stall": "start",
    "stat": "start",
    "top": "stop",
    "shop": "stop",
    "muter": "motor",
    "moter": "motor",
    "motto": "motor",
    "censor": "sensor",
    "censored": "sensor",
    "convey": "conveyor",
    "reel": "relay",
    "rely": "relay",
    "relaxing": "releasing",
    "facing": "releasing",
    "placing": "releasing",
    "racing": "releasing",
    "pricing": "pressing",
    "dressing": "pressing",
    "blessing": "pressing",
    "matching": "latching",
    "catching": "latching",
    "batching": "latching",
    "convair": "conveyor",
    "sole annoyed": "solenoid",
}

_COMMON_ENGLISH: set[str] = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "shall",
    "should", "may", "might", "must", "can", "could", "need", "dare",
    "to", "of", "in", "for", "on", "with", "at", "by", "from", "as",
    "into", "through", "during", "before", "after", "above", "below",
    "between", "out", "off", "over", "under", "again", "further", "then",
    "once", "here", "there", "when", "where", "why", "how", "all", "each",
    "every", "both", "few", "more", "most", "other", "some", "such", "no",
    "nor", "not", "only", "own", "same", "so", "than", "too", "very",
    "just", "because", "but", "and", "or", "if", "while", "about", "up",
    "that", "this", "these", "those", "it", "its", "what", "which", "who",
    "whom", "their", "them", "they", "we", "you", "your", "he", "she",
    "him", "her", "his", "my", "me", "our", "us", "i", "also", "still",
    "already", "always", "never", "often", "even", "much", "many", "well",
    "back", "long", "right", "left", "good", "new", "old", "big", "high",
    "low", "last", "first", "next", "great", "little", "set", "get",
    "make", "like", "time", "way", "look", "use", "come", "take", "give",
    "say", "see", "know", "go", "think", "find", "tell", "ask", "work",
    "seem", "feel", "try", "leave", "call", "keep", "let", "begin", "show",
    "hear", "play", "run", "move", "live", "believe", "bring", "happen",
    "write", "provide", "sit", "stand", "lose", "pay", "meet", "include",
    "continue", "put", "learn", "change", "lead", "understand", "watch",
    "follow", "create", "speak", "read", "allow", "add", "spend", "grow",
    "win", "teach", "buy", "want", "water", "place", "part", "face",
    "unit", "power", "system", "hand", "line", "point", "home", "end",
    "head", "real", "issue", "side",
}

PLC_VOCAB_LIST = sorted(_PLC_WORDS)


def suggest_corrections(text: str) -> dict:
    """Analyze transcription and suggest corrections for likely misrecognized PLC words.

    Returns:
        {
            "corrected_text": str,       # text with suggestions applied
            "corrections": [             # list of individual corrections
                {"original": str, "suggested": str, "position": int}
            ],
            "has_corrections": bool
        }
    """
    words = re.findall(r"\S+", text)
    positions = [m.start() for m in re.finditer(r"\S+", text)]
    corrections: list[dict] = []
    result_words = list(words)

    for i, word in enumerate(words):
        clean = re.sub(r"[^\w]", "", word).lower()
        if not clean or len(clean) < 3:
            continue

        if clean in _PLC_WORDS or clean in _COMMON_ENGLISH:
            continue

        suggestion = _find_suggestion(clean)
        if suggestion and suggestion != clean:
            corrected_word = _replace_preserving_case(word, clean, suggestion)
            corrections.append({
                "original": word,
                "suggested": corrected_word,
                "position": positions[i],
            })
            result_words[i] = corrected_word

    corrected_text = text
    for corr in reversed(corrections):
        pos = corr["position"]
        orig_len = len(corr["original"])
        corrected_text = corrected_text[:pos] + corr["suggested"] + corrected_text[pos + orig_len:]

    return {
        "corrected_text": corrected_text,
        "corrections": corrections,
        "has_corrections": len(corrections) > 0,
    }


def _find_suggestion(word: str) -> str | None:
    """Find the best PLC vocabulary match for a misrecognized word."""
    if word in _PLC_WORDS or word in _COMMON_ENGLISH:
        return None

    if word in _KNOWN_MISRECOGNITIONS:
        return _KNOWN_MISRECOGNITIONS[word]

    matches = get_close_matches(word, PLC_VOCAB_LIST, n=1, cutoff=0.7)
    if matches and matches[0] != word:
        return matches[0]

    return None


def _replace_preserving_case(original: str, old_clean: str, new_word: str) -> str:
    """Replace the word while trying to preserve the original casing."""
    stripped = re.sub(r"[^\w]", "", original)
    prefix = original[:original.find(stripped[0])] if stripped else ""
    suffix = original[original.rfind(stripped[-1]) + 1:] if stripped else ""

    if stripped.isupper():
        return prefix + new_word.upper() + suffix
    if stripped[0].isupper():
        return prefix + new_word.capitalize() + suffix
    return prefix + new_word.lower() + suffix
