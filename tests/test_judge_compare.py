"""Item 7: judge-model scoring (opt-in) and the specialist-versus-generic benchmark.

The rule checks only show that an agent produced on-role output. A judge model
grades the quality, and the comparison asks whether a specialist beats one
generic agent given the same task, judged blind.
"""

import json
import subprocess

import pytest

from sati import claude_code as cc
from sati.audit import AuditConfig, audit_agent, build_request, pending
from sati.compare import (COMPARE_AGENTS, compare_one, generic_for, neutral_request,
                          render_compare, run_compare)
from sati.executors import DryRunExecutor, ExecutionError
from sati.judge import ClaudeCodeJudge, Score, parse_score
from sati.models import ExecutionResult
from sati.registry import AgentRegistry

GOOD = {"accuracy": 5, "usefulness": 4, "focus": 5, "reason": "finds the real defects"}
WEAK = {"accuracy": 2, "usefulness": 2, "focus": 3, "reason": "misses the off-by-one"}


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


class FakeJudge:
    """Scores 'specialist' output higher; records what it was shown."""

    def __init__(self):
        self.shown = []

    def score(self, request, output):
        self.shown.append((request, output))
        return parse_score(GOOD)

    def compare(self, request, first, second):
        self.shown.append((request, first, second))
        a, b = (GOOD, WEAK) if "specialist" in first else (WEAK, GOOD)
        preferred = "first" if a is GOOD else "second"
        return parse_score(a), parse_score(b), preferred, "one is sharper"


# ---------------------------------------------------------------- judge
def test_scores_are_validated():
    score = parse_score(GOOD)
    assert (score.accuracy, score.usefulness, score.focus) == (5, 4, 5)
    assert score.mean == pytest.approx(14 / 3)
    with pytest.raises(ValueError):
        parse_score({**GOOD, "accuracy": 6})
    with pytest.raises(ValueError):
        parse_score({**GOOD, "focus": "great"})


def test_score_is_a_frozen_value():
    score = Score(5, 4, 5, "ok")
    with pytest.raises(AttributeError):
        score.accuracy = 1  # type: ignore[misc]


class FakeRunner:
    def __init__(self, structured):
        self.structured, self.cmds, self.prompts = structured, [], []

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        self.prompts.append(kw["input"])
        out = {"subtype": "success", "is_error": False, "num_turns": 1,
               "usage": {"input_tokens": 10, "output_tokens": 20},
               "structured_output": self.structured}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")


@pytest.fixture
def fake_claude(monkeypatch):
    monkeypatch.setenv(cc.CLAUDE_BIN_ENV, "claude-test")


@pytest.mark.usefixtures("fake_claude")
def test_claude_code_judge_uses_no_tools_and_its_own_model():
    runner = FakeRunner(GOOD)
    score = ClaudeCodeJudge(runner=runner).score("the task", "the output")
    cmd = runner.cmds[0]
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--model") + 1] == "claude-opus-5-5"
    assert "the task" in runner.prompts[0] and "the output" in runner.prompts[0]
    assert score.accuracy == 5 and score.tokens == 30


@pytest.mark.usefixtures("fake_claude")
def test_claude_code_judge_compares_two_outputs():
    runner = FakeRunner({"first": GOOD, "second": WEAK, "preferred": "first",
                         "reason": "first is right"})
    first, second, preferred, reason = ClaudeCodeJudge(runner=runner).compare(
        "task", "output one", "output two")
    assert (first.accuracy, second.accuracy, preferred) == (5, 2, "first")
    prompt = runner.prompts[0]
    assert prompt.index("output one") < prompt.index("output two")


# ---------------------------------------------------------- audit --judge
def test_audit_records_the_judges_score_when_asked(registry):
    spec = registry.get("code-review-agent")
    judge = FakeJudge()
    record = audit_agent(registry, spec, DryRunExecutor(), judge=judge)
    assert record["judge"]["accuracy"] == 5 and record["judge"]["reason"]
    assert judge.shown  # the full output, not the stored excerpt
    assert "judge" not in audit_agent(registry, spec, DryRunExecutor())


def test_a_judge_failure_is_recorded_not_fatal(registry):
    class Broken:
        def score(self, request, output):
            raise ExecutionError("judge: Claude Code reported error")

    record = audit_agent(registry, registry.get("code-review-agent"), DryRunExecutor(),
                         judge=Broken())
    assert record["status"] in ("OPERATIONAL", "PARTIALLY OPERATIONAL")
    assert "error" in record["judge"]


def test_only_limits_the_audit_to_named_agents(registry):
    todo = pending(registry, {}, only=frozenset({"docker-agent", "code-review-agent"}))
    assert {s.agent_id for s in todo} == {"docker-agent", "code-review-agent"}
    with pytest.raises(ValueError, match="unknown agent"):
        pending(registry, {}, only=frozenset({"nope"}))
    assert AuditConfig.__dataclass_fields__["judge"].default is None


# ------------------------------------------------------------ comparison
def test_the_benchmark_spans_the_domains(registry):
    specs = [registry.get(a) for a in COMPARE_AGENTS]
    assert len(specs) == 10 and len({s.domain for s in specs}) == 10


def test_the_generic_agent_matches_phase_and_tier_but_has_no_specialty(registry):
    from sati.remits import remit_for

    spec = registry.get("appsec-reviewer")
    generic = generic_for(spec)
    assert (generic.phase, generic.tier) == (spec.phase, spec.tier)
    assert generic.agent_id not in {s.agent_id for s in registry.all()}
    assert remit_for(generic) == ""


def test_the_shared_request_does_not_name_the_role(registry):
    spec = registry.get("appsec-reviewer")
    assert spec.name in build_request(spec)
    assert spec.name not in neutral_request(spec)


def side_executor():
    return DryRunExecutor({
        **{a: ExecutionResult("specialist summary", "specialist deliverable " * 20,
                              input_tokens=100, output_tokens=50, turns=3)
           for a in COMPARE_AGENTS},
        "generic-engineer": ExecutionResult("generic summary", "generic deliverable " * 20,
                                            input_tokens=80, output_tokens=40, turns=2),
    })


def test_compare_one_judges_blind_and_maps_the_winner_back(registry):
    for agent_id in COMPARE_AGENTS[:4]:  # covers both presentation orders
        spec = registry.get(agent_id)
        judge = FakeJudge()
        record = compare_one(spec, side_executor(), judge)
        assert record["winner"] == "specialist"
        assert record["specialist"]["score"]["accuracy"] == 5
        assert record["generic"]["score"]["accuracy"] == 2
        assert record["specialist"]["tokens"] == 150 and record["generic"]["tokens"] == 120
        request, first, second = judge.shown[0]
        assert spec.name not in request  # the judge is not told which side is which


def test_both_presentation_orders_are_used(registry):
    firsts = set()
    for agent_id in COMPARE_AGENTS:
        judge = FakeJudge()
        compare_one(registry.get(agent_id), side_executor(), judge)
        firsts.add("specialist" in judge.shown[0][1])
    assert firsts == {True, False}


def test_compare_records_a_failed_side(registry):
    def boom(task):
        raise ExecutionError("generic-engineer: timed out")

    executor = DryRunExecutor({"generic-engineer": boom})
    record = compare_one(registry.get("docker-agent"), executor, FakeJudge())
    assert record["winner"] == "specialist"
    assert "timed out" in record["generic"]["error"]


def test_run_compare_saves_and_resumes(registry, tmp_path):
    judge = FakeJudge()
    agents = COMPARE_AGENTS[:2]
    run_compare(registry, side_executor(), judge, tmp_path, agents, log=lambda line: None)
    saved = json.loads((tmp_path / "compare.json").read_text(encoding="utf-8"))
    assert [r["agent_id"] for r in saved] == list(agents)
    calls = len(judge.shown)
    run_compare(registry, side_executor(), judge, tmp_path, agents, log=lambda line: None)
    assert len(judge.shown) == calls  # nothing re-run


def test_render_compare_totals(registry):
    records = [compare_one(registry.get(a), side_executor(), FakeJudge())
               for a in COMPARE_AGENTS[:3]]
    text = render_compare(records)
    assert "specialist wins 3" in text and "generic wins 0" in text


# ------------------------------------------------------------------ CLI
def test_audit_judge_and_only_flags_reach_the_config(monkeypatch, tmp_path):
    import sati.audit as audit
    from sati.cli import main

    seen = {}
    monkeypatch.setattr(audit, "run_audit",
                        lambda registry, executor, config, log: seen.setdefault("c", config))
    assert main(["audit", "--judge", "--only", "docker-agent", "--out", str(tmp_path)]) == 0
    assert isinstance(seen["c"].judge, ClaudeCodeJudge)
    assert seen["c"].only == frozenset({"docker-agent"})


def test_compare_status_and_unknown_agents(tmp_path, capsys):
    from sati.cli import main

    assert main(["compare", "--status", "--out", str(tmp_path)]) == 0
    assert "no comparisons yet" in capsys.readouterr().out
    assert main(["compare", "--agents", "nope", "--out", str(tmp_path)]) == 2


# ------------------------------------- round 2: line numbers, bigger benchmark
def test_the_sample_code_is_shown_with_line_numbers(registry):
    from sati.audit import SAMPLE_CODE

    request = build_request(registry.get("code-review-agent"))
    lines = SAMPLE_CODE.splitlines()
    paginate = next(n for n, line in enumerate(lines, start=1) if "def paginate" in line)
    assert f"{paginate:>3}| def paginate" in request


def test_quoting_the_code_without_numbers_still_counts_as_an_echo(registry):
    from sati.audit import _own_words

    spec = registry.get("code-review-agent")
    quoted = "    end = start + page_size + 1\nThis is an off-by-one."
    assert "page_size + 1" not in _own_words(spec, quoted)


def test_benchmark_agents_takes_n_per_domain_keeping_the_hand_picked_first(registry):
    from sati.compare import benchmark_agents

    picked = benchmark_agents(registry, per_domain=2)
    domains = {s.domain for s in registry.all()}
    assert len(picked) == 2 * len(domains) == len(set(picked))
    assert all(sum(registry.get(a).domain == d for a in picked) == 2 for d in domains)
    assert set(COMPARE_AGENTS) <= set(picked)
    assert set(COMPARE_AGENTS) <= set(benchmark_agents(registry, per_domain=1))


def test_compare_per_domain_flag(monkeypatch, tmp_path):
    import sati.compare as compare
    from sati.cli import main

    seen = {}
    monkeypatch.setattr(compare, "run_compare",
                        lambda registry, executor, judge, out, agents, conc, log, repeats=1:
                        seen.setdefault("agents", agents))
    assert main(["compare", "--per-domain", "2", "--out", str(tmp_path)]) == 0
    assert len(seen["agents"]) == 28  # 14 domains
