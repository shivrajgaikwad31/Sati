"""Research-integrity checks on a manuscript against its source, with no model call.

Academic publication audit: the gravest failure in dissertation-to-journal work is
an invented number or reference, and a model reviewer can miss one. These checks
compare the manuscript the editor wrote with the original dissertation:

- a number in the manuscript that appears nowhere in the source;
- a citation (LaTeX/pandoc key, or author-year) that the source never cites;
- a cited key missing from the .bib, or a .bib entry nobody cites;
- a malformed DOI.

They over-report rather than under-report: a reformatted number (".05" for "0.05",
"12 %" for "12%") is matched, but a derived one (a percentage computed from counts)
is flagged for a human to confirm.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from decimal import Decimal, InvalidOperation

from sati.models import Finding

CHANGELOG = "CHANGELOG.md"
MANUSCRIPT_SUFFIXES = (".md", ".tex", ".txt", ".rst", ".bib")

URL = re.compile(r"https?://\S+|\b10\.\d{4,9}/\S+")
# Headings are renumbered when a dissertation becomes a paper: "## 2.1 Methods".
HEADING = re.compile(r"^\s*(?:#{1,6}\s|\\(?:sub)*section\*?\{|\\chapter\*?\{)")
NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)?(\.\d+)?(?:\s?(%))?(?![\w])")
# Single-digit integers are mostly prose ("two groups", "Figure 3"), not findings.
MIN_INTEGER = 10
# Bare years are publication years; the citation check already covers those.
YEAR_NUMBER = re.compile(r"^(?:19|20)\d{2}$")
# "12 percent" is "12%".
PERCENT_WORD = re.compile(r"(\d)\s*per\s?cent\b", re.IGNORECASE)
# A reference list's volumes and pages are not findings, and in the source they would
# vouch for invented values: numbers there are skipped until the next heading.
REFERENCE_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*|\\(?:sub)*section\*?\{\s*)?(?:references|bibliography|works cited|"
    r"reference list)\b|\\begin\{thebibliography\}", re.IGNORECASE)

LATEX_CITE = re.compile(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}")
# pandoc-crossref labels (@fig:x, @tbl:x, @eq:x, @sec:x) are not citations.
PANDOC_CITE = re.compile(r"(?<![\w@])@(?!(?:fig|tbl|eq|sec|lst):)([A-Za-z][\w:.#$%&+?<>~/-]*\w)")
SURNAME = r"[A-Z][A-Za-z'\u00C0-\u017F-]+"
AUTHORS = rf"{SURNAME}(?:\s+et\s+al\.?|\s+(?:and|&)\s+{SURNAME})?"
YEAR = r"(?:19|20)\d{2}[a-z]?"
PARENTHETICAL = re.compile(r"\(([^()]*\d{4}[^()]*)\)")
PAREN_ITEM = re.compile(rf"^\s*(?:e\.g\.,?\s*|see\s+)?({AUTHORS}),?\s+({YEAR})\b")
NARRATIVE = re.compile(rf"\b({AUTHORS})\s+\(({YEAR})\)")
BIB_KEY = re.compile(r"@\w+\s*\{\s*([^,\s]+)\s*,")
DOI_FIELD = re.compile(r"\bdoi\s*[:=]\s*[{\"]?\s*([^\s,}\"]+)", re.IGNORECASE)
VALID_DOI = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/)?10\.\d{4,9}/\S+$", re.IGNORECASE)


def _canonical_number(whole: str | None, fraction: str | None, percent: str | None
                      ) -> str | None:
    text = (whole or "").replace(",", "") + (fraction or "")
    if not text or (whole is None and fraction is None):
        return None
    try:
        value = Decimal("0" + text if text.startswith(".") else text).normalize()
    except InvalidOperation:
        return None
    canonical = f"{value:f}{'%' if percent else ''}"
    if fraction is None and percent is None and (value < MIN_INTEGER
                                                 or YEAR_NUMBER.match(canonical)):
        return None
    return canonical


def _body_lines(text: str) -> Iterator[tuple[int, str]]:
    """(line number, line) outside headings and reference lists.

    A reference list's entries are neither citations nor findings, and its volumes
    and pages would otherwise vouch for invented values.
    """
    in_references = False
    for line_no, line in enumerate(text.splitlines(), start=1):
        if REFERENCE_HEADING.match(line):
            in_references = True
        elif HEADING.match(line):
            in_references = False
        elif not in_references:
            yield line_no, line


def numbers(text: str) -> dict[str, int]:
    """Canonical numbers in ``text`` with the first line each appears on."""
    found: dict[str, int] = {}
    for line_no, line in _body_lines(text):
        line = PERCENT_WORD.sub(r"\1%", DOI_FIELD.sub(" ", URL.sub(" ", line)))
        for match in NUMBER.finditer(line):
            canonical = _canonical_number(*match.groups())
            if canonical is not None:
                found.setdefault(canonical, line_no)
    return found


def _author_key(authors: str, year: str) -> str:
    """The whole author part with the year, e.g. ``Smith et al. 2019``, ``Lee & Park 2020``.

    Review: keyed on the first author only, an invented "Smith 2019" was vouched for
    by "Smith and Jones (2019)" in the source.
    """
    normal = " ".join(authors.split()).replace(" and ", " & ").replace("et al.", "et al")
    return f"{normal} {year}"


def citations(text: str) -> dict[str, int]:
    """Citation keys and author-year citations, with the first line each appears on."""
    found: dict[str, int] = {}
    for line_no, line in _body_lines(text):
        keys = [k.strip() for m in LATEX_CITE.finditer(line) for k in m.group(1).split(",")]
        keys += [m.group(1) for m in PANDOC_CITE.finditer(URL.sub(" ", line))]
        for group in PARENTHETICAL.finditer(line):
            for item in group.group(1).split(";"):
                match = PAREN_ITEM.match(item)
                if match:
                    keys.append(_author_key(*match.groups()))
        keys += [_author_key(*m.groups()) for m in NARRATIVE.finditer(line)]
        for key in keys:
            if key:
                found.setdefault(key, line_no)
    return found


def bib_keys(text: str) -> set[str]:
    return set(BIB_KEY.findall(text))


def _is_bib(path: str) -> bool:
    return path.lower().endswith(".bib")


def _is_changelog(path: str) -> bool:
    return path.rsplit("/", 1)[-1].upper() == CHANGELOG.upper()


def is_manuscript_file(path: str) -> bool:
    return path.lower().endswith(MANUSCRIPT_SUFFIXES) and not _is_changelog(path)


def _new_items(manuscript: Mapping[str, str], source_items: set[str], extract, what: str,
               fix: str) -> list[Finding]:
    findings = []
    for path, text in manuscript.items():
        if _is_bib(path) or not is_manuscript_file(path):
            continue
        for item, line in extract(text).items():
            if item not in source_items:
                findings.append(Finding("high", path, line,
                                        f"{what} '{item}' does not appear in the original "
                                        "dissertation", fix))
    return findings


def _bib_consistency(sources: Mapping[str, str], manuscript: Mapping[str, str]
                     ) -> list[Finding]:
    bibs = {p: t for p, t in {**sources, **manuscript}.items() if _is_bib(p)}
    if not bibs:
        return []
    listed = set().union(*(bib_keys(t) for t in bibs.values()))
    cited: dict[str, tuple[str, int]] = {}
    for path, text in manuscript.items():
        if not _is_bib(path) and is_manuscript_file(path):
            for key, line in citations(text).items():
                cited.setdefault(key, (path, line))
    findings = [Finding("high", path, line, f"citation key '{key}' is not in the "
                        "bibliography", "add the reference from the source or remove the "
                        "citation")
                for key, (path, line) in cited.items()
                if key not in listed and " " not in key]  # author-year keys have no .bib id
    manuscript_bib = next((p for p in manuscript if _is_bib(p)), next(iter(bibs)))
    findings += [Finding("low", manuscript_bib, 0, f"bibliography entry '{key}' is never "
                         "cited", "cite it or drop it from the reference list")
                 for key in sorted(listed - set(cited)) if cited]
    return findings


def _malformed_dois(manuscript: Mapping[str, str]) -> list[Finding]:
    findings = []
    for path, text in manuscript.items():
        for line_no, line in enumerate(text.splitlines(), start=1):
            for match in DOI_FIELD.finditer(line):
                if not VALID_DOI.match(match.group(1)):
                    findings.append(Finding("medium", path, line_no,
                                            f"malformed DOI '{match.group(1)}'",
                                            "use the form 10.<registrant>/<suffix>"))
    return findings


def check_manuscript(sources: Mapping[str, str], manuscript: Mapping[str, str]
                     ) -> tuple[Finding, ...]:
    """Integrity findings for ``manuscript`` files judged against ``sources``.

    Both map a project-relative path to the file's text.
    """
    source_text = "\n".join(t for p, t in sources.items() if not _is_bib(p))
    source_numbers = set(numbers(source_text))
    source_citations = set(citations(source_text))
    source_citations |= set().union(set(), *(bib_keys(t) for p, t in sources.items()
                                             if _is_bib(p)))
    findings = _new_items(manuscript, source_numbers, numbers, "number",
                          "use the value from the source, or report the change as a "
                          "research_content_change")
    findings += _new_items(manuscript, source_citations, citations, "citation",
                           "cite only sources the dissertation cites, or have the new "
                           "reference verified")
    findings += _bib_consistency(sources, manuscript)
    findings += _malformed_dois(manuscript)
    return tuple(findings)


def missing_changelog(changed: Iterable[str]) -> bool:
    """Manuscript files changed but no change log written alongside them."""
    changed = list(changed)
    return any(is_manuscript_file(p) for p in changed) and not any(
        _is_changelog(p) for p in changed)
