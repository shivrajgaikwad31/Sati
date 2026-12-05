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
                   "scala|sql|sh|ps1|html|css|scss|vue|svelte|md|json|toml|yaml|yml|cfg|ini|"
                   "tex|bib|txt|rst")
# A file path, optionally followed by :line. Stops at whitespace, quotes and brackets.
PATH_PATTERN = re.compile(
    rf"(?<![\w/\\.-])((?:\.{{1,2}}[/\\])*(?:[\w.-]+[/\\])*[\w-]+\.(?:{CODE_EXTENSIONS}))"
    r"(?![\w-])", re.IGNORECASE)
# "Node.js", "Vue.js": capitalised bare names ending .js are products, not files.
PRODUCT_NAME = re.compile(r"^[A-Z][A-Za-z0-9]*\.js$")
# A trailing "*" is a wildcard: "the nine test_remove_* tests" (live re-run
# 20261204-121843-71c3) names every test starting with test_remove_.
TEST_NAME_PATTERN = re.compile(r"\btest_\w+\*?")
# Live run 20261204-121023-8b40: "I wrote no tests", "I changed nothing" and a
# reviewer's "it deletes the first match" were read as claims. A claim is now a
# past-tense change verb, not passive ("was added" is someone else's work), in a
# clause with no negation.
CHANGE_CLAIM = re.compile(
    r"\b(?:added|created|updated|modified|changed|edited|wrote|written|implemented|fixed|"
    r"refactored|removed|deleted|renamed|replaced|moved)\b", re.IGNORECASE)
TEST_CLAIM = re.compile(r"\b(?:added|wrote|written|created)\b[^.]{0,40}?\btests?\b",
                        re.IGNORECASE)
PASSIVE_BEFORE = re.compile(r"\b(?:was|were|been|is|are|be|being|got)(?:\s+\w+ly)?\s*$",
                            re.IGNORECASE)
NEGATION = re.compile(r"\b(?:no|not|nothing|none|never|neither|nor|without)\b|n't\b",
                      re.IGNORECASE)
CLAUSE_BREAK = re.compile(r"(?<=[.;:!?,])\s+|\n+|\s+(?:and|but)\s+", re.IGNORECASE)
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


def _is_claim(clause: str) -> bool:
    if NEGATION.search(clause):
        return False
    return any(not PASSIVE_BEFORE.search(clause[:m.start()])
               for m in CHANGE_CLAIM.finditer(clause))


def claim_clauses(summary: str) -> list[str]:
    """The clauses of ``summary`` in which the agent says it changed something."""
    return [c for c in CLAUSE_BREAK.split(summary) if c and _is_claim(c)]


def unbacked_change_claims(summary: str, changed: Iterable[str]) -> tuple[str, ...]:
    """Files a summary says the agent changed that it did not change."""
    changed = [normalise_path(p) for p in changed]
    unbacked: list[str] = []
    for clause in claim_clauses(summary):
        unbacked += [p for p in cited_paths(clause) if not resolves(p, changed)]
    return tuple(dict.fromkeys(unbacked))


def claims_change(summary: str) -> bool:
    return bool(claim_clauses(summary))


def claims_tests(summary: str) -> bool:
    return any(TEST_CLAIM.search(clause) for clause in claim_clauses(summary))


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
        tests = [t for t in cited_test_names(evidence) if not self._has_test(t)]
        return tuple(files + tests)

    def _has_test(self, name: str) -> bool:
        """An exact test name, or with a trailing "*" any test starting with it."""
        if name.endswith("*"):
            pattern = rf"\b{re.escape(name[:-1])}\w*"
        else:
            pattern = rf"\b{re.escape(name)}\b"
        return re.search(pattern, self._tests()) is not None

    @staticmethod
    def cites_anything(evidence: str) -> bool:
        return bool(cited_paths(evidence) or cited_test_names(evidence))
