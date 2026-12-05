"""Request intent: does the user want an answer, an investigation or a change?

Round-3 review: keyword routing turned "Why is the login page slow?" into a
code-change plan with five agents, and "Explain how ..." selected nothing.
Intent decides the plan's shape before any agent is chosen:

* QUESTION    - explain or describe; the Master can answer directly. Read-only.
* INVESTIGATE - diagnose, review or assess without changing code. Read-only.
* CHANGE      - build, fix, update, document: agents may edit files.
"""

from __future__ import annotations

import re
from enum import Enum


class Intent(str, Enum):
    QUESTION = "question"
    INVESTIGATE = "investigate"
    CHANGE = "change"


READ_ONLY_INTENTS = frozenset({Intent.QUESTION, Intent.INVESTIGATE})

NO_CHANGE_PHRASES = ("do not change", "don't change", "without changing", "no code change",
                     "read-only", "read only", "do not modify", "don't modify",
                     "no changes", "do not edit", "don't edit")
INTERROGATIVES = frozenset("why how what where when which who whom whose is are was were does "
                           "do did can could should would will".split())
EXPLAIN_VERBS = frozenset("explain describe summarise summarize tell outline walk".split())
INVESTIGATE_VERBS = frozenset("review audit assess analyse analyze investigate diagnose check "
                              "evaluate inspect examine profile find identify verify".split())
CHANGE_VERBS = frozenset("add implement fix build create write update refactor remove delete "
                         "migrate deploy containerise containerize make change modify upgrade "
                         "rename optimise optimize improve convert port replace integrate "
                         "set setup configure install document generate extend support enable "
                         "disable patch harden secure speed clean translate localise localize "
                         "rewrite split merge move proofread edit shorten polish restructure format"
                         .split())
DIAGNOSE_WORDS = frozenset("why slow slower failing fails failed error errors bug bugs crash "
                           "crashes broken leak leaks wrong flaky timeout hang hangs".split())
POLITE_PREFIX = re.compile(r"^(please\s+)?(can|could|would|will)\s+you\s+(please\s+)?(\w+)")
WORD = re.compile(r"[a-z']+")


def has_no_change_phrase(lowered: str) -> bool:
    return any(p in lowered for p in NO_CHANGE_PHRASES)


def is_diagnostic(request: str) -> bool:
    return bool(set(WORD.findall(request.lower())) & DIAGNOSE_WORDS)


def classify_intent(request: str) -> Intent:
    """Deterministic intent rules; the Master may override them (``--intent``)."""
    lowered = " ".join(request.lower().split())
    if has_no_change_phrase(lowered):
        return Intent.INVESTIGATE
    words = WORD.findall(lowered)
    if not words:
        return Intent.CHANGE
    polite = POLITE_PREFIX.match(lowered)
    if polite:  # "Could you add ..." asks for a change, not an explanation
        verb = polite.group(4)
        for verbs, intent in ((CHANGE_VERBS, Intent.CHANGE),
                              (INVESTIGATE_VERBS, Intent.INVESTIGATE),
                              (EXPLAIN_VERBS, Intent.QUESTION)):
            if verb in verbs:
                return intent
    first = words[1] if words[0] == "please" and len(words) > 1 else words[0]
    if first == "peer":  # "Peer review my manuscript" asks for a review
        first = "review"
    if first in EXPLAIN_VERBS:
        return Intent.QUESTION
    if first in INVESTIGATE_VERBS:
        return Intent.INVESTIGATE
    if first in CHANGE_VERBS:
        return Intent.CHANGE
    if first in INTERROGATIVES or lowered.endswith("?"):
        return Intent.INVESTIGATE if set(words) & DIAGNOSE_WORDS else Intent.QUESTION
    return Intent.CHANGE
