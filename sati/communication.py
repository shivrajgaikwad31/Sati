"""Agent Communication Optimiser.

Specialists never talk to each other. The Master Agent condenses each finished
agent's summary into a short structured digest and forwards only those, with
duplicate findings merged, so later agents do not receive or redo the same work.
"""

from __future__ import annotations

import re

DEFAULT_DIGEST_CHARS = 600
_WS = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"[.!?](\s|$)")


class CommunicationOptimiser:
    def __init__(self, digest_chars: int = DEFAULT_DIGEST_CHARS):
        if digest_chars < 50:
            raise ValueError("digest_chars must be at least 50")
        self.digest_chars = digest_chars

    def digest(self, text: str) -> str:
        """Collapse whitespace and cut at a sentence boundary within the limit."""
        flat = _WS.sub(" ", text).strip()
        if len(flat) <= self.digest_chars:
            return flat
        window = flat[: self.digest_chars]
        ends = [m.end() for m in _SENTENCE_END.finditer(window)]
        cut = ends[-1] if ends and ends[-1] > self.digest_chars // 2 else self.digest_chars
        return window[:cut].rstrip() + " [...]"

    def condense(self, items: list[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
        """Digest (name, text) pairs; identical findings are merged under all names."""
        merged: dict[str, list[str]] = {}
        for name, text in items:
            digest = self.digest(text)
            if not digest:
                continue
            merged.setdefault(digest.lower(), [digest]).append(name)
        return tuple((", ".join(names[1:]), names[0]) for names in merged.values())
