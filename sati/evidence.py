"""Checking what agents say against what is actually in the project.

Agent review (item 3): an agent's summary and a verifier's evidence were taken at
their word. These helpers let the Master check, with no model call, that:

- an editing agent changed the files its summary says it changed, and
- a criterion marked met cites files and tests that exist.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from sati import workspace
from sati.findings import normalise_path

CODE_EXTENSIONS = ("py|pyi|js|jsx|ts|tsx|mjs|cjs|java|kt|go|rs|rb|php|cs|cpp|cc|c|h|hpp|swift|"
                   "scala|sql|sh|ps1|html|css|scss|vue|svelte|md|json|toml|yaml|yml|cfg|ini")
# A file path, optionally followed by :line. Stops at whitespace, quotes and brackets.
PATH_PATTERN = re.compile(
    rf"(?<![\w/\\.-])((?:\.{{1,2}}[/\\])*(?:[\w.-]+[/\\])*[\w-]+\.(?:{CODE_EXTENSIONS}))"
    r"(?![\w-])", re.IGNORECASE)
# "Node.js", "Vue.js": capitalised bare names ending .js are products, not files.
PRODUCT_NAME = re.compile(r"^[A-Z][A-Za-z0-9]*\.js$")
TEST_NAME_PATTERN = re.compile(r"\btest_\w+")
CHANGE_CLAIM = re.compile(
    r"\b(?:add(?:ed|s)?|creat(?:ed|es?)|updat(?:ed|es?)|modif(?:ied|ies|y)|chang(?:ed|es?)|"
    r"edit(?:ed|s)?|wr(?:ote|ites?)|implement(?:ed|s)?|fix(?:ed|es)?|refactor(?:ed|s)?|"
    r"remov(?:ed|es?)|delet(?:ed|es?)|renam(?:ed|es?))\b", re.IGNORECASE)
SENTENCE_BREAK = re.compile(r"(?<=[.;!?])\s+|\n+")
MAX_TEST_FILE_BYTES = 500_000


def cited_paths(text: str) -> tuple[str, ...]:
    """File paths named in ``text``, normalised and without duplicates."""
    found = (normalise_path(m.group(1)) for m in PATH_PATTERN.finditer(text))
    return tuple(dict.fromkeys(p for p in found if not PRODUCT_NAME.match(p)))


def cited_test_names(text: str) -> tuple[str, ...]:
    """Test function names in ``text`` (``test_x``), ignoring ones inside file paths."""
    without_paths = PATH_PATTERN.sub(" ", text)
    return tuple(dict.fromkeys(TEST_NAME_PATTERN.findall(without_paths)))


def _same_file(cited: str, known: str) -> bool:
    """``notes.py`` matches ``src/notes.py``: agents often drop leading folders."""
    cited, known = cited.lower(), known.lower()
    return known == cited or known.endswith("/" + cited) or cited.endswith("/" + known)


def resolves(cited: str, known: Iterable[str]) -> bool:
    return any(_same_file(cited, path) for path in known)


def unbacked_change_claims(summary: str, changed: Iterable[str]) -> tuple[str, ...]:
    """Files a summary says were changed (in a sentence with a change verb) that were not."""
    changed = [normalise_path(p) for p in changed]
    unbacked: list[str] = []
    for sentence in SENTENCE_BREAK.split(summary):
        if CHANGE_CLAIM.search(sentence):
            unbacked += [p for p in cited_paths(sentence) if not resolves(p, changed)]
    return tuple(dict.fromkeys(unbacked))


def claims_change(summary: str) -> bool:
    return bool(CHANGE_CLAIM.search(summary))


class ProjectEvidence:
    """The project's files and test names, read once per check."""

    def __init__(self, root: Path):
        self._root = root
        self.files = workspace.project_files(root)
        self._test_text: str | None = None

    def _tests(self) -> str:
        if self._test_text is None:
            parts = []
            for rel in self.files:
                if not workspace.is_test_file(rel):
                    continue
                path = self._root / rel
                try:
                    if path.stat().st_size <= MAX_TEST_FILE_BYTES:
                        parts.append(path.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue  # unreadable test file: its names simply do not count
            self._test_text = "\n".join(parts)
        return self._test_text

    def missing(self, evidence: str) -> tuple[str, ...]:
        """Cited files and test names that do not exist in the project."""
        files = [p for p in cited_paths(evidence) if not resolves(p, self.files)]
        tests = [t for t in cited_test_names(evidence)
                 if not re.search(rf"\b{re.escape(t)}\b", self._tests())]
        return tuple(files + tests)

    @staticmethod
    def cites_anything(evidence: str) -> bool:
        return bool(cited_paths(evidence) or cited_test_names(evidence))
