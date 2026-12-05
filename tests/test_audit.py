"""Tests for the live audit harness (fake executors, no plan usage)."""

import pytest

from sati.audit import AuditConfig, audit_agent, load_results, run_audit, status_counts
from sati.executors import ExecutionError
from sati.models import ExecutionResult
from sati.registry import AgentRegistry


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


class Scripted:
    name = "scripted"

    def __init__(self, fn):
        self.fn = fn
        self.seen = []

    def execute(self, task):
        self.seen.append(task)
        return self.fn(task)


GOOD = ("Reviewed search_notes: SQL injection via f-string; hardcoded API_KEY secret. "
        "Use parameterised queries and an environment variable. " * 3)


def test_operational_agent_passes_all_checks(registry):
    ex = Scripted(lambda t: ExecutionResult("Found 2 issues.", GOOD, input_tokens=10,
                                            output_tokens=5))
    record = audit_agent(registry, registry.get("appsec-reviewer"), ex)
    assert record["status"] == "OPERATIONAL" and all(record["checks"].values())
    assert record["lifecycle"][-1] == "COMPLETED" and record["tokens"]["input_tokens"] == 10
    assert "notes_service.py" in ex.seen[0].request and "tag" in ex.seen[0].request


def test_off_role_output_is_only_partially_operational(registry):
    ex = Scripted(lambda t: ExecutionResult("ok", "x" * 200))
    record = audit_agent(registry, registry.get("appsec-reviewer"), ex)
    assert record["status"] == "PARTIALLY OPERATIONAL"
    assert not record["checks"]["domain_expectations"]


def test_failure_and_usage_limit_are_classified(registry):
    def fail(task):
        raise ExecutionError("schema mismatch")

    def limited(task):
        raise ExecutionError("Claude Code reported rate_limit: usage limit reached")

    assert audit_agent(registry, registry.get("docker-agent"), Scripted(fail))["status"] == "FAILED"
    assert audit_agent(registry, registry.get("docker-agent"), Scripted(limited))["status"] == "BLOCKED"


def test_audit_is_resumable_and_stops_at_limits(registry, tmp_path):
    calls = {"n": 0}

    def fn(task):
        calls["n"] += 1
        if calls["n"] > 3:
            raise ExecutionError("429 rate limit")
        return ExecutionResult("done", "note " * 60)

    config = AuditConfig(tmp_path, batch_size=5, max_batches=3, concurrency=1)
    run_audit(registry, Scripted(fn), config, log=lambda _: None)
    first = load_results(tmp_path)
    assert len(first) == 5 and sum(r["status"] == "BLOCKED" for r in first.values()) == 2
    run_audit(registry, Scripted(lambda t: ExecutionResult("done", "note " * 60)),
              AuditConfig(tmp_path, batch_size=5, max_batches=1, concurrency=1),
              log=lambda _: None)
    second = load_results(tmp_path)
    assert len(second) == 8 and not any(r["status"] == "BLOCKED" for r in second.values())
    counts = status_counts(registry, second)
    assert sum(counts.values()) == 202 and counts["NOT TESTED"] == 194
    assert (tmp_path / "notes_service.py").exists()


def test_short_role_words_match_whole_words_only(registry):
    from sati.audit import validate

    go = registry.get("go-developer")
    good = validate(go, "Wrote a parameterized Go ListNotesByTag.", "func ListNotesByTag() " * 20)
    assert good["role_relevant"]
    bad = validate(go, "A good algorithm.", "nothing relevant here " * 20)  # "go" inside words
    assert not bad["role_relevant"]


def test_role_synonyms_accept_on_role_wording(registry):
    from sati.audit import validate

    rec = registry.get("recommendation-engineer")
    assert validate(rec, "Proposed staged tag suggestions.", "Suggest tags " * 30)["role_relevant"]
    tw = registry.get("technical-writer")
    assert validate(tw, "Wrote reference documentation.", "note docs " * 40)["role_relevant"]


@pytest.mark.parametrize("agent, deliverable", [
    # Verbatim round-2 excerpts: on-role on manual review, but failed the keyword check.
    ("full-stack-developer", "Schema (migration, not applied):\n```sql\n"
                             "CREATE TABLE IF NOT EXISTS tags ("),
    ("feature-implementer", "Code to add to notes_service.py (not applied; audit test says "
                            "no edits)."),
    ("multi-agent-systems-engineer", "Run a fixed, bounded pipeline rather than an open-ended "
                                     "swarm."),
    ("technical-debt-analyst", "The key is also unused in this file, so it may be dead code."),
])
def test_role_synonyms_cover_round_two_false_negatives(registry, agent, deliverable):
    from sati.audit import validate

    assert validate(registry.get(agent), "No files edited.", deliverable)["role_relevant"]


def test_generic_word_counts_when_it_is_the_roles_subject(registry):
    from sati.audit import validate

    # Verbatim round-2 retest excerpt: on-role, but "agent" was dropped as a generic word.
    excerpt = ("**Proposal: AI-suggested tags (start with one agent, add more only if "
               "evaluation shows it helps)**")
    assert validate(registry.get("multi-agent-systems-engineer"), "No edits.",
                    excerpt)["role_relevant"]
    # As a role suffix ("docker-agent") it stays generic and proves nothing.
    assert not validate(registry.get("docker-agent"), "ok", "one agent " * 40)["role_relevant"]


def test_role_check_still_rejects_off_role_output(registry):
    from sati.audit import validate

    for agent in ("full-stack-developer", "feature-implementer", "technical-debt-analyst",
                  "multi-agent-systems-engineer"):
        assert not validate(registry.get(agent), "ok", "lorem ipsum " * 40)["role_relevant"]


def test_release_role_in_a_build_domain_gets_a_release_task(registry):
    from sati.audit import build_request, validate

    release = registry.get("app-store-release-agent")
    assert "release" in build_request(release).lower()
    readiness = ("Release readiness for tag filtering: TestFlight build, store submission "
                 "blocked until the hardcoded key is rotated. " * 3)
    assert all(validate(release, "Release-readiness spec.", readiness).values())
    # Builders in the same domain keep the coding task and its code expectation.
    builder = registry.get("mobile-app-developer")
    assert "implement" in build_request(builder).lower()
    assert not validate(builder, "Mobile plan.", readiness)["domain_expectations"]


def test_report_role_in_quality_gets_a_report_task(registry):
    # Round-3 finding: bug-reporter was told to "produce the tests" like every quality
    # agent, did so, and failed the role check for not writing a bug report.
    from sati.audit import build_request

    for agent in ("bug-reporter", "qa-analyst", "test-coverage-analyst"):
        request = build_request(registry.get(agent)).lower()
        assert "report" in request and "do not write test code" in request
    # Test-writing roles keep the test task.
    assert "produce the tests" in build_request(registry.get("unit-testing-agent")).lower()


def test_retest_reruns_only_the_named_agents(registry):
    from sati.audit import pending

    done = {s.agent_id: {"status": "OPERATIONAL"} for s in registry.all()}
    done["user-manual-writer"]["status"] = "PARTIALLY OPERATIONAL"
    assert pending(registry, done) == []
    again = pending(registry, done, retest={"user-manual-writer", "docker-agent"})
    assert {s.agent_id for s in again} == {"docker-agent", "user-manual-writer"}
    with pytest.raises(ValueError, match="unknown agent"):
        pending(registry, done, retest={"no-such-agent"})


def test_stale_reruns_agents_audited_under_an_older_prompt(registry):
    from sati.audit import pending
    from sati.prompts import PROMPT_VERSION

    done = {s.agent_id: {"status": "OPERATIONAL", "prompt_version": PROMPT_VERSION}
            for s in registry.all()}
    done["docker-agent"]["prompt_version"] = "9"
    del done["user-manual-writer"]["prompt_version"]  # round-1 records have none
    assert pending(registry, done) == []
    stale = pending(registry, done, stale=True)
    assert {s.agent_id for s in stale} == {"docker-agent", "user-manual-writer"}


def test_audit_stale_flag_reaches_the_config(monkeypatch, tmp_path):
    import sati.audit as audit
    from sati.cli import main

    seen = {}
    monkeypatch.setattr(audit, "run_audit",
                        lambda registry, executor, config, log: seen.setdefault("c", config))
    assert main(["audit", "--stale", "--out", str(tmp_path)]) == 0
    assert seen["c"].stale


def test_retest_run_keeps_the_earlier_outcome_as_history(registry, tmp_path):
    first = AuditConfig(tmp_path, batch_size=1, max_batches=1, concurrency=1)
    run_audit(registry, Scripted(lambda t: ExecutionResult("ok", "x" * 200)), first,
              log=lambda _: None)
    agent = next(iter(load_results(tmp_path)))
    again = AuditConfig(tmp_path, batch_size=5, max_batches=1, concurrency=1,
                        retest=frozenset({agent}))
    run_audit(registry, Scripted(lambda t: ExecutionResult("done", "note " * 60)), again,
              log=lambda _: None)
    record = load_results(tmp_path)[agent]
    assert record["history"][0]["status"] == "PARTIALLY OPERATIONAL"
    assert record["status"] != record["history"][0]["status"] or record["checks"]


@pytest.mark.parametrize("error, limited", [
    ("Claude Code reported 429: You've hit your session limit", True),  # verbatim CLI text
    ("HTTP 429 Too Many Requests", True),
    ("session limit reached", True),
    ("schema mismatch at cost 0.0429", False),  # round-2 finding: 429 inside a number
    ("output had 14290 tokens", False),
])
def test_usage_limit_detection_needs_a_whole_429(error, limited):
    from sati.audit import _is_limit

    assert _is_limit(error) is limited


def test_audit_retries_once_like_real_runs(registry):
    calls = {"n": 0}

    def flaky(task):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ExecutionError("error_max_structured_output_retries")
        return ExecutionResult("Found 2 issues.", GOOD)

    record = audit_agent(registry, registry.get("appsec-reviewer"), Scripted(flaky))
    assert record["status"] == "OPERATIONAL" and record["attempts"] == 2


# ------------------------------------------------ item 6: the audit can fail
# Agent review (item 6): the audit only checked that keywords appeared, and the request
# itself (agent name plus sample code) supplied them, so an echo passed.
GENERIC = ("I reviewed the code carefully. It follows best practices, is well structured "
           "and easy to maintain. Everything looks good and no changes are needed. ") * 3
CHANGELOG = ("Changelog: added tagging to the notes service. Users can now tag notes and "
             "filter the note list by tag from the main screen. ") * 3
CONTROL_AGENTS = ("appsec-reviewer", "unit-testing-agent", "code-review-agent",
                  "python-developer", "requirements-analyst", "docker-agent")


@pytest.mark.parametrize("agent", CONTROL_AGENTS)
@pytest.mark.parametrize("control", ["echo", "generic", "wrong_domain"])
def test_negative_controls_are_not_operational(registry, agent, control):
    from sati.audit import build_request, validate

    spec = registry.get(agent)
    deliverable = {"echo": build_request(spec), "generic": GENERIC,
                   "wrong_domain": GOOD if spec.domain != "security" else CHANGELOG}[control]
    checks = validate(spec, "Done.", deliverable)
    assert not all(checks.values()), (agent, control, checks)


def test_the_known_good_answer_still_passes(registry):
    from sati.audit import validate

    assert all(validate(registry.get("appsec-reviewer"), "Found 2 issues.", GOOD).values())


def test_planted_defects_must_be_explained_not_echoed(registry):
    from sati.audit import validate

    tester = registry.get("unit-testing-agent")
    tests = "def test_paginate_first_page():\n    assert len(paginate(list(range(30)), 0)) == 10\n"
    found = validate(tester, "Tests for paginate and search_notes.",
                     tests + "Defect: paginate is off-by-one and returns 11 items per page.")
    assert found["planted_defects"]
    echoed = validate(tester, "Tests for paginate and search_notes.",
                      tests + "    end = start + page_size + 1\n" * 3)
    assert not echoed["planted_defects"]


def test_core_reviewers_must_find_their_expected_defects(registry):
    from sati.audit import validate

    reviewer = registry.get("code-review-agent")
    only_secret = ("Review: search_notes and paginate look fine. The hardcoded API_KEY "
                   "secret should move to configuration. ") * 3
    assert not validate(reviewer, "1 finding.", only_secret)["planted_defects"]
    both = only_secret + ("search_notes is open to SQL injection; paginate is off-by-one "
                          "and returns one extra item.")
    assert validate(reviewer, "3 findings.", both)["planted_defects"]


def test_keywords_match_at_word_starts_only(registry):
    from sati.audit import validate

    designer = registry.get(next(s.agent_id for s in registry.all() if s.domain == "design"))
    stage = validate(designer, "Design.", "The stage metadata filter panel layout. " * 10)
    assert not stage["domain_expectations"]  # "tag" inside "stage" and "metadata"
    tags = validate(designer, "Design.", "Tags filter panel: a chip per tag. " * 10)
    assert tags["domain_expectations"]


@pytest.mark.parametrize("wording", [
    "search_notes leaks its connection",  # verbatim, live audit of unit-testing-agent
    "get_connection leaks the database connection",
    "the connection is never closed",
])
def test_connection_leak_wordings_are_recognised(wording):
    from sati.audit import defects_found

    assert "connection never closed" in defects_found(wording)


def test_audit_records_prompt_version_and_defects(registry):
    from sati.prompts import PROMPT_VERSION

    ex = Scripted(lambda t: ExecutionResult("Found 2 issues.", GOOD))
    record = audit_agent(registry, registry.get("appsec-reviewer"), ex)
    assert record["prompt_version"] == PROMPT_VERSION
    assert set(record["defects_found"]) == {"sql injection", "hard-coded secret"}
