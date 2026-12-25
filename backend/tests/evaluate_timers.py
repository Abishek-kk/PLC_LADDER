"""Runs the ladders generated for `timer_dataset.txt` and compares their outputs with the expected behaviour over time.

    python tests/evaluate_timers.py [section letters]
"""

import re
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]

from ladder_reader import Program  # noqa: E402

NAMES = {"START": "START_BUTTON", "STOP": "STOP_BUTTON", "RESET": "RESET_BUTTON", "LAMP": "INDICATOR_LAMP",
         "BLOWER": "FAN", "VALVE": "SOLENOID"}


def full_name(name: str) -> str:
    return NAMES.get(name) or re.sub(r"^LAMP_", "INDICATOR_LAMP_", re.sub(r"^S(\d)$", r"SENSOR_\1", name))


def read(text: str) -> list[tuple[str, str, list[str]]]:
    """(section, instructions, expectations)"""
    cases, section = [], ""
    for line in text.splitlines():
        if line.startswith("["):
            section = line[1]
        elif line.startswith("> "):
            cases.append((section, line[2:], []))
        elif line.startswith("  "):
            cases[-1][2].extend(part.strip() for part in line.split(";"))
    return cases


def check(text: str, expected: list[str], latching: str = "SEAL_IN") -> str:
    """What is wrong, or nothing."""
    plc = Program(text, latching)
    result = plc.result
    withheld = result["ir_validation"]["withheld"]
    driven = {o["name"] for r in result["program"]["rungs"] for o in r["outputs"]}
    if expected[0].startswith("refuse"):
        wanted = [full_name(n) for n in expected[0].split()[1:]]
        if not any(i["severity"] == "error" for i in result["program"]["issues"]):
            return "accepted without an error"
        return f"generated a rung for {', '.join(driven)}" if driven & set(wanted) or wanted == ["COUNTER"] and driven else ""
    if withheld:
        return "REFUSED: " + "; ".join(f"{d}: {r}" for d, r in withheld.items())
    if not driven:
        return "REFUSED: no rungs"
    plc.run()
    for i, part in enumerate(expected, 1):
        inputs, _, outputs = part.partition("=>")
        on = plc.run()
        for word in inputs.split():
            if word[0] in "+-":
                on = plc.run(**{full_name(word[1:]): word[0] == "+"})
            elif "!" in word:
                name, _, times = word.partition("!")
                for _ in range(int(times[1:] or 1)):
                    on = plc.press(full_name(name))
            else:
                on = plc.run(float(word))
        wanted = {full_name(n) for n in outputs.split() if n != "-"}
        if on != wanted:
            return f"after part {i} ({part}): {', '.join(sorted(on)) or 'nothing'} is on"
    return ""


def main() -> None:
    cases = read(Path(__file__).with_name("timer_dataset.txt").read_text(encoding="utf-8"))
    chosen = "".join(sys.argv[1:]).upper()
    score: dict[str, list[int]] = {}
    for section, text, expected in cases:
        if chosen and section not in chosen:
            continue
        try:
            fault = check(text, expected)
        except Exception as problem:  # a crash counts as a wrong answer, and the run goes on
            fault = f"{type(problem).__name__}: {str(problem)[:200]}"
        right, refused, wrong = score.setdefault(section, [0, 0, 0])
        score[section] = [right + (not fault), refused + fault.startswith("REFUSED"), wrong + bool(fault and not fault.startswith("REFUSED"))]
        if fault:
            print(f"[{section}] {text}\n    {fault[:400]}")
    for section, (right, refused, wrong) in score.items():
        print(f"{section}: {right} correct, {refused} refused although possible, {wrong} wrong")
    print("total: " + ", ".join(f"{sum(s[i] for s in score.values())} {w}" for i, w in enumerate(("correct", "refused", "wrong"))))


if __name__ == "__main__":
    main()
