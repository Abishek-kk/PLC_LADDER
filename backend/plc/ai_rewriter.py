"""Lets Groq rewrite the user's text into sentences that the engine understands. The engine builds the ladder, never the AI.

`AIRewriter.interpret` asks Groq, checks the answer in normal code and lets the engine try it. If something is wrong, Groq is told
what, at most twice. No ladder is made here: the user reads and confirms the sentences first. Without a key, without internet or
when the free limit is used up, the result is a simple message, and the engine works as before.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from dotenv import dotenv_values
from pydantic import ValidationError

from .ai_checks import Checked, as_program, check, check_correction, for_the_ai, questions_for_the_user, settled
from .ai_prompt import SCHEMA, Answer, Reply, correction, system_prompt, user_message

try:
    import groq
except ImportError:  # the engine works without it
    groq = None

BACKEND = Path(__file__).resolve().parent.parent
ENV_FILE = BACKEND / ".env"
ANSWERS_FILE = BACKEND / "ai_answers.json"  # not in Git
DEFAULT_MODEL = "openai/gpt-oss-120b"

CORRECTIONS = 2       # how often Groq may correct its answer
TIMEOUT = 30.0        # seconds for one answer
SHORT_WAIT = 15       # seconds: a limit that ends so soon is waited for, once for each text
MAX_TOKENS = 6000     # of one answer, with the thinking before it
LONG_TEXT = 400       # characters: the first answer to a longer text gets more thinking, which costs more of the free limit
MAX_TEXT = 6000       # characters
MAX_ANSWERS = 300     # that are remembered

ENGINE_WORKS = "Your own engine still works without it."
CANNOT_BUILD = "I understood your text, but the engine cannot build this part yet"

# A choice that says nothing. The page has room for an own answer to every question.
_NO_ANSWER = re.compile(r"(?i)\s*(?:other|another|something else|someone else|specify|custom|none of|not sure|enter|type)\b")

log = logging.getLogger(__name__)


class NoAnswer(Exception):
    """Groq gave no answer that can be used. The message is for the user and never holds the key or the text."""

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after


@dataclass
class _Try:
    reply: Reply
    checked: Checked

    @property
    def faults(self) -> int:
        return len(self.checked.problems) + len(self.checked.refused)


def _connect(key: str):
    if groq is None:
        raise NoAnswer(f"The Python package 'groq' is not installed. Run: pip install -r requirements.txt. {ENGINE_WORKS}")
    return groq.Groq(api_key=key, timeout=TIMEOUT, max_retries=0)  # a second try would use the free limit without telling


class AIRewriter:
    """Remembers earlier answers and how long Groq asked to wait."""

    def __init__(self, env_file: Path = ENV_FILE, answers_file: Path = ANSWERS_FILE, connect: Callable = _connect,
                 sleep: Callable[[float], None] = time.sleep):
        self._env_file = env_file
        self._answers_file = answers_file
        self._connect = connect
        self._sleep = sleep
        self._answers: dict[str, dict] | None = None
        self._wait_until = 0.0
        self._lock = threading.Lock()

    @property
    def has_key(self) -> bool:
        return bool(self._setting("GROQ_API_KEY"))

    @property
    def model(self) -> str:
        return self._setting("GROQ_MODEL") or DEFAULT_MODEL

    def interpret(self, text: str, answers: Sequence[Answer] = ()) -> dict:
        """The user's text as sentences for the engine, or questions, or a message why there are none."""
        text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
        question = {"role": "user", "content": user_message(text, answers)}
        messages = [{"role": "system", "content": system_prompt()}, question]
        tries: list[_Try] = []
        stopped: NoAnswer | None = None
        waited = False
        while len(tries) <= CORRECTIONS:
            try:
                if len(text) > MAX_TEXT:
                    raise NoAnswer(f"This text is too long for the AI. Please use at most {MAX_TEXT} characters. {ENGINE_WORKS}")
                reply = settled(self._ask(messages, "medium" if len(text) > LONG_TEXT and not tries else "low"), answers)
            except NoAnswer as e:
                if e.retry_after and e.retry_after <= SHORT_WAIT and not waited:
                    waited = True
                    self._sleep(e.retry_after)
                    self._wait_until = 0.0
                    continue
                stopped = e
                break
            checked = (check_correction if tries else check)(text, answers, reply)
            tries.append(_Try(reply, checked))
            if checked.questions or not checked.faults or questions_for_the_user(text, answers, reply, checked, sure=True):
                break
            messages = [{"role": "system", "content": system_prompt(examples=False)}, question,
                        {"role": "assistant", "content": reply.model_dump_json()},
                        {"role": "user", "content": correction(for_the_ai(text, answers, reply, checked))}]
        if not tries:
            return self._result(text, "unavailable", stopped.message, retry_after=stopped.retry_after)
        # A later try is not always a better one. Questions are: something is missing, and only the user can say it.
        best = tries[-1] if tries[-1].checked.questions else min(reversed(tries), key=lambda t: t.faults)
        if missing := questions_for_the_user(text, answers, best.reply, best.checked):
            best.checked.questions, best.checked.problems, best.checked.refused = missing, [], {}
        return self._judged(text, best, stopped)

    def _judged(self, text: str, best: _Try, stopped: NoAnswer | None) -> dict:
        reply, checked = best.reply, best.checked
        if checked.questions:
            status, message = "questions", "Something is missing or unclear. Please answer the questions."
        elif checked.cannot_build:
            parts = "; ".join(f"'{c['part'].rstrip('.')}'" for c in checked.cannot_build)
            status, message = "cannot_build", f"{CANNOT_BUILD}: {parts}."
        elif not reply.sentences:
            status, message = "cannot_build", "I found nothing about a machine in your text. Say what starts and what stops it."
        elif checked.problems:
            status, message = "check", "Please check these points. The sentences may not say the same as your text."
        else:
            status, message = "ready", "Please check the sentences. The ladder is drawn after you confirm."
        if stopped and best.faults:
            message += f" The AI could not try to correct this. {stopped.message.replace(ENGINE_WORKS, '').strip()}"
        return self._result(
            text, status, message,
            sentences=[{"text": as_program([s.text]), "source_quote": quote} for s, quote in zip(reply.sentences, checked.quotes)],
            devices=[d.model_dump() for d in reply.devices],
            assumptions=[f"'{d.said}' means: {d.name}." for d in reply.devices if not _same_name(d.said, d.name)] + reply.assumptions,
            questions=[{"replaces": ""} | q.model_dump() | {"options": [o for o in q.options if not _NO_ANSWER.match(o)]} for q in checked.questions],
            unused=checked.unused, problems=checked.problems + checked.doubts, cannot_build=checked.cannot_build,
            retry_after=stopped.retry_after if stopped and best.faults else None)

    def _result(self, text: str, status: str, message: str, **found) -> dict:
        return {"status": status, "message": message, "original": text, "sentences": [], "devices": [], "assumptions": [], "questions": [],
                "unused": [], "problems": [], "cannot_build": [], "retry_after": None, "model": self.model} | found

    # ── Groq ──

    def _ask(self, messages: list[dict], effort: str) -> Reply:
        """One answer of Groq, or an earlier one to exactly the same request."""
        model = self.model
        known = hashlib.sha256(json.dumps([model, effort, messages], ensure_ascii=False).encode()).hexdigest()
        if known in self._remembered():
            return Reply.model_validate(self._remembered()[known])
        key = self._setting("GROQ_API_KEY")
        if not key:
            raise NoAnswer(f"The AI is not set up yet: there is no GROQ_API_KEY in backend/.env. {ENGINE_WORKS}")
        wait = math.ceil(self._wait_until - time.monotonic())
        if wait > 0:
            raise _limit(wait)
        request = dict(model=model, messages=messages, temperature=0, max_completion_tokens=MAX_TOKENS,
                       response_format={"type": "json_schema", "json_schema": {"name": "machine_description", "strict": True, "schema": SCHEMA}})
        if "gpt-oss" in model:
            request |= {"reasoning_effort": effort, "include_reasoning": False}
        try:
            reply = Reply.model_validate_json(self._connect(key).chat.completions.create(**request).choices[0].message.content or "")
        except NoAnswer:
            raise
        except ValidationError:
            raise NoAnswer(f"The answer of Groq could not be used. Please try again. {ENGINE_WORKS}") from None
        except Exception as e:  # whatever goes wrong with the AI, the engine goes on; the key must not get into a traceback
            log.warning("Groq gave no answer: %s", type(e).__name__)
            raise self._reason(e) from None
        self._remember(known, reply)
        return reply

    def _reason(self, error: Exception) -> NoAnswer:
        """What happened, in words for the user."""
        if groq is None:
            return NoAnswer(f"Groq could not be used. {ENGINE_WORKS}")
        if isinstance(error, groq.RateLimitError):
            wait = _seconds(error.response.headers.get("retry-after"))
            self._wait_until = time.monotonic() + wait
            return _limit(wait)
        if isinstance(error, groq.APITimeoutError):
            return NoAnswer(f"Groq did not answer in time. Please try again. {ENGINE_WORKS}")
        if isinstance(error, groq.APIConnectionError):
            return NoAnswer(f"Groq could not be reached. Please check the internet connection. {ENGINE_WORKS}")
        if isinstance(error, (groq.AuthenticationError, groq.PermissionDeniedError)):
            return NoAnswer(f"Groq did not accept the key. Please check GROQ_API_KEY in backend/.env. {ENGINE_WORKS}")
        if isinstance(error, groq.NotFoundError):
            return NoAnswer(f"Groq does not know the model. Please check GROQ_MODEL in backend/.env. {ENGINE_WORKS}")
        if isinstance(error, groq.APIStatusError) and error.status_code == 413:
            return NoAnswer(f"This text is too long for the free limit of Groq. Please make it shorter. {ENGINE_WORKS}")
        if isinstance(error, groq.APIStatusError) and error.status_code >= 498:
            return NoAnswer(f"Groq has a problem at the moment. Please try again later. {ENGINE_WORKS}")
        return NoAnswer(f"The answer of Groq could not be used. Please try again. {ENGINE_WORKS}")

    def _setting(self, name: str) -> str:
        """From backend/.env, or from the environment where there is no such file, for example on a server."""
        return (dotenv_values(self._env_file, interpolate=False).get(name) or os.environ.get(name) or "").strip()

    # ── Earlier answers ──

    def _remembered(self) -> dict[str, dict]:
        with self._lock:
            if self._answers is None:
                try:
                    self._answers = dict(json.loads(self._answers_file.read_text(encoding="utf-8")))
                except (OSError, ValueError, TypeError):  # no file yet, or a damaged one
                    self._answers = {}
            return self._answers

    def _remember(self, known: str, reply: Reply) -> None:
        answers = self._remembered()
        with self._lock:
            answers[known] = reply.model_dump()
            while len(answers) > MAX_ANSWERS:
                answers.pop(next(iter(answers)))  # the oldest
            new = self._answers_file.with_suffix(".new")
            try:
                new.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
                new.replace(self._answers_file)
            except OSError:
                log.warning("The answers of the AI could not be stored. They are only remembered until the program ends.")


def _same_name(said: str, name: str) -> bool:
    """'the green Start button' and 'Start' need no explanation."""
    return set(name.lower().split()) <= set(said.lower().split())


def _seconds(header: str | None) -> int:
    """How long Groq asks to wait."""
    try:
        return max(1, math.ceil(float(header or "")))
    except ValueError:
        return 60


def _limit(wait: int) -> NoAnswer:
    how_long = f"{wait} seconds" if wait < 120 else f"{math.ceil(wait / 60)} minutes" if wait < 7200 else f"{math.ceil(wait / 3600)} hours"
    return NoAnswer(f"The free limit of Groq is used up for now. Please try again in {how_long}. {ENGINE_WORKS}", wait)
