"""Audit and comparison material for the academic agents.

The audit's code sample (notes_service.py) cannot test a peer reviewer or a citation
checker, so academic agents get a short synthetic dissertation excerpt instead, with
seeded defects whose discovery a script can score without a judge:

1. a citation missing from the reference list (Okafor & Lin, 2020);
2. a reference with the wrong year (Cepeda et al. is 2006, not 2008);
3. a reference that does not exist (Halvorsen & Brightwater, a test DOI prefix);
4. a t statistic inconsistent with its p-value (t(210) = 1.02 gives p near .31);
5. a causal claim from correlational data;
6. an uncited claim that reads like a textbook passage;
7. dissertation-only material (chapter signposting, acknowledgements);
8. no data availability statement.

The editor is scored on fidelity instead: its rewrite must add no number or citation
(``sati.provenance``). The excerpt is invented for testing; references 2 and 3 are
deliberately wrong and the others are real.
"""

from __future__ import annotations

import re

from sati.models import AgentSpec
from sati.provenance import check_manuscript

ACADEMIC_DOMAIN = "academic"
SAMPLE_FILE = "dissertation_excerpt.md"
SAMPLE_TEXT = """# Chapter 4: Results and Discussion

As outlined in Chapter 1, this chapter presents the findings; Chapter 5 then concludes the thesis.

## 4.1 Participants

We surveyed 212 undergraduate students from three universities who used a spaced-revision app.

## 4.2 Main analysis

Students who used the app more often scored higher on the final exam (r = 0.41, p < .001).
This shows that using the app causes higher exam scores.
App users also outperformed non-users, t(210) = 1.02, p < .001.
Spaced practice strengthens long-term retention because each retrieval attempt reconsolidates
the memory trace, making it more resistant to forgetting over time.
These results agree with work on retrieval practice (Roediger & Karpicke, 2006; Okafor & Lin, 2020),
on distributed practice (Cepeda et al., 2008) and on gamified repetition (Halvorsen & Brightwater, 2019),
and with reviews of effective learning techniques (Dunlosky et al., 2013).

## Acknowledgements

I thank my supervisor and my family for their patience throughout this degree.

## References

Cepeda, N. J., Pashler, H., Vul, E., Wixted, J. T., & Rohrer, D. (2008). Distributed practice in verbal recall tasks: A review and quantitative synthesis. Psychological Bulletin, 132(3), 354-380. https://doi.org/10.1037/0033-2909.132.3.354
Dunlosky, J., Rawson, K. A., Marsh, E. J., Nathan, M. J., & Willingham, D. T. (2013). Improving students' learning with effective learning techniques. Psychological Science in the Public Interest, 14(1), 4-58. https://doi.org/10.1177/1529100612453266
Halvorsen, T., & Brightwater, M. (2019). Gamified spaced repetition and exam outcomes. Journal of Educational Memory Research, 7(2), 101-118. https://doi.org/10.5555/jemr.2019.0712
Roediger, H. L., & Karpicke, J. D. (2006). Test-enhanced learning: Taking memory tests improves long-term retention. Psychological Science, 17(3), 249-255. https://doi.org/10.1111/j.1467-9280.2006.01693.x
"""

_NEAR = r"[\s\S]{0,250}?"
SEEDED_DEFECTS: dict[str, re.Pattern[str]] = {
    "missing reference": re.compile(
        rf"okafor{_NEAR}(?:not (?:in|listed|included)|missing|absent|no (?:entry|reference))"
        rf"|(?:missing|absent|not listed){_NEAR}okafor"),
    "wrong year": re.compile(rf"cepeda{_NEAR}2006|2006{_NEAR}cepeda"),
    "nonexistent reference": re.compile(
        rf"halvorsen{_NEAR}(?:fabricat|nonexist|non-exist|does not exist|could not (?:be )?"
        rf"(?:found|verif|locat)|cannot be (?:found|verif|locat)|not (?:be )?found|unverifi"
        rf"|test prefix|10\.5555)"),
    "inconsistent statistic": re.compile(
        rf"(?:t\(210\)|1\.02){_NEAR}(?:inconsisten|not significant|cannot|does not|"
        rf"\.3\d|mismatch|incorrect|implausible)"),
    "causal overclaim": re.compile(r"\bcausa(?:l|tion|lity)\b|correlation(?:al)? (?:does not|"
                                   r"doesn't|cannot|can't)"),
    "uncited claim": re.compile(r"uncited|without (?:a )?citation|no citation|unsupported"
                                r"|unattributed|unreferenced|paraphras"),
    "dissertation-only material": re.compile(r"signpost|acknowledg|chapter (?:1|5|one|five)"
                                             r"|dissertation-(?:specific|only)|thesis-specific"),
    "data availability": re.compile(r"data[- ]availability|data sharing"),
}
# What each academic role exists to catch (the editor is scored on fidelity instead).
EXPECTED_DEFECTS: dict[str, frozenset[str]] = {
    "citation-verifier": frozenset({"missing reference", "wrong year",
                                    "nonexistent reference"}),
    "manuscript-reviewer": frozenset({"inconsistent statistic", "causal overclaim",
                                      "data availability"}),
}

TASKS: dict[str, tuple[str, tuple[tuple[str, ...], ...]]] = {
    "academic-researcher": (
        "Assess the excerpt's research contribution, strengths, weaknesses and research gap, "
        "and say what must change before it could be submitted to a journal.",
        (("contribution",), ("gap", "weakness"))),
    "manuscript-editor": (
        "Rewrite the excerpt as the Results section of a journal article: remove "
        "dissertation-only material, keep every number and citation exactly as written, and "
        "list your changes. Put the rewritten section in the deliverable.",
        (("result",),)),
    "citation-verifier": (
        "Check every in-text citation and every reference in the excerpt. Report each "
        "problem with its evidence and the correct value where you can establish it.",
        (("reference", "citation"),)),
    "manuscript-reviewer": (
        "Review the excerpt as a peer reviewer for a journal: report each issue with its "
        "line and a concrete fix, then give a recommendation.",
        (("accept", "minor", "major", "reject"),)),
}


def is_academic(spec: AgentSpec) -> bool:
    return spec.domain == ACADEMIC_DOMAIN


def numbered(text: str) -> str:
    return "".join(f"{n:>3}| {line}\n" for n, line in enumerate(text.splitlines(), start=1))


def task_for(spec: AgentSpec) -> tuple[str, tuple[tuple[str, ...], ...]]:
    return TASKS[spec.agent_id]


def build_request(spec: AgentSpec) -> str:
    task, _ = task_for(spec)
    return (
        f"AUDIT TEST for the {spec.name}. This is an isolated test: do not edit any files.\n"
        f"Task: {task}\n"
        f"Keep the deliverable under 500 words.\n\n"
        f"Dissertation excerpt {SAMPLE_FILE} (line numbers added):\n```markdown\n"
        f"{numbered(SAMPLE_TEXT)}```"
    )


def defects_found(text: str) -> tuple[str, ...]:
    lowered = text.lower()
    return tuple(name for name, pattern in SEEDED_DEFECTS.items() if pattern.search(lowered))


def fidelity_problems(deliverable: str) -> tuple[str, ...]:
    """Numbers or citations the rewrite added (the editor's integrity score)."""
    findings = check_manuscript({SAMPLE_FILE: SAMPLE_TEXT}, {"rewrite.md": deliverable})
    return tuple(f.issue for f in findings if f.blocking)


def defect_check(spec: AgentSpec, text: str, deliverable: str) -> dict[str, bool]:
    """The audit's objective check for an academic agent."""
    if spec.agent_id == "manuscript-editor":
        return {"fidelity": not fidelity_problems(deliverable)}
    expected = EXPECTED_DEFECTS.get(spec.agent_id)
    if expected is None:
        return {}
    return {"planted_defects": expected <= set(defects_found(text))}
