"""Golden routing suite (round-3 review, P1.4): realistic requests -> expected plans.

Every request here was either a round-3 probe or a round-2 live workflow. A change to
the catalog, the analyzer or the companion rules that breaks one of them fails CI.
"""

import json

import pytest

from sati.analyzer import AnalysisError, HeuristicAnalyzer, candidates
from sati.approval import Risk, assess_risk
from sati.cli import main
from sati.intent import Intent, classify_intent
from sati.planner import build_plan
from sati.registry import AgentRegistry

Q, I, C = Intent.QUESTION, Intent.INVESTIGATE, Intent.CHANGE
BUILD_COMPANIONS = {"unit-testing-agent", "code-review-agent"}


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


# (request, intent, must include, must exclude)
GOLDEN = [
    # Round-3 probes.
    ("Fix the typo in README.md", C, {"technical-writer"}, BUILD_COMPANIONS),
    ("Why is the login page slow?", I, {"root-cause-analyst", "performance-optimiser"},
     BUILD_COMPANIONS | {"api-security-agent"}),
    ("Add pagination to the /users endpoint in api.py", C,
     {"python-developer"} | BUILD_COMPANIONS, set()),
    ("Refactor the payment module and remove dead code", C,
     {"refactoring-agent", "dead-code-cleaner"} | BUILD_COMPANIONS, set()),
    ("Explain how the orchestrator retries failed agents", Q, {"software-architect"},
     BUILD_COMPANIONS),
    ("Make the checkout flow faster and more secure", C,
     {"feature-implementer"} | BUILD_COMPANIONS, set()),
    ("Update the dependencies", C, {"feature-implementer", "dependency-auditor"}
     | BUILD_COMPANIONS, set()),
    # Round-2 live workflows.
    ("Add a count_by_tag() method to NoteStore in notes.py. Add a unit test.", C,
     {"python-developer"} | BUILD_COMPANIONS, set()),
    ("Fix the off-by-one bug in paginate() in pagination.py and add a regression test.", C,
     {"python-developer", "unit-testing-agent"}, set()),
    ("Security assessment of notes_service.py. Do not change any code.", I,
     {"appsec-reviewer"}, BUILD_COMPANIONS),
    ("Write a technical document and a user guide for notes_service.py.", C,
     {"technical-writer"}, set()),
    ("Add Google authentication to my existing React and FastAPI application.", C,
     {"authentication-authorisation-agent", "api-security-agent",
      "integration-testing-agent"} | BUILD_COMPANIONS, set()),
    # Live approval run: a gated specialist must not get an ungated twin that does
    # its work without approval; the file-named language agent is only a fallback.
    ("Remove the dead code from pricing.py", C, {"dead-code-cleaner"} | BUILD_COMPANIONS,
     {"python-developer"}),
    # Others.
    ("Speed up the React dashboard rendering", C, {"web-performance-engineer"}, set()),
    ("Could you add input validation to the signup form?", C, BUILD_COMPANIONS, set()),
    ("Review the code quality of the payments module", I, {"code-review-agent"},
     {"unit-testing-agent"}),
    ("What does the cache module do?", Q, set(), BUILD_COMPANIONS),
]


# Agent review (item 8): one request per domain at least, expected plans set by what
# the request needs, not by what the analyzer happened to pick.
CORPUS = [
    ("Add a Dockerfile and a GitHub Actions workflow that runs the tests", C,
     {"docker-agent", "ci-cd-engineer"}, set()),
    ("Write a database migration that adds a tags table with an index on name", C,
     {"data-migration-agent"}, set()),
    ("Add dark mode to the Vue settings page", C, {"frontend-developer"} | BUILD_COMPANIONS,
     set()),
    ("Add push notifications to the Android app", C, {"push-notification-engineer"}, set()),
    ("Add an LLM-generated summary for each note using the Claude API", C,
     {"llm-integration-engineer"} | BUILD_COMPANIONS, set()),
    ("Rotate the hard-coded API key in billing.py into an environment variable", C,
     {"secrets-manager"}, set()),
    ("Write end-to-end tests for the checkout flow with Playwright", C,
     {"e2e-testing-agent"}, set()),
    ("Why do the integration tests fail intermittently on CI?", I, {"root-cause-analyst"},
     set()),
    ("Add type hints to utils.py and fix the mypy errors", C,
     {"python-developer", "type-safety-reviewer"}, set()),
    ("Create a Kubernetes deployment manifest for the notes service", C,
     {"kubernetes-agent"}, set()),
    ("Add rate limiting to the login endpoint", C, {"api-security-agent"} | BUILD_COMPANIONS,
     set()),
    ("Write a changelog entry for version 2.3", C, {"changelog-writer"}, BUILD_COMPANIONS),
    ("Is our use of bcrypt for password hashing correct?", Q, {"cryptography-specialist"},
     BUILD_COMPANIONS),
    ("Add a Go HTTP handler that lists notes by tag", C, {"go-developer"} | BUILD_COMPANIONS,
     {"python-developer"}),
    ("Translate the app's UI strings into French and German", C, {"localisation-agent"},
     set()),
    ("Upgrade Django from 3.2 to 4.2", C, {"dependency-upgrader"} | BUILD_COMPANIONS, set()),
    ("Add a GraphQL endpoint for notes", C, {"graphql-developer"}, set()),
    ("Design the data model for a multi-tenant invoicing system", C, {"data-modeler"}, set()),
    ("Write user stories and acceptance criteria for a notes sharing feature", C,
     {"user-story-writer", "acceptance-criteria-author"}, set()),
    ("Make the signup form accessible to screen reader users", C,
     {"accessibility-specialist"}, set()),
    ("Set up Prometheus metrics for the API", C, {"monitoring-agent"}, set()),
    # Full scenarios with exact plans: tests/test_academic.py.
    ("Convert my MSc dissertation into a journal paper", C,
     {"academic-researcher", "manuscript-editor", "manuscript-reviewer"},
     BUILD_COMPANIONS | {"feature-implementer"}),
]


# Fixed routing bugs (agent review, item 8 backlog): each was a strict xfail. The
# reason says what went wrong before the fix.
FIXED_BUGS = [
    ("Analyse the audit module and suggest improvements. Do not edit files.", I,
     set(), {"dependency-auditor"}),  # 'audit' was read as dependency auditing
    ("Design the data model for a multi-tenant invoicing system", C, {"data-modeler"},
     {"ml-engineer", "ui-ux-designer"}),  # 'model' read as ML, 'design' as UI
    ("Write user stories and acceptance criteria for a notes sharing feature", C,
     {"user-story-writer", "acceptance-criteria-author"},
     {"feature-implementer"}),  # a writing request pulled in an implementer
    ("Make the signup form accessible to screen reader users", C,
     {"accessibility-specialist"},
     {"authentication-authorisation-agent"}),  # 'signup' was read as an auth task
    ("Reduce the memory usage of the CSV import job", C, {"performance-optimiser"},
     set()),  # only a report-only analyst was planned
    ("Set up Prometheus metrics for the API", C, {"monitoring-agent"},
     {"analytics-engineer"}),  # 'metrics' was read as product analytics
    ("How should we structure the monorepo for the web and mobile apps?", Q,
     {"software-architect"}, set()),  # a structure question got no architect
    ("Write end-to-end tests for the checkout flow with Playwright", C,
     {"e2e-testing-agent"}, {"feature-implementer", "solution-architect"}),
    ("Add a Dockerfile and a GitHub Actions workflow that runs the tests", C,
     {"docker-agent", "ci-cd-engineer"}, {"business-analyst"}),  # 'workflow'
    ("Our API leaks stack traces in error responses; fix it", C,
     {"api-security-agent"}, {"tech-stack-advisor"}),  # no security agent; 'stack'
]

# Guards: a trigger that now needs support still works when the request supports it.
GUARDS = [
    ("Run a dependency audit for known CVEs", C, {"dependency-auditor"}, set()),
    ("Train a model to predict customer churn", C, {"ml-engineer"}, set()),
    ("Add a signup page that stores the password hash", C,
     {"authentication-authorisation-agent"}, set()),
    ("Add an analytics dashboard with funnel metrics", C, {"analytics-engineer"}, set()),
    ("Map the order approval workflow with the business stakeholders", C,
     {"business-analyst"}, set()),
    ("Which tech stack should we choose for the new reporting service?", Q,
     {"tech-stack-advisor"}, set()),
    ("Design the settings page layout", C, {"ui-ux-designer"}, set()),
    ("Fix the memory leak in the CSV importer", C, {"performance-optimiser"},
     {"api-security-agent"}),
    ("Write a function that parses dates in utils.py", C, {"python-developer"}, set()),
]


def _check_routing(registry, request_text, intent, include, exclude):
    analysis = HeuristicAnalyzer(registry).analyze(request_text)
    chosen = set(analysis.selected_ids)
    assert analysis.intent == intent
    assert chosen, "a plan is never empty"
    assert include <= chosen, f"missing {include - chosen}"
    assert not chosen & exclude, f"unexpected {chosen & exclude}"


@pytest.mark.parametrize("request_text,intent,include,exclude", GOLDEN + CORPUS,
                         ids=[g[0][:40] for g in GOLDEN + CORPUS])
def test_golden_routing(registry, request_text, intent, include, exclude):
    _check_routing(registry, request_text, intent, include, exclude)


@pytest.mark.parametrize("request_text,intent,include,exclude", FIXED_BUGS + GUARDS,
                         ids=[g[0][:40] for g in FIXED_BUGS + GUARDS])
def test_fixed_routing_bugs_and_their_guards(registry, request_text, intent, include, exclude):
    _check_routing(registry, request_text, intent, include, exclude)


def test_corpus_covers_every_domain(registry):
    planned = set()
    for request_text, *_ in GOLDEN + CORPUS:
        planned |= set(HeuristicAnalyzer(registry).analyze(request_text).selected_ids)
    domains = {registry.get(a).domain for a in planned}
    assert domains == {s.domain for s in registry.all()}, \
        {s.domain for s in registry.all()} - domains


@pytest.mark.parametrize("text,expected", [
    ("Why does the build fail on Windows?", I),
    ("How does the cache invalidate entries?", Q),
    ("Explain the lifecycle states", Q),
    ("Please review api.py for SQL injection", I),
    ("Audit the auth module without changing code", I),
    ("Can you fix the failing test?", C),
    ("Could you explain the retry policy?", Q),
    ("Deploy the API to production", C),
    ("Containerise the API with Docker", C),
    ("zzzz qqqq", C),
])
def test_intent_rules(text, expected):
    assert classify_intent(text) == expected


def test_master_override_of_intent_and_agents_keeps_companions(registry):
    analyzer = HeuristicAnalyzer(registry, intent=Intent.CHANGE,
                                 agents=("python-developer",))
    analysis = analyzer.analyze("Why is the login page slow?")
    assert analysis.analyzer == "master" and analysis.intent == Intent.CHANGE
    assert {"python-developer"} | BUILD_COMPANIONS <= set(analysis.selected_ids)


def test_master_cannot_choose_unknown_agents(registry):
    with pytest.raises(AnalysisError, match="no-such-agent"):
        HeuristicAnalyzer(registry, agents=("no-such-agent",))


def test_candidates_shortlist_has_matches_then_generalists(registry):
    shortlist = candidates(registry, "Speed up the React dashboard", 5)
    ids = [c["agent_id"] for c in shortlist]
    assert ids[0] != "requirements-analyst" and "feature-implementer" in ids
    assert len(ids) == len(set(ids)) and all(c["agent_id"] in registry for c in shortlist)


@pytest.mark.parametrize("request_text,risk", [
    ("Explain the lifecycle states", Risk.LOW),
    ("Why is the login page slow?", Risk.LOW),
    ("Add pagination to the /users endpoint in api.py", Risk.MEDIUM),
    ("Refactor the payment module and remove dead code", Risk.HIGH),
    ("Deploy the API to production", Risk.IRREVERSIBLE),
])
def test_plan_risk(registry, request_text, risk):
    plan = build_plan(registry, HeuristicAnalyzer(registry).analyze(request_text), 4)
    assert assess_risk(plan) == risk


def test_plan_json_carries_intent_risk_candidates(capsys):
    assert main(["plan", "--json", "--candidates", "5", "Explain the lifecycle states"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["intent"] == "question" and payload["direct_answer"] is True
    assert payload["risk"] == "low" and payload["candidates"]
    assert all(a["permissions"].startswith("Read-only")
               for stage in payload["stages"] for a in stage["agents"])


def test_plan_json_with_master_agents(capsys):
    assert main(["plan", "--json", "--agents", "backend-developer",
                 "Make checkout faster"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["analyzer"] == "master"
    assert {"backend-developer"} | BUILD_COMPANIONS <= set(payload["agent_ids"])
    assert main(["plan", "--json", "--agents", "nope", "x"]) == 2
