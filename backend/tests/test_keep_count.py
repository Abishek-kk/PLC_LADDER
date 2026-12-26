"""'The Stop button stops everything but keeps the count': the outputs go off, and the next start goes on from the same count.

Inside of a sequence a step counts from zero, so the count was refused there until now. Every ladder here runs in the simulator, in both styles:
no PLC is involved.
"""

import pytest

from plc.pipeline import process_text
from plc.expressions import Device, StepActive
from plc.restart_grammar import read_kept_count
from ladder_reader import Program
from test_boolean_logic import checked_equations, on_target
from test_incomplete import told
from test_ir import messages
from test_semantic_rules import style  # noqa: F401 - a fixture

BATCH = ("Press Start to run the conveyor. Count each bottle detected by the bottle sensor. After 3 bottles, stop the conveyor{lamp}. "
         "When Reset is pressed, reset the count{off}. ")
KEEP = "The Stop button stops everything but keeps the count."
FREE = BATCH.format(lamp="", off="") + KEEP
LINE = BATCH.format(lamp=" and turn on the lamp", off=" and turn off the lamp") + KEEP
PUSH = ("Press Start to start the conveyor. After Sensor 1 has counted 3 boxes, stop the conveyor and extend the cylinder. After 4 seconds, retract "
        "the cylinder. ")
CYCLE = PUSH + "Repeat the cycle until Stop is pressed. Stop keeps the count."
CONVEYOR, LAMP, CYLINDER = {"CONVEYOR"}, {"INDICATOR_LAMP"}, {"CYLINDER"}


def count(plc: Program, counter: str = "CTR1") -> int:
    return plc.pins(counter)["CV"]


def never_on(plc: Program, output: str, scans: int = 10, **signals: bool) -> bool:
    return not any(output in plc.scan(0.01, **signals)[1] for _ in range(scans))


# ── Inside of a sequence ──

def test_a_batch_goes_on_after_a_stop(style):
    plc = Program(LINE, style)
    assert plc.press("START_BUTTON") == CONVEYOR
    assert [plc.press("SENSOR") for _ in range(2)] == [CONVEYOR] * 2 and count(plc) == 2
    assert plc.press("STOP_BUTTON") == set() and plc.run(30) == set() and count(plc) == 2
    assert plc.press("START_BUTTON") == CONVEYOR and count(plc) == 2
    assert plc.press("SENSOR") == LAMP and count(plc) == 3


@pytest.mark.parametrize("stops", range(1, 5))
def test_every_bottle_counts_once_however_often_the_line_stops(style, stops):
    plc = Program(LINE.replace("3 bottles", "5 bottles"), style)
    for bottle in range(1, 6):
        assert plc.press("START_BUTTON") == CONVEYOR
        assert plc.press("SENSOR") == (LAMP if bottle == 5 else CONVEYOR) and count(plc) == bottle
        if bottle <= stops:
            assert plc.press("STOP_BUTTON") == set() and count(plc) == bottle


def test_a_bottle_that_stands_at_the_sensor_during_the_stop_counts_once(style):
    plc = Program(LINE, style)
    plc.press("START_BUTTON")
    assert plc.run(1, SENSOR=True) == CONVEYOR and count(plc) == 1
    assert plc.press("STOP_BUTTON") == set() and plc.run(5) == set()
    assert plc.press("START_BUTTON") == CONVEYOR and plc.run(1) == CONVEYOR and count(plc) == 1
    assert plc.run(1, SENSOR=False) == CONVEYOR and count(plc) == 1


def test_a_bottle_that_rolls_on_to_the_sensor_after_the_stop_is_counted(style):
    plc = Program(LINE, style)
    plc.press("START_BUTTON")
    plc.press("SENSOR"), plc.press("STOP_BUTTON")
    assert plc.press("SENSOR") == set() and count(plc) == 2
    assert plc.press("START_BUTTON") == CONVEYOR and plc.press("SENSOR") == LAMP


def test_the_conveyor_does_not_move_again_when_the_batch_is_complete(style):
    """The count is reached, so after Stop and Start the lamp comes on again and no fourth bottle is moved, in no single scan."""
    plc = Program(LINE, style)
    plc.press("START_BUTTON")
    for _ in range(3):
        plc.press("SENSOR")
    assert plc.run(1) == LAMP and plc.press("STOP_BUTTON") == set() and count(plc) == 3
    assert never_on(plc, "CONVEYOR", START_BUTTON=True) and never_on(plc, "CONVEYOR", START_BUTTON=False) and plc.run(1) == LAMP


def test_reset_begins_a_new_batch(style):
    plc = Program(LINE, style)
    plc.press("START_BUTTON")
    for _ in range(3):
        plc.press("SENSOR")
    assert plc.press("RESET_BUTTON") == set() and count(plc) == 0
    assert plc.press("START_BUTTON") == CONVEYOR
    assert [plc.press("SENSOR") for _ in range(3)] == [CONVEYOR, CONVEYOR, LAMP]


def test_reset_after_a_stop_begins_a_new_batch(style):
    plc = Program(LINE, style)
    plc.press("START_BUTTON")
    for button in ("SENSOR", "SENSOR", "STOP_BUTTON", "RESET_BUTTON"):
        plc.press(button)
    assert count(plc) == 0 and plc.press("START_BUTTON") == CONVEYOR
    assert [plc.press("SENSOR") for _ in range(3)] == [CONVEYOR, CONVEYOR, LAMP]


def test_a_start_button_that_is_held_during_the_stop_starts_nothing(style):
    plc = Program(LINE, style)
    plc.run(1, START_BUTTON=True), plc.press("SENSOR")
    assert plc.press("STOP_BUTTON") == set() and plc.run(5) == set() and count(plc) == 1
    plc.run(1, START_BUTTON=False)
    assert plc.press("START_BUTTON") == CONVEYOR and count(plc) == 1


def test_without_the_rule_a_stop_forgets_the_count(style):
    plc = Program(LINE.replace(" but keeps the count", ""), style)
    for button in ("START_BUTTON", "SENSOR", "SENSOR", "STOP_BUTTON", "START_BUTTON"):
        plc.press(button)
    assert count(plc) == 0 and [plc.press("SENSOR") for _ in range(3)] == [CONVEYOR, CONVEYOR, LAMP]


def test_a_down_counter_goes_on_from_where_it_was(style):
    plc = Program("Press Start to start the conveyor. Start with a count of 3 and subtract one for each box at Sensor 1. When the count reaches zero, "
                  f"stop the conveyor and turn on the lamp. {KEEP} Reset resets the count.", style)
    assert plc.run(1) == set() and plc.press("START_BUTTON") == CONVEYOR and count(plc) == 3
    assert plc.press("SENSOR_1") == CONVEYOR and plc.press("STOP_BUTTON") == set() and count(plc) == 2
    assert plc.press("START_BUTTON") == CONVEYOR and plc.press("SENSOR_1") == CONVEYOR and plc.press("SENSOR_1") == LAMP
    assert plc.press("STOP_BUTTON") == set() and plc.press("RESET_BUTTON") == set() and count(plc) == 3


# ── A cycle: the count begins again with it ──

def test_the_next_cycle_counts_from_zero(style):
    plc = Program(CYCLE, style)
    assert plc.press("START_BUTTON") == CONVEYOR
    for _ in range(3):
        assert [plc.press("SENSOR_1") for _ in range(3)] == [CONVEYOR, CONVEYOR, CYLINDER]
        assert plc.run(3) == CYLINDER and plc.run(1.5) == CONVEYOR and count(plc) == 0


def test_a_cycle_goes_on_after_a_stop(style):
    plc = Program(CYCLE, style)
    for button in ("START_BUTTON", "SENSOR_1", "SENSOR_1", "STOP_BUTTON"):
        plc.press(button)
    assert count(plc) == 2 and plc.press("START_BUTTON") == CONVEYOR and plc.press("SENSOR_1") == CYLINDER
    assert plc.run(5) == CONVEYOR and count(plc) == 0
    assert [plc.press("SENSOR_1") for _ in range(3)] == [CONVEYOR, CONVEYOR, CYLINDER]


def test_a_push_that_was_interrupted_is_done_again(style):
    """The three boxes still wait in front of the cylinder: the conveyor must not bring a fourth one."""
    plc = Program(CYCLE, style)
    plc.press("START_BUTTON")
    for _ in range(3):
        plc.press("SENSOR_1")
    assert plc.run(2) == CYLINDER and plc.press("STOP_BUTTON") == set() and count(plc) == 3
    assert never_on(plc, "CONVEYOR", START_BUTTON=True) and never_on(plc, "CONVEYOR", START_BUTTON=False)
    assert plc.run(3) == CYLINDER and plc.run(1.5) == CONVEYOR and count(plc) == 0


def test_nothing_says_what_resets_the_count(style):
    plc = Program(PUSH + KEEP, style)
    assert "because nothing says what resets it" in messages(plc.result, "warning")
    for button in ("START_BUTTON", "SENSOR_1", "STOP_BUTTON", "START_BUTTON", "SENSOR_1"):
        plc.press(button)
    assert count(plc) == 2 and plc.press("SENSOR_1") == CYLINDER
    assert plc.run(5) == set() and count(plc) == 0
    assert plc.press("START_BUTTON") == CONVEYOR and [plc.press("SENSOR_1") for _ in range(3)] == [CONVEYOR, CONVEYOR, CYLINDER]


def test_a_count_in_a_later_step_goes_on_after_a_stop(style):
    plc = Program("Press Start to extend the cylinder. After 2 seconds, retract the cylinder and run the conveyor. After Sensor 1 has counted 3 boxes, stop "
                  "the conveyor. Repeat the cycle until Stop is pressed. Stop keeps the count.", style)
    assert plc.press("START_BUTTON") == CYLINDER and plc.run(2.5) == CONVEYOR
    assert [plc.press("SENSOR_1") for _ in range(2)] == [CONVEYOR] * 2 and plc.press("STOP_BUTTON") == set() and count(plc) == 2
    assert plc.press("START_BUTTON") == CYLINDER and plc.run(2.5) == CONVEYOR and count(plc) == 2
    assert plc.press("SENSOR_1") == CYLINDER and count(plc) == 0  # the third box ends the cycle, and the next one begins
    assert plc.run(2.5) == CONVEYOR and [plc.press("SENSOR_1") for _ in range(3)] == [CONVEYOR, CONVEYOR, CYLINDER]


def test_a_sequence_that_a_sensor_starts_keeps_its_count(style):
    plc = Program("When Sensor 2 is active, run the conveyor. After Sensor 1 has counted 3 boxes, stop the conveyor and turn on the lamp. "
                  "Stop stops everything but keeps the count. Reset clears the count.", style)
    assert plc.press("SENSOR_2") == CONVEYOR and plc.press("SENSOR_1") == CONVEYOR and plc.press("SENSOR_1") == CONVEYOR
    assert plc.press("STOP_BUTTON") == set() and plc.run(5) == set() and count(plc) == 2
    assert plc.press("SENSOR_2") == CONVEYOR and plc.press("SENSOR_1") == LAMP
    assert plc.press("STOP_BUTTON") == set() and plc.press("RESET_BUTTON") == set() and count(plc) == 0 and plc.press("SENSOR_2") == CONVEYOR


# ── Outside of a sequence ──

def test_a_count_of_its_own_is_kept(style):
    plc = Program(FREE, style)
    for button in ("START_BUTTON", "SENSOR", "SENSOR", "STOP_BUTTON"):
        plc.press(button)
    assert count(plc) == 2 and plc.press("START_BUTTON") == CONVEYOR and plc.press("SENSOR") == set()
    assert plc.press("START_BUTTON") == set()  # the batch is complete until Reset
    assert plc.press("RESET_BUTTON") == set() and count(plc) == 0 and plc.press("START_BUTTON") == CONVEYOR


TWO = ("Press Start to run the conveyor. Count the boxes with Sensor 1. Count the bottles with Sensor 2. After 3 bottles, turn on Lamp 1. "
       "After 5 boxes, turn on Lamp 2. {} Reset the counts when Reset is pressed.")


@pytest.mark.parametrize("rule", ["Stop stops everything but keeps both counts.", "Stop stops everything but keeps the counts."])
def test_two_counts_are_kept(style, rule):
    plc = Program(TWO.format(rule), style)
    for button in ("START_BUTTON", "SENSOR_1", "SENSOR_2", "SENSOR_2", "STOP_BUTTON"):
        plc.press(button)
    assert (count(plc), count(plc, "CTR2")) == (2, 1)
    assert plc.press("START_BUTTON") == CONVEYOR and plc.press("SENSOR_2") == {"CONVEYOR", "INDICATOR_LAMP_1"}
    plc.press("RESET_BUTTON")
    assert (count(plc), count(plc, "CTR2")) == (0, 0)


@pytest.mark.parametrize("rule, button", [("Only Reset Button 2 clears the count. Press Reset Button 1 to reset everything.", "RESET_BUTTON_2"),
                                          ("Only button 3 clears the count. Press Reset to reset everything.", "PUSH_BUTTON_3")])
def test_only_the_named_button_sets_the_count_back(style, rule, button):
    plc = Program(BATCH.format(lamp="", off="").replace("When Reset is pressed, reset the count. ", "") + "Press Stop to stop everything. " + rule, style)
    for other in ("START_BUTTON", "SENSOR", "SENSOR", "STOP_BUTTON", "RESET_BUTTON", "RESET_BUTTON_1"):
        plc.press(other)
    assert count(plc) == 2 and plc.press(button) == set() and count(plc) == 0


def test_which_of_two_counts_is_meant_has_to_be_said():
    assert "more than one count" in told(process_text(TWO.format("Stop stops everything but keeps the count.")))


# ── Ways to say it ──

STOPPED = "Press Stop to stop everything. "
WAYS = [
    KEEP,
    "Press Stop to stop the conveyor and keep the count.",
    STOPPED + "The count stays.",
    "Press Stop to stop everything without resetting the count.",
    STOPPED + "Stop does not reset the count.",
    STOPPED + "Stop must not clear the counter.",
    STOPPED + "The count is kept.",
    STOPPED + "The count is kept when Stop is pressed.",
    STOPPED + "The counter keeps its value.",
    STOPPED + "Keep the count when Stop is pressed.",
    STOPPED + "Do not lose the count.",
    STOPPED + "After a new start, the count continues where it was.",
    STOPPED + "The count goes on after the next Start.",
    "When Stop is pressed, stop the conveyor but remember the count.",
    "When Stop is pressed, stop everything but do not reset the count.",
    "When Stop is pressed, stop everything but hold the count.",
    "If Stop is pressed, stop everything and save the count.",
    STOPPED + "Only Reset clears the count.",
    STOPPED + "Stopping does not affect the count.",
    "Press Stop to stop everything but the count stays as it is.",
    "The Stop button stops everything, the count is unchanged.",
    "The Stop button stops everything while keeping the count.",
    "The Stop button stops everything and retains the counter value.",
    STOPPED + "Keep the bottle count.",
    STOPPED + "The count can only be cleared by Reset.",
    "Press Stop to stop everything and keep the count until Reset is pressed.",
]


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("text", [FREE, LINE], ids=["outside", "inside"])
def test_every_wording_keeps_the_count(text, way):
    plc = Program(text.replace(KEEP, way))
    for button in ("START_BUTTON", "SENSOR", "SENSOR", "STOP_BUTTON"):
        plc.press(button)
    assert count(plc) == 2 and plc.run(1) == set() and plc.press("START_BUTTON") == CONVEYOR
    assert plc.press("SENSOR") == (LAMP if text is LINE else set())


@pytest.mark.parametrize("sentence", ["Keep count of the boxes", "Count the bottles", "Stop the conveyor", "Keep the conveyor running", "Keep the lamp on after a stop",
                                      "After the count is reached, stop the conveyor", "Keep counting boxes until Stop is pressed"])
def test_other_sentences_are_not_taken_for_the_rule(sentence):
    assert read_kept_count(sentence.lower()) is None


# ── What contradicts it is refused ──

@pytest.mark.parametrize("text, words", [
    (LINE.replace(KEEP, "When Stop is pressed, stop everything and reset the count. Stop keeps the count."), "count"),
    (LINE.replace("When Reset is pressed, reset the count and turn off the lamp.", "Reset the count when the conveyor stops."), "count"),
    (CYCLE + " Only Reset clears the count.", "only a reset may set the count of 3 back"),
    (LINE + " Only Reset clears the count. Reset the count when Sensor 5 is active.", "count"),
    ("Press Start to run the conveyor. After Sensor 1 has counted 3 boxes, stop the conveyor and extend the cylinder. After another 2 boxes, retract the "
     "cylinder and turn on the lamp. " + KEEP, "'another 2 boxes' begins a new count with its step"),
    ("Press Start to run the conveyor. " + KEEP, "count"),
], ids=["reset by the same stop", "reset by the stopped conveyor", "a cycle needs its own reset", "only one reset", "another", "nothing is counted"])
def test_a_contradiction_is_refused(text, words):
    result = process_text(text)
    assert result["ir_validation"]["status"] != "valid" and words in told(result), told(result)


# ── What the user is told ──

def test_the_user_is_told_what_happens_to_the_count():
    said = messages(process_text(LINE), "warning")
    assert "the count of 3 stays as it is after a stop" in said and "'RESET_BUTTON ON'" in said and "begins at zero each time" not in said
    assert "during other steps, or while the sequence is stopped, is counted as well" in str(process_text(LINE)["program"]["issues"])
    assert "each time the cycle begins again" in messages(process_text(CYCLE), "warning")
    assert "stays there during that step, because nothing says what resets it" in messages(process_text(PUSH + KEEP), "warning")


def test_the_table_and_the_steps_say_the_same():
    result = process_text(LINE)
    row, = result["timers_counters"]
    assert "does not change the count" in row["interruption"] and "RESET_BUTTON" in row["interruption"]
    step = result["ir"]["sequences"][0]["steps"][0] if result["ir"].get("sequences") else result["sequences"][0]["steps"][0]
    assert "the count is kept" in step["on_stop"]


# ── What sets a count back at an event does it once ──

RUNS = "Press Start to run the conveyor. Press Stop to stop the conveyor. Count each box detected by Sensor 1. After 5 boxes, turn on the lamp. "


@pytest.mark.parametrize("reset, resting", [("When Sensor 2 detects a pallet, reset the count.", False), ("Reset the count when Sensor 2 turns on.", False),
                                           ("Reset the count when Sensor 2 turns off.", True)])
def test_a_pallet_that_stays_does_not_hold_the_count_at_zero(style, reset, resting):
    plc = Program(RUNS + reset, style)
    plc.run(1, SENSOR_2=resting), plc.press("START_BUTTON")
    plc.press("SENSOR_1"), plc.press("SENSOR_1")
    assert count(plc) == 2 and plc.run(1, SENSOR_2=not resting) == CONVEYOR and count(plc) == 0
    assert [plc.press("SENSOR_1") for _ in range(5)] == [CONVEYOR] * 4 + [CONVEYOR | LAMP]


MOTOR = ("Press Start 1 to run Motor 1. Press Stop to stop everything. Press Start 2 to run the conveyor. Count each box detected by Sensor 1. "
         "After 5 boxes, turn on the lamp. ")


@pytest.mark.parametrize("event", ["starts", "stops"])
def test_a_count_that_an_output_would_hold_at_zero_is_refused(event):
    assert "held at zero" in told(process_text(MOTOR + f"Reset the count when Motor 1 {event}."))


@pytest.mark.parametrize("words", ["Press Reset to reset everything.", "Reset clears everything.", "When Reset is pressed, reset the sequence.",
                                   "When Reset is pressed, reset the counter."])
def test_reset_everything_is_also_the_count(style, words):
    plc = Program(RUNS + words, style)
    for button in ("START_BUTTON", "SENSOR_1", "SENSOR_1", "RESET_BUTTON"):
        plc.press(button)
    assert count(plc) == 0


def test_everything_except_the_count_leaves_the_count(style):
    plc = Program(RUNS + "Reset resets everything except the count.", style)
    for button in ("START_BUTTON", "SENSOR_1", "SENSOR_1", "RESET_BUTTON"):
        plc.press(button)
    assert count(plc) == 2


# ── A wrong ladder must be found before it is drawn ──

def counter(**changes):
    return lambda e: e.counter.model_copy(update=changes)


FAULTS = {
    "set back by the stop": (LINE, on_target("SEQ1_STEP1_COUNT", counter=counter(reset=Device(id="STOP_BUTTON")))),
    "never set back": (LINE, on_target("SEQ1_STEP1_COUNT", counter=counter(reset=None))),
    "not set back by the next cycle": (CYCLE, on_target("SEQ1_STEP1_COUNT", counter=counter(reset=None))),
    "wrong number": (LINE, on_target("SEQ1_STEP1_COUNT", counter=counter(preset=4))),
    "the conveyor does not look at the count": (LINE, on_target("CONVEYOR", hold=None, start=StepActive(id="SEQ1_STEP1"))),
}


@pytest.mark.parametrize("text", [LINE, CYCLE, FREE, PUSH + KEEP])
def test_correct_blocks_pass(text):
    assert checked_equations(text) == {}


@pytest.mark.parametrize("fault", FAULTS)
def test_damaged_blocks_are_rejected(fault):
    text, change = FAULTS[fault]
    assert checked_equations(text, change), "the damaged logic was accepted"
