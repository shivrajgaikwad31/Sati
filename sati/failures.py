"""Failure classification: each kind of failure gets its own recovery policy.

Round-3 review: every failure was retried the same way (climb a model tier),
whether it was a timeout, a schema slip, a missing tool or an exhausted plan.

* TRANSIENT   - timeout, overload, rate limit: retry on the same model tier.
* CONFLICT    - another agent changed the files: retry on a fresh copy, same tier.
* SCHEMA      - output did not match the contract: retry one tier higher.
* BLOCKED     - the agent could not proceed: retry one tier higher.
* LIMIT       - the Claude plan's usage/session limit: pause; resume later.
* ENVIRONMENT - the machine cannot run the task (CLI missing, no project root):
                retrying cannot help, so escalate at once.
"""

from __future__ import annotations

import re
from enum import Enum


class FailureClass(str, Enum):
    TRANSIENT = "transient"
    CONFLICT = "conflict"
    SCHEMA = "schema"
    BLOCKED = "blocked"
    LIMIT = "limit"
    ENVIRONMENT = "environment"
    OTHER = "other"


# Order matters: the first matching class wins.
_PATTERNS: tuple[tuple[FailureClass, re.Pattern[str]], ...] = tuple(
    (cls, re.compile(pattern, re.IGNORECASE)) for cls, pattern in (
        # Master-generated prefixes first: the free text after them is the agent's own
        # summary and must not decide the class (review: "limit reached" in a blocked
        # agent's summary paused the whole run).
        (FailureClass.BLOCKED, r"^agent reported blocked"),
        (FailureClass.SCHEMA, r"^empty summary or deliverable"),
        (FailureClass.CONFLICT, r"^edit conflict"),
        (FailureClass.LIMIT, r"usage limit|session limit|limit reached|quota exceeded|"
                             r"out of (?:extra )?usage|hit your (?:\w+ )?limit|"
                             r"credit balance is too low"),
        (FailureClass.ENVIRONMENT, r"could not start|cli not found|no project root|"
                                   r"could not copy the project|no suitable model|"
                                   r"cannot run provider|invalid api key|/login|"
                                   r"not logged in|authenticat|unauthori[sz]ed|"
                                   r"\b(?:401|403)\b"),
        (FailureClass.TRANSIENT, r"timed out|timeout|overloaded|rate.?limit|"
                                 r"\b(?:429|500|502|503|504|529)\b|connection (?:reset|error|"
                                 r"refused)|temporarily unavailable"),
        (FailureClass.SCHEMA, r"did not match the schema|no structured output|no deliverable|"
                              r"without a result"),
    ))

SAME_TIER_CLASSES = frozenset({FailureClass.TRANSIENT, FailureClass.CONFLICT})
NO_RETRY_CLASSES = frozenset({FailureClass.LIMIT, FailureClass.ENVIRONMENT})


def classify_failure(error: str | None) -> FailureClass:
    text = error or ""
    for cls, pattern in _PATTERNS:
        if pattern.search(text):
            return cls
    return FailureClass.OTHER
