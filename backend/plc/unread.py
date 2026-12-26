"""The words of an instruction that nobody has read.

A word that is dropped can turn a ladder into a wrong one: "run the pump at half speed", "kill Motor 1, start Motor 2". So every word has
to be part of something that was read (a device, a command, a condition, a time or a count), or it has to be one of the words below.
"""

from __future__ import annotations

import re

from .names import NO_NAME, PLACE, THING

# Words that join the others or say nothing about the logic.
_JOINING = """the a an and or nor to for with then of by at in on into from as so but also it its this that these those there which who whom them they
their we us our i me my you your he she he his her is are was were be been being am do does did has have had having will would shall should must can
could may might ought want wants wanted like need needs needed please kindly now just simply ok okay well here make makes sure ensure ensures note
afterwards subsequently alternatively remember when whenever if while once until till after before during whereas too both all each every any either
neither one ones together thus hence therefore even though although entire whole complete command commands signal signals finally next lastly
however is're""".split()
# Words that are read for the whole sentence and not at one place: how the signals are joined, what happens at the same time or again, and how it is
# said that something is stored, timed, counted or repeated.
_READ_FOR_THE_SENTENCE = """simultaneously immediately instantly directly automatically continuously once let lets letting go allow allowed allows
permit permitted provided whichever match matches differ disagree state states use uses used using via press presses pressed pressing push pushes
pushed pushing release released releases releasing hold holds held holding down begin begins began begun beginning end ends ended ending run runs
running keep keeps set sets reset resets resetting cancel cancels abort aborts latch latches latched latching maintain maintains maintained memorize
memorise stored come comes came goes went gets get turn turns turned switch switches switched activate activates activated active on zero wait waits
waiting delay delays delayed time times timer timers count counts counted counting counter counters pass passes passed passing
accumulate detect detects detected see sees sequence sequences cycle cycles process processes system everything repeat repeats repeated repeating
alternating changes change takes priority move moves operate operates operated pulse pulses give gives done""".split()
# Only where something is counted: "increase it by one", "when the counter reaches its target".
COUNTING_WORDS = frozenset("""up down reach reaches reached hit hits triggered activated detected counted sensed seen passed passing finished complete
completed done gone past over full elapsed expired increment increments incremented decrement decrements decremented increase increases decrease decreases add adds
subtract subtracts plus minus load loads loaded reload reloads reloaded target preset value number total countdown keep left there tally track
four five six seven eight nine ten eleven twelve dozen fifteen twenty thirty fifty hundred""".split())
# Only where something is said about the time after a power failure.
POWER_WORDS = frozenset("""power supply failure fail failed loss lose lost losing outage cut interruption interrupted restore restored restoration return
returned returning resume resumed resuming recover recovered recovery blackout plc controller restart restarted restarting reboot rebooted previous
position value step remember remembered retain retained retentive non-retentive memory forget forgets save saved continue continued carry carries kept
stay remain survive affected idle off stopped where what own power-up power-down clear cleared move""".split())
# "The motor on Start, off on Stop", "leave it on longer", "and then again": these words decide what the ladder does, so somebody must have used
# each of them. They are not among the words above.
MUST_BE_USED = re.compile(r"\b(?:start(?:s|ed|ing)?|stop(?:s|ped|ping)?|off|not|no|never|none|nothing|without|unless|otherwise|else|instead|only|first|second|"
                          r"third|last|again|back|still|already|itself|same|other|another|two|three|twice|than|more|less|fewer|least|most|exactly|longer|"
                          r"early|later)\b")
_UNDERSTOOD = frozenset(_JOINING + _READ_FOR_THE_SENTENCE)
_NUMBER_NEXT = r"(?=(?:an?\s+|about\s+)?(?:\d|half|one\b|two\b|three\b|four\b|five\b|six\b|seven\b|eight\b|nine\b|ten\b|fifteen\b|twenty\b|thirty\b|sixty\b))"
_ORDER_NEXT = (r"(?=(?:start|stop|run|turn|switch|open|close|operate|energi[sz]e|activate|deactivate|extend|retract|sound|allow|let|permit|restart|be)\b)")
_READ_TOGETHER = re.compile(
    # words that must be used, in the places where they say no more than the rest of the sentence
    rf"\b(?:another|further|(?:at\s+least|(?:longer|more)\s+than))\s+{_NUMBER_NEXT}|\b(?:seconds?|secs?|s|minutes?|mins?|hours?|ms|milliseconds?)\s+later\b"
    r"|\bby\s+(?:itself|themselves)\b|(?:^|,\s*|\bor\s+|\band\s+)(?:otherwise|else)\b|\bends?\s+(?:it|the\s+run)\s+early\b"
    rf"|\bonly\s+(?=(?:if|when|while|once|after|until|during|as)\b)|\b(?:only|never)\s+{_ORDER_NEXT}|\b(?:must|may|should|shall|can|could|will)\s+only\b"
    r"|\bcycle\s+only\b|\bonly\s+(?:one|a\s+single)\s+cycle\b|\b(?:at|in|have|has)\s+the\s+same\s+(?:time|moment|instant|state|value)\b"
    rf"|(?:^|[,.]\s*)first,?\s+{_ORDER_NEXT}|\bfirst(?=\s*[,.]?\s*$)"
    rf"|\b(?:not|never)\s+(?:be\s+(?:allowed\s+to\s+|able\s+to\s+)?)?{_ORDER_NEXT}|\bnothing\s+is\s+(?:detected|seen|sensed)\b|\b(?:detects?|sees?|senses?)\s+nothing\b"
    r"|\b(?:is|are|be)\s+still\b|\banother\s+(?!time\b)[a-z]+\b"
    r"|\b(?:re)?(?:start|stop|switch|turn|open|close|run|load|set|begin|extend|retract|repeat)(?:s|es)?\b(?:\s+(?!and\b|then\b|or\b)[\w-]+){0,4}?\s+again\b"
    # "Sensor 1 detects water": what it is changes nothing
    rf"|\b(?:detect(?:s|ed|ing)?|sees?|senses?|finds?|notices?)\s+(?:(?:a|an|the|any|another|every|each)\s+)?(?!(?:{NO_NAME.pattern})\b)[a-z]+\b"
    r"(?!\s+(?:product|part|piece|item|object|box|bottle|workpiece|component|package)s?\b|\s+(?:a|an|the)\b)"
    rf"|\b(?:a|an|any|another|no)\s+(?!(?:{NO_NAME.pattern})\b)[a-z]+\s+(?:is|has\s+been)\s+(?:detected|sensed|seen|found|noticed)\b"
    # the only light of a program can have a colour, and a new start or time is what the ladder gives anyway
    r"|\b(?:red|green|yellow|amber|orange|blue|white)\s+(?:(?:indicator|pilot|signal|warning)\s+)?(?:light|lamp|led|indicator)s?\b"
    r"|\b(?:new|fresh)\s+(?=(?:start|press|push|delay|cycle|count|\d+(?:\.\d+)?\s))"
    r"|\b(?:further|additional|extra)\s+(?=\d)|\b(?:batch|quantity)\s+of\s+(?=\d)|\bminimum\s+of\s+(?=[a-z]+\s+of\b|\d+\s+of\b)"
    r"|\b(?:on|off)[\s-]?delay\b|\bmomentar(?:y|ily)\s+(?=press|push|while\b)|\boutputs?\s+of\b|\bcuts?\s+off\b"
    r"|\bwithout\s+(?:(?:a|any)\s+)?(?:break|interruption|gap)s?\b"
    # what has nothing to do with the step before, and how a button is pressed or let go
    r"|\breleasing\s+(?:the\s+)?start\b|\b(?:once|after|when|until)\s+(?:(?:it|they)\s+(?:has|have)\s+)?started\b|\bthen\s+stops\b"
    r"|\bstarts?\s+(?:the\s+|a\s+)?(?:timer|sequence|cycle|process)\b|\bstop\s+(?:takes|has)\s+priority\b|(?:^|[,>]\s*)on\s+(?:start|stop)(?=\s*,)"
    r"|\bstarts?(?=\s+with\s+(?:a\s+count|\d))|\bwhere\s+(?:it|they)\s+(?:(?:has|have|had|was|were)\s+)?stopped\b"
    r"|\bindependent(?:ly)?\b|\bseparately\b|\bregardless\b|\bon\s+its\s+own\b|\bat\s+any\s+(?:time|moment)\b"
    r"|\bbriefly\s+(?=press|push)|(?<=\bpressed)\s+briefly\b|(?<=\bpushed)\s+briefly\b"
    # "the conveyor begins moving" is no more than that it starts
    r"|\b(?:begins?|starts?)\s+(?:moving|rotating|spinning|working)\b"
    # a motor without a speed runs at full speed, and what is different is compared
    r"|\bat\s+full\s+speed\b|\b(?:are|is)\s+(?:different|opposite|equal|unequal)\b(?!\s+(?!and\b|or\b|then\b)[a-z])"
    r"|\bhave\s+(?:different|opposite|equal)\s+(?:states|values)\b|\bdiffers\s+from\b"
    # "the box enters Sensor 1" is what Sensor 1 detects anyway, but "the box leaves Sensor 1" is the opposite
    rf"|\b{THING}\s+(?:enters|reaches|touches|covers|blocks|crosses|interrupts|hits|triggers|arrives\s+at)\b|\b{THING}\s+(?:that|which)\s+leaves\b(?=\s*,)"
    # the things that a machine works on: "clamp the product with the cylinder", "reset the part counter"
    r"|\b(?:products?|parts?|pieces?|items?|objects?|box(?:es)?|bottles?|units?|workpieces?|components?|packages?)\b")
# "Count each filled bottle with Sensor 1": every signal of the sensor is counted, whatever the bottles are called.
_COUNTED = re.compile(r"\b(?:count\w*(?:\s+(?:each|every|all|any|the|up|number|of))*|\d+)\s+(?P<how>(?!un)[a-z]+ed(?:\s+(?:and|or)\s+(?!un)[a-z]+ed)?)\s+"
                      r"(?=(?:products?|parts?|pieces?|items?|objects?|box(?:es)?|bottles?|units?|workpieces?|components?|packages?)\b)")
_WORD = re.compile(r"[a-z][a-z'-]*(?![a-z'_-]*[\d_])")


def unread_words(text: str, read: list[tuple[int, int]], partly: list[tuple[int, int, frozenset[str]]]) -> str:
    """What the user is told about the words outside of the parts that were read, or nothing. In the parts of `partly` some more words are known."""
    read = read + [m.span() for m in _READ_TOGETHER.finditer(text)] + [
        m.span("place") for m in PLACE.finditer(text)] + [m.span("how") for m in _COUNTED.finditer(text)]
    unknown = [m for m in _WORD.finditer(text) for word in [m.group().strip("'-")] if word not in _UNDERSTOOD
               and not any(a < m.end() and m.start() < b for a, b in read)
               and not any(a <= m.start() < b and (word in words or word.removesuffix("s") in words or word.removesuffix("es") in words)
                           for a, b, words in partly)]
    if not unknown:
        return ""
    phrases: list[list[int]] = []
    for m in unknown:
        if phrases and text[phrases[-1][1]:m.start()].isspace():
            phrases[-1][1] = m.end()
        else:
            phrases.append([m.start(), m.end()])
    said = " and ".join(f"'{text[a:b]}'" for a, b in phrases)
    return f"{said} {'was' if len(phrases) == 1 else 'were'} not understood. Say it in other words, or leave it out if it does not matter for the ladder."
