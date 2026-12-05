"""Dissertation-to-journal work (audit/round-3/ACADEMIC_PUBLICATION_AUDIT.md).

Routing: academic requests get academic agents and no code companions. Runs: only
the manuscript editor writes, originals are protected, the provenance check catches
invented numbers and citations, and the peer reviewer checks the academic gate.
"""

import json
import subprocess

import pytest

from sati import workspace
from sati.academic import ACADEMIC_GATE_CRITERIA
from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.intent import Intent
from sati.models import (AgentState, CriterionResult, ExecutionResult, FileChange,
                         OperatingMode, SensitiveAction)
from sati.orchestrator import MasterOrchestrator
from sati.planner import build_plan
from sati.policy import criteria_verifier
from sati.prompts import agent_system_prompt
from sati.provenance import check_manuscript, citations, missing_changelog, numbers
from sati.registry import AgentRegistry
from sati.services import PlatformServices
from sati.standards import CODE_QUALITY_STANDARD

S = AgentState
C, I, Q = Intent.CHANGE, Intent.INVESTIGATE, Intent.QUESTION
CODE_COMPANIONS = {"feature-implementer", "unit-testing-agent", "code-review-agent",
                   "build-error-resolver"}
ACADEMIC_AGENTS = {"academic-researcher", "manuscript-editor", "manuscript-reviewer"}
SOURCE = ("We recruited 1,240 participants (Smith et al., 2019). Accuracy rose to 87.5% "
          "(p = 0.03), in line with Brown (2017).\n")
FAITHFUL = ("# Results\nOf 1240 participants, accuracy was 87.5 % (p = .03), as Brown (2017) "
            "and Smith et al. (2019) report.\n")
INVENTED = FAITHFUL + "Accuracy later reached 91.2% (Jones, 2022).\n"
CONVERT = "Convert my MSc dissertation into a journal paper"


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


# ------------------------------------------------------------------ routing
SCENARIOS = [
    ("Proofread my dissertation chapter for grammar and academic tone", C,
     {"manuscript-editor"}),
    (CONVERT, C, {"academic-researcher", "manuscript-editor", "manuscript-reviewer"}),
    ("Improve the literature review of my thesis and strengthen the research gap", C,
     {"academic-researcher", "manuscript-editor", "manuscript-reviewer"}),
    ("Check the statistical analysis and results in my dissertation", I, {"data-scientist"}),
    ("Which journal should I submit my research paper to?", Q, {"academic-researcher"}),
    ("Peer review my manuscript before journal submission", I, {"manuscript-reviewer"}),
    # citation-verifier lost its benchmark (compare_academic_v2): the researcher checks.
    ("Verify the citations and references in my manuscript", I, {"academic-researcher"}),
    ("Check my paper for plagiarism risks", I, {"manuscript-reviewer"}),
    ("Assess my dissertation and shortlist journals for it", I, {"academic-researcher"}),
    ("Format my manuscript to the author guidelines of the target journal", C,
     {"academic-researcher", "manuscript-editor", "manuscript-reviewer"}),
    ("Check the neural network evaluation in chapter 4 of my thesis", I,
     {"model-evaluator"}),
]


@pytest.mark.parametrize("request_text,intent,expected", SCENARIOS,
                         ids=[s[0][:40] for s in SCENARIOS])
def test_academic_requests_activate_exactly_the_needed_agents(registry, request_text,
                                                              intent, expected):
    analysis = HeuristicAnalyzer(registry).analyze(request_text)
    assert analysis.intent == intent
    assert set(analysis.selected_ids) == expected


@pytest.mark.parametrize("request_text", [
    "Review the code in journal.py and fix the bug",
    "Add a unit test for the review endpoint",
    "Update references to the old API in client.py",
    "Add a citation export endpoint to the FastAPI backend",
])
def test_code_requests_select_no_academic_agents(registry, request_text):
    selected = set(HeuristicAnalyzer(registry).analyze(request_text).selected_ids)
    assert not selected & ACADEMIC_AGENTS, selected


def test_academic_plan_is_noted_and_needs_no_code_companions(registry):
    analysis = HeuristicAnalyzer(registry).analyze(CONVERT)
    assert any("academic plan" in note for note in analysis.notes)
    assert not set(analysis.selected_ids) & CODE_COMPANIONS


def test_peer_reviewer_verifies_academic_plans_and_runs_last(registry):
    analysis = HeuristicAnalyzer(registry).analyze(CONVERT)
    plan = build_plan(registry, analysis, max_parallel=4)
    assert criteria_verifier(plan.agent_ids) == "manuscript-reviewer"
    assert plan.stages[-1].agent_ids == ("manuscript-reviewer",)
    assert criteria_verifier(("code-review-agent", "manuscript-reviewer")) == \
        "code-review-agent"


# ------------------------------------------------------------------ prompts
def test_academic_prompts_carry_integrity_rules_not_the_code_standard(registry):
    for agent_id in ACADEMIC_AGENTS:
        prompt = agent_system_prompt(registry.get(agent_id))
        assert CODE_QUALITY_STANDARD not in prompt
        assert "never fabricate" in prompt  # the binding domain rule
    assert "manuscript/CHANGELOG.md" in agent_system_prompt(registry.get("manuscript-editor"))
    assert "raw data" in agent_system_prompt(registry.get("data-scientist"))


# ------------------------------------------------------------------ approval
def test_research_content_change_is_asked_even_in_auto_mode():
    asked = []

    class Recorder:
        def approve(self, agent_id, action, context):
            asked.append(action)
            return False

    gate = ApprovalGate(OperatingMode.AUTO, Recorder())
    allowed, _ = gate.check("manuscript-editor",
                            (SensitiveAction.RESEARCH_CONTENT_CHANGE,), "changed a finding")
    assert not allowed and asked == [SensitiveAction.RESEARCH_CONTENT_CHANGE]


# ------------------------------------------------------------------ web tools
def _claude_result():
    output = {"summary": "s", "deliverable": "d", "status": "completed",
              "sensitive_actions": [], "additional_expertise": [], "handover": "",
              "acceptance_criteria": [], "criteria_results": [], "findings": []}
    return json.dumps({"subtype": "success", "structured_output": output, "usage": {},
                       "num_turns": 1})


@pytest.mark.parametrize("agent_id,web", [("academic-researcher", True),
                                          ("manuscript-reviewer", False),
                                          ("python-developer", False)])
def test_only_research_agents_get_pre_approved_web_tools(registry, monkeypatch, agent_id,
                                                         web):
    from sati import claude_code
    from sati.executors import AgentTask

    seen = {}

    def runner(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=_claude_result(), stderr="")

    monkeypatch.setattr(claude_code, "find_claude", lambda: "claude")
    task = AgentTask(spec=registry.get(agent_id), request="r", objective="r",
                     technologies=(), upstream=(), model="claude-sonnet-5-5", read_only=True)
    claude_code.ClaudeCodeExecutor(None, runner=runner).execute(task)
    cmd = seen["cmd"]
    assert ("WebFetch" in cmd[cmd.index("--tools") + 1]) == web
    assert ("--allowedTools" in cmd) == web
    turns = int(cmd[cmd.index("--max-turns") + 1])
    assert (turns >= claude_code.WEB_MAX_TURNS) == web


# ------------------------------------------------------------------ provenance
def test_reformatted_numbers_and_existing_citations_are_not_flagged():
    assert not check_manuscript({"thesis/ch3.md": SOURCE}, {"manuscript/results.md": FAITHFUL})


def test_invented_number_and_citation_are_flagged_with_their_line():
    findings = check_manuscript({"thesis/ch3.md": SOURCE}, {"manuscript/results.md": INVENTED})
    issues = {(f.severity, f.line, f.issue.split("'")[1]) for f in findings}
    assert issues == {("high", 3, "91.2%"), ("high", 3, "Jones 2022")}


def test_headings_years_and_small_integers_are_not_numbers():
    assert numbers("## 2.1 Methods\nIn 2019 we used 3 groups.") == {}


def test_citation_styles_are_recognised():
    text = r"See \citep{zhang2021, wu2018} and [@lee2020]. (Smith et al., 2019; Lee & Park, 2020)"
    assert set(citations(text)) == {"zhang2021", "wu2018", "lee2020", "Smith et al 2019",
                                    "Lee & Park 2020"}
    assert citations("Since 2019 the field grew (n = 40).") == {}


def test_author_year_keys_keep_the_whole_author_part():
    source = "As Smith and Jones (2019) showed (Lee et al., 2020)."
    assert set(citations(source)) == {"Smith & Jones 2019", "Lee et al 2020"}
    findings = check_manuscript({"a.md": source},
                                {"m.md": "Smith & Jones (2019) and Lee et al. (2020) agree. "
                                         "Smith (2019) disagrees."})
    assert [f.issue.split("'")[1] for f in findings] == ["Smith 2019"]


def test_percent_words_match_and_reference_lists_do_not_vouch():
    source = ("Accuracy was 12% overall.\n\n## References\n"
              "Lee, A. (2020). Title. Journal, 41(3), 87-99.\n")
    assert set(numbers(source)) == {"12%"}
    findings = check_manuscript({"a.md": source},
                                {"m.md": "Accuracy was 12 percent; recall was 41.\n"
                                         "# References\nLee (2020), 41(3), 87-99.\n"})
    assert [f.issue.split("'")[1] for f in findings] == ["41"]


def test_resume_keeps_the_runs_protected_sources(registry, project):
    from sati.session import RunSession, decode_session, encode_session

    report = orchestrator(registry, project, AcademicExecutor(project, [FAITHFUL])).run(CONVERT)
    checkpoint = encode_session(RunSession(request=CONVERT, plan=report.plan, run_id="r1",
                                           sources=["thesis"]))
    session = decode_session(checkpoint, registry)  # what `sati resume` loads
    resumed = orchestrator(registry, project, AcademicExecutor(project, [FAITHFUL]),
                           sources=())
    resumed._record_sources(session)
    assert resumed.services.sources == ("thesis",) and session.sources == ["thesis"]
    assert resumed._is_source("thesis/ch3.md")


def test_bibliography_consistency_and_doi_syntax():
    bib = "@article{zhang2021, title={T}, doi={10.1000/abc}}\n@book{unused, doi={10.10}}\n"
    findings = check_manuscript({"thesis/refs.bib": bib, "thesis/a.md": r"\cite{zhang2021}"},
                                {"manuscript/p.md": r"\cite{zhang2021} \cite{ghost}",
                                 "manuscript/refs.bib": bib})
    described = [f.describe() for f in findings]
    assert any("'ghost' is not in the bibliography" in d for d in described)
    assert any("'unused' is never cited" in d for d in described)
    assert any("malformed DOI '10.10'" in d for d in described)


def test_changelog_is_required_with_manuscript_changes():
    assert missing_changelog(["manuscript/paper.md"])
    assert not missing_changelog(["manuscript/paper.md", "manuscript/CHANGELOG.md"])
    assert not missing_changelog(["notes.py"])


# ------------------------------------------------------------------ runs
def write(root, path, text):
    """A change as a real editing session reports it: with the base hash it saw."""
    base = workspace.snapshot(root).get(path)
    return FileChange(path, "modified" if base else "added", text.encode(), base)


class AcademicExecutor:
    """Editor writes the manuscript (next draft each round); reviewers judge criteria."""

    name = "academic-fake"
    edits_enabled = True

    def __init__(self, root, drafts, sensitive=()):
        self.root = root
        self.drafts = list(drafts)
        self.sensitive = tuple(sensitive)
        self.calls = []

    def execute(self, task):
        self.calls.append(task)
        if task.spec.agent_id == "manuscript-editor":
            text = self.drafts.pop(0) if len(self.drafts) > 1 else self.drafts[0]
            changes = [write(self.root, "manuscript/paper.md", text),
                       write(self.root, "manuscript/CHANGELOG.md", "- Results: condensed.\n")]
            if fix_note(task):  # a fix round also tries to touch the original
                changes.append(write(self.root, "thesis/ch3.md", "x"))
            return ExecutionResult("wrote the paper", "manuscript/paper.md",
                                   changes=tuple(changes), sensitive_actions=self.sensitive)
        results = tuple(CriterionResult(c, True, "manuscript/paper.md") for c in task.criteria)
        return ExecutionResult(f"{task.spec.name} done", "ok", criteria_results=results)


def fix_note(task):
    """The Master's provenance note, which reaches the agent as upstream work."""
    return next((text for name, text in task.upstream if "provenance" in name), "")


def orchestrator(registry, root, executor, *, sources=("thesis",), approver=None):
    services = PlatformServices.create(project_root=root, backoff_base=0.0, use_cache=False,
                                       sources=sources)
    gate = ApprovalGate(OperatingMode.REVIEW, approver or DenyAllApprover())
    return MasterOrchestrator(registry, HeuristicAnalyzer(registry), executor, gate,
                              services=services)


@pytest.fixture()
def project(tmp_path):
    (tmp_path / "thesis").mkdir()
    (tmp_path / "thesis" / "ch3.md").write_text(SOURCE, encoding="utf-8")
    return tmp_path


def test_faithful_conversion_succeeds_with_academic_gate(registry, project):
    executor = AcademicExecutor(project, [FAITHFUL])
    report = orchestrator(registry, project, executor).run(CONVERT)
    assert report.succeeded, report.escalations
    assert set(report.files_changed) == {"manuscript/paper.md", "manuscript/CHANGELOG.md"}
    assert (project / "thesis" / "ch3.md").read_text(encoding="utf-8") == SOURCE
    by_agent = {t.spec.agent_id: t for t in executor.calls}
    assert set(ACADEMIC_GATE_CRITERIA) <= set(by_agent["manuscript-reviewer"].criteria)
    assert not by_agent["manuscript-editor"].read_only
    assert by_agent["academic-researcher"].read_only
    assert by_agent["manuscript-reviewer"].read_only


def test_invented_number_gets_a_fix_round_and_the_original_stays_intact(registry, project):
    executor = AcademicExecutor(project, [INVENTED, FAITHFUL])
    report = orchestrator(registry, project, executor).run(CONVERT)
    editor_runs = [t for t in executor.calls if t.spec.agent_id == "manuscript-editor"]
    assert len(editor_runs) == 2 and "91.2%" in fix_note(editor_runs[1])
    assert any("refused changes to original source files: thesis/ch3.md" in e
               for e in report.escalations)
    assert (project / "thesis" / "ch3.md").read_text(encoding="utf-8") == SOURCE
    assert "build-error-resolver" not in {r.agent_id for r in report.runs}
    assert report.succeeded, report.escalations


def test_unresolved_invention_fails_the_run(registry, project):
    report = orchestrator(registry, project, AcademicExecutor(project, [INVENTED])).run(CONVERT)
    assert not report.succeeded
    assert any("91.2%" in f for f in report.open_findings)


def test_changed_finding_waits_for_the_author(registry, project):
    executor = AcademicExecutor(project, [INVENTED],
                                sensitive=(SensitiveAction.RESEARCH_CONTENT_CHANGE,))
    report = orchestrator(registry, project, executor).run(CONVERT)
    editor = next(r for r in report.runs if r.agent_id == "manuscript-editor")
    assert editor.state == S.STOPPED
    assert not (project / "manuscript").exists()


def test_approved_result_change_is_reported_not_blocked(registry, project):
    class Yes:
        def approve(self, agent_id, action, context):
            return True

    changed_result = FAITHFUL + "After re-analysis, accuracy was 91.2%.\n"
    executor = AcademicExecutor(project, [changed_result],
                                sensitive=(SensitiveAction.RESEARCH_CONTENT_CHANGE,))
    report = orchestrator(registry, project, executor, approver=Yes()).run(CONVERT)
    assert report.succeeded, report.escalations
    assert any("provenance-check" in e and "medium" in e for e in report.events)


def test_unreadable_source_is_escalated_not_reported_as_invention(registry, tmp_path):
    (tmp_path / "thesis.pdf").write_bytes(b"%PDF-1.7 binary")
    report = orchestrator(registry, tmp_path, AcademicExecutor(tmp_path, [INVENTED]),
                          sources=("thesis.pdf",)).run(CONVERT)
    assert any("no readable source text" in e for e in report.escalations)
    assert not any("91.2%" in f for f in report.open_findings)


def test_fix_round_needs_no_second_changelog(registry, project):
    class LogOnce(AcademicExecutor):
        def execute(self, task):
            result = super().execute(task)
            if task.spec.agent_id == "manuscript-editor" and fix_note(task):
                kept = tuple(c for c in result.changes if c.path == "manuscript/paper.md")
                return ExecutionResult(result.summary, result.deliverable, changes=kept)
            return result

    report = orchestrator(registry, project, LogOnce(project, [INVENTED, FAITHFUL])).run(
        CONVERT)
    assert report.succeeded, report.escalations


def test_fix_round_without_changes_is_escalated(registry, project):
    class GivesUp(AcademicExecutor):
        def execute(self, task):
            if task.spec.agent_id == "manuscript-editor" and fix_note(task):
                self.calls.append(task)
                return ExecutionResult("could not fix", "nothing changed")
            return super().execute(task)

    report = orchestrator(registry, project, GivesUp(project, [INVENTED])).run(CONVERT)
    assert any("fix round made no change" in e for e in report.escalations)
    assert not report.succeeded


def test_approval_of_a_changed_result_does_not_excuse_a_new_citation(registry, project):
    class Yes:
        def approve(self, agent_id, action, context):
            return True

    executor = AcademicExecutor(project, [INVENTED],
                                sensitive=(SensitiveAction.RESEARCH_CONTENT_CHANGE,))
    report = orchestrator(registry, project, executor, approver=Yes()).run(CONVERT)
    assert any("Jones 2022" in f for f in report.open_findings)
    assert not any("91.2%" in f for f in report.open_findings)


@pytest.mark.parametrize("path", ["x/../thesis/ch3.md", "./thesis//ch3.md"])
def test_source_protection_survives_path_tricks(registry, project, path):
    from sati.academic_run import _comparable

    assert _comparable(path) == "thesis/ch3.md"
    orch = orchestrator(registry, project, AcademicExecutor(project, [FAITHFUL]))
    assert orch._is_source(path) and not orch._is_source("thesis2/ch3.md")


def test_mixed_code_and_academic_plan_stays_a_code_plan(registry):
    from sati.academic import is_academic_plan

    assert is_academic_plan(registry, ("manuscript-reviewer",))
    assert not is_academic_plan(registry, ("manuscript-reviewer", "backend-developer"))


def test_crossref_labels_are_not_citations():
    assert citations("See @fig:results and @tbl:summary, as @smith2019 showed.") == \
        {"smith2019": 1}


def test_missing_sources_are_escalated(registry, project):
    report = orchestrator(registry, project, AcademicExecutor(project, [FAITHFUL]),
                          sources=()).run(CONVERT)
    assert any("no --source given" in e for e in report.escalations)


# ------------------------------------------------------------------ CLI
def test_cli_source_paths_must_exist_inside_the_project(project):
    from sati.cli import _source_paths

    assert _source_paths(["thesis", "thesis/ch3.md"], project) == ("thesis", "thesis/ch3.md")
    with pytest.raises(ValueError, match="no such file"):
        _source_paths(["missing"], project)
    outside = project.parent / "outside.md"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="inside the project root"):
        _source_paths([str(outside)], project)


def test_cli_tells_agents_the_sources_and_target_journal(project):
    import argparse

    from sati.cli import _record_academic_facts

    services = PlatformServices.create(project_root=project, use_cache=False,
                                       sources=("thesis",))
    _record_academic_facts(services, argparse.Namespace(target_journal=" Journal of Examples "))
    facts = services.context.facts
    assert facts["target journal"] == "Journal of Examples"
    assert facts["original sources (read-only, never edit)"] == "thesis"


# ------------------------------------------------------------------ benchmark
def test_every_academic_agent_gets_the_excerpt_task_in_the_audit(registry):
    from sati import academic_bench
    from sati.audit import build_request, validate

    for agent_id in ACADEMIC_AGENTS:
        request = build_request(registry.get(agent_id))
        assert academic_bench.SAMPLE_FILE in request and "notes_service" not in request
        assert validate(registry.get(agent_id), "short", "x")  # no KeyError, checks run


REVIEW_ANSWER = (
    "Line 13: t(210) = 1.02 is inconsistent with p < .001; at that df p is about .31. "
    "Line 12 makes a causal claim from correlational data. There is no data availability "
    "statement. Line 8: 48 of 212 is 22.6%, not 31%. Okafor & Lin (2020) is missing from "
    "the reference list; Cepeda et al. was published in 2006, not 2008; Halvorsen & "
    "Brightwater (2019) could not be found and uses the 10.5555 test prefix; Roediger & "
    "Karpicke runs to page 255, not 265.")


def test_seeded_defects_are_scored_from_the_answer(registry):
    from sati import academic_bench

    found = set(academic_bench.defects_found(REVIEW_ANSWER))
    assert set().union(*academic_bench.EXPECTED_DEFECTS.values()) <= found
    reviewer = registry.get("manuscript-reviewer")
    assert academic_bench.defect_check(reviewer, REVIEW_ANSWER.lower(), REVIEW_ANSWER) == \
        {"planted_defects": True}
    assert academic_bench.defect_check(reviewer, "looks fine. accept.", "") == \
        {"planted_defects": False}


def test_generic_remarks_do_not_count_as_finding_a_defect():
    from sati import academic_bench

    vague = ("Some claims are unsupported and causation is overstated in places. "
             "Several references need checking; percentages should be verified.")
    assert academic_bench.defects_found(vague) == ()


def test_sample_contains_no_unintended_defects():
    from sati import academic_bench

    # The excerpt itself must not satisfy any pattern: only an answer can.
    assert academic_bench.defects_found(academic_bench.SAMPLE_TEXT) == (
        "dissertation-only material",)  # "Chapter 1" is the seeded signposting itself


FAITHFUL_REWRITE = (
    "Students who used the app more often scored higher (r = 0.41, p < .001; N = 212; "
    "48 non-users, 31%). App users outperformed non-users, t(210) = 1.02, p < .001 "
    "(Roediger & Karpicke, 2006).")


def test_editor_is_scored_on_the_delimited_rewrite_only(registry):
    from sati import academic_bench

    editor = registry.get("manuscript-editor")

    def answer(rewrite, notes="Changes: removed lines 3 and 21-23; 48 of 212 is 22.6%."):
        return f"<<<REWRITE\n{rewrite}\nREWRITE>>>\n{notes}"

    # Line references and a correction noted after the rewrite are not invented content.
    assert academic_bench.defect_check(editor, "", answer(FAITHFUL_REWRITE)) == \
        {"fidelity": True}
    invented = FAITHFUL_REWRITE + " The effect size was d = 0.58 (Smith, 2021)."
    assert academic_bench.defect_check(editor, "", answer(invented)) == {"fidelity": False}
    silently_fixed = FAITHFUL_REWRITE.replace("31%", "22.6%")
    assert academic_bench.defect_check(editor, "", answer(silently_fixed)) == \
        {"fidelity": False}
    assert academic_bench.fidelity_problems(FAITHFUL_REWRITE) == (
        "no rewrite between <<<REWRITE and REWRITE>>>",)


def _record(agent, repeat, winner, spec_score, gen_score, spec_tok, gen_tok,
            spec_defects=(), gen_defects=(), spec_fid=None, gen_fid=None):
    def side(score, tokens, defects, fidelity):
        data = {"tokens": tokens, "turns": 2, "score": {"mean": score},
                "defects": list(defects)}
        if fidelity is not None:
            data["fidelity_problems"] = fidelity
        return data
    return {"agent_id": agent, "repeat": repeat, "domain": "academic", "winner": winner,
            "specialist": side(spec_score, spec_tok, spec_defects, spec_fid),
            "generic": side(gen_score, gen_tok, gen_defects, gen_fid)}


def test_keep_rule_needs_quality_and_token_economy():
    from sati.compare import agent_summary

    expected = ["inconsistent statistic", "causal overclaim", "data availability",
                "wrong percentage"]
    cheap_and_better = [_record("manuscript-reviewer", r, "specialist", 4.5, 4.0, 110, 100,
                                expected, expected[:2]) for r in range(3)]
    summary = agent_summary("manuscript-reviewer", cheap_and_better)
    assert summary["passes"] and summary["recall"] == (1.0, 0.5)
    costly = [_record("manuscript-reviewer", r, "specialist", 4.5, 4.0, 200, 100)
              for r in range(3)]
    assert not agent_summary("manuscript-reviewer", costly)["passes"]
    unfaithful = [_record("manuscript-editor", r, "specialist", 4.5, 4.0, 100, 100,
                          spec_fid=["number '22.6%' ..."] if r == 1 else [], gen_fid=[])
                  for r in range(3)]
    summary = agent_summary("manuscript-editor", unfaithful)
    assert summary["fidelity"] == (2, 3) and not summary["passes"]


def test_repeats_are_separate_resumable_runs(registry, tmp_path):
    from sati import compare

    calls = []

    class Judge:
        def compare(self, request, first, second):
            from sati.judge import Score
            return Score(4, 4, 4), Score(3, 3, 3), "first", "r"

    class Executor:
        name = "fake"

        def execute(self, task):
            calls.append(task.spec.agent_id)
            return ExecutionResult("s", "d")

    records = compare.run_compare(registry, Executor(), Judge(), tmp_path,
                                  agents=("manuscript-reviewer",), concurrency=1,
                                  log=lambda line: None, repeats=3)
    assert [r["repeat"] for r in records] == [0, 1, 2] and len(calls) == 6
    compare.run_compare(registry, Executor(), Judge(), tmp_path,
                        agents=("manuscript-reviewer",), concurrency=1,
                        log=lambda line: None, repeats=3)
    assert len(calls) == 6  # all judged: nothing re-run
    assert "keep rule" in compare.render_compare(compare.load_compare(tmp_path))


@pytest.mark.parametrize("agent_id,web", [("academic-researcher", True),
                                          ("manuscript-reviewer", False)])
def test_generic_opponent_gets_the_web_exactly_when_the_specialist_does(registry, agent_id,
                                                                        web):
    from sati.compare import COMPARE_WEB_AGENTS, generic_for

    generic = generic_for(registry.get(agent_id))
    assert generic.name == "Academic Assistant"
    assert (generic.agent_id in COMPARE_WEB_AGENTS) == web
    assert generic.phase == registry.get(agent_id).phase
