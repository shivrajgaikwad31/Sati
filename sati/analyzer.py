"""Task analysis: decide which registered agents a request actually needs.

Two analyzers share one post-processing policy (``apply_selection_policy``):

* HeuristicAnalyzer: keyword scoring, offline and deterministic.
* ClaudeAnalyzer (in ``sati.claude``): asks Claude to choose from the registry.

Either way, the Master Agent's rules (per-domain caps, companion agents)
are applied afterwards, so selection policy stays centrally controlled.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Protocol

from sati.academic import academic_selection, is_academic_plan, is_academic_request
from sati.approval import AGENT_SENSITIVITY
from sati.intent import Intent, classify_intent, has_no_change_phrase, is_diagnostic
from sati.models import Complexity, Phase, Selection, TaskAnalysis
from sati.registry import AgentRegistry

SYNONYMS: dict[str, str] = {
    "authentication": "auth", "authorization": "auth", "authorisation": "auth",
    "signin": "login", "sign-in": "login", "log-in": "login",
    "test": "testing", "tests": "testing", "tested": "testing",
    "postgresql": "postgres", "k8s": "kubernetes", "golang": "go",
    "optimize": "optimise", "optimization": "optimise", "localization": "localisation",
    "containerise": "docker", "containerize": "docker", "deploying": "deploy",
    "migrations": "migration", "endpoints": "api", "apis": "api",
    "vulnerabilities": "vulnerability", "documentation": "docs", "cves": "cve",
    "statistical": "statistics", "proof-read": "proofread", "copyediting": "copy-edit",
}

# Routing bugs found by the golden corpus (agent review, item 8): a generic word
# that is also one agent's trigger picked that agent for unrelated work ("audit
# the module", "data model", "stack traces", "GitHub Actions workflow"). For these
# agents the listed triggers count only alongside another of the agent's own
# triggers or one of the listed context words.
NEEDS_SUPPORT: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    agent_id: (frozenset(weak.split()), frozenset(context.split()))
    for agent_id, weak, context in (
        ("dependency-auditor", "audit",
         "dependency package packages vulnerability vulnerable lockfile npm pip licence "
         "license"),
        ("ml-engineer", "model",
         "predict prediction classifier inference neural embedding embeddings dataset "
         "fine-tune"),
        ("authentication-authorisation-agent", "signup",
         "password register registration account accounts session credentials verify "
         "verification"),
        ("analytics-engineer", "metrics", "funnel tracking events warehouse bi report reports"),
        ("business-analyst", "workflow", "stakeholder stakeholders approval approvals"),
        ("tech-stack-advisor", "stack",
         "technology technologies library libraries language database recommend compare"),
        ("solution-architect", "end-to-end", "architecture system systems platform"),
        ("ui-ux-designer", "design",
         "page form layout interface user users wireframe mockup visual theme button "
         "navigation"),
        # "Update references to the old API" is code work, not a bibliography.
        ("academic-researcher", "citation citations references",
         "paper papers manuscript dissertation thesis article bibliography doi journal "
         "literature"),
    )
}

KNOWN_TECHNOLOGIES = frozenset(
    "react vue angular svelte nextjs nuxt typescript tailwind fastapi django flask "
    "express nestjs node spring quarkus go rust dotnet php laravel graphql postgres "
    "mysql sqlite mongodb redis elasticsearch kafka docker kubernetes terraform aws "
    "azure gcp flutter swift kotlin react-native python java oauth jwt".split()
)

NEW_APP_PATTERN = re.compile(
    r"\b(new|from scratch|greenfield)\b.*\b(app|application|platform|product|website|system)\b"
    r"|\b(build|create|make)\b\s+(an?|the)\s+(\w+\s+){0,3}(app|application|platform|website)\b"
)

# Domains whose agents are language/framework variants of one role: a React
# request needs one frontend developer, not three. Other domains hold distinct
# responsibilities (Docker vs deployment), so every match there is kept.
CAPPED_DOMAINS = frozenset({"frontend", "backend", "mobile"})
# Distinct responsibilities that happen to live in a capped domain (round-3 review:
# a performance request lost its performance engineer to the frontend developer).
UNCAPPED_AGENTS = frozenset({"web-performance-engineer", "mobile-performance-engineer",
                             "pwa-developer"})
# Agents in other domains that write the same artefact: keep one per request
# unless another matches strongly (audit: two agents wrote duplicate tech docs).
OVERLAP_GROUPS: dict[str, str] = {
    agent_id: "general-docs"
    for agent_id in ("documentation-agent", "technical-writer", "onboarding-guide-writer")
}
STRONG_MATCH = 2

# A file named in the request says which language specialist is needed
# (audit: "notes.py" selected no coding agent at all).
EXTENSION_TOKENS: dict[str, str] = {
    ".py": "python", ".ts": "typescript", ".tsx": "typescript", ".js": "javascript",
    ".jsx": "javascript", ".java": "java", ".go": "go", ".rs": "rust", ".cs": "csharp",
    ".php": "php", ".kt": "kotlin", ".swift": "swift", ".sql": "sql", ".vue": "vue",
    ".dart": "dart",
}


class AnalysisError(RuntimeError):
    pass


class TaskAnalyzer(Protocol):
    name: str

    def analyze(self, request: str) -> TaskAnalysis: ...


CODE_CHANGE_WORDS = frozenset(
    "add implement fix bug refactor change modify update build develop code feature "
    "method function endpoint class".split())
DOC_FILE = re.compile(r"[\w./-]+\.(?:md|rst|txt|adoc)\b")
CODE_FILE = re.compile(r"[\w./-]+(?:" + "|".join(re.escape(e) for e in EXTENSION_TOKENS)
                       + r")\b")

# Fallbacks so a plan is never empty (round-3 review: 3 of 7 probes selected nothing).
QUESTION_FALLBACK = "software-architect"
DIAGNOSE_FALLBACK = "root-cause-analyst"
REVIEW_FALLBACK = "code-review-agent"
IMPLEMENTER_FALLBACK = "feature-implementer"
DOCS_FALLBACK = "technical-writer"
# Agents the Master may always consider, whatever the keywords matched.
GENERALISTS = ("requirements-analyst", "software-architect", "feature-implementer",
               "backend-developer", "frontend-developer", "full-stack-developer",
               "root-cause-analyst", "technical-writer", "code-review-agent",
               "unit-testing-agent", "dependency-upgrader", "performance-optimiser")


def _wants_code_change(lowered: str, tokens: set[str]) -> bool:
    """A named file implies a language specialist only for code-change requests."""
    if has_no_change_phrase(lowered):
        return False
    return bool(tokens & CODE_CHANGE_WORDS)


# "Write end-to-end tests ..." and "Write user stories ..." pulled in a feature
# implementer because no build agent matched. A request that starts with one of
# these verbs and asks for no implementation is delivered by the matched agents.
ARTEFACT_VERBS = frozenset("write draft document prepare produce outline".split())
IMPLEMENT_WORDS = frozenset("add implement fix refactor change modify update build develop"
                            .split())


def artefact_only(request: str) -> bool:
    words = re.findall(r"[a-z]+", request.lower())
    return bool(words) and words[0] in ARTEFACT_VERBS and not set(words) & IMPLEMENT_WORDS


def docs_only(request: str) -> bool:
    """The request names documentation files and no code files."""
    lowered = request.lower()
    return bool(DOC_FILE.search(lowered)) and not CODE_FILE.search(lowered)


def extension_tokens(text: str) -> frozenset[str]:
    """Language tokens implied only by a named file (e.g. "pricing.py" -> "python")."""
    return tokenize(text) - tokenize(text, with_extensions=False)


def tokenize(text: str, *, with_extensions: bool = True) -> frozenset[str]:
    """Lowercase tokens plus synonyms, hyphenated bigrams and a ``new-app`` marker."""
    lowered = text.lower()
    words = re.findall(r"[a-z0-9#.+]+(?:-[a-z0-9]+)*", lowered)
    words = [w.strip(".") for w in words if w.strip(".")]
    normalized = [SYNONYMS.get(w, w) for w in words]
    tokens = set(words) | set(normalized)
    # Pairs from both the raw and the normalised words: "integration tests" must
    # still match an "integration-tests" trigger after "tests" -> "testing".
    for seq in (words, normalized):
        tokens |= {f"{a}-{b}" for a, b in zip(seq, seq[1:])}
    if with_extensions and _wants_code_change(lowered, tokens):
        for word in words:
            dot = word.rfind(".")
            if dot > 0 and word[dot:] in EXTENSION_TOKENS:
                tokens.add(EXTENSION_TOKENS[word[dot:]])
    if NEW_APP_PATTERN.search(lowered):
        tokens.add("new-app")
    return frozenset(tokens)


# Expertise matching (match_expertise): the role phrase before ":" or "(" leads.
LEAD_SPLIT = re.compile(r"[:(]| to | for ")
LEAD_WEIGHT = 3
GENERIC_ROLE_WORDS = frozenset({"agent", "developer", "engineer", "specialist", "and"})
_SUFFIXES = ("ment", "ings", "ing", "ers", "er", "s")
MIN_STEM = 4


def _stem(word: str) -> str:
    """Light suffix stripping so "manager", "management" and "managing" meet."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= MIN_STEM:
            word = word[: -len(suffix)]
            break
    return word[:-1] if word.endswith("e") and len(word) > MIN_STEM else word


def _stems(words: set[str] | frozenset[str]) -> set[str]:
    return {w if "-" in w else _stem(w) for w in words} - GENERIC_ROLE_WORDS


def _supported_matches(agent_id: str, matched: frozenset[str],
                       tokens: frozenset[str]) -> frozenset[str]:
    weak, context = NEEDS_SUPPORT.get(agent_id, (frozenset(), frozenset()))
    if matched & weak and not (matched - weak or tokens & context):
        return matched - weak
    return matched


def score_agents(registry: AgentRegistry, tokens: frozenset[str]) -> dict[str, int]:
    scores = {}
    for spec in registry.all():
        matched = _supported_matches(spec.agent_id, spec.triggers & tokens, tokens)
        if matched:
            scores[spec.agent_id] = len(matched)
    return scores


def overlap_group(registry: AgentRegistry, agent_id: str) -> str | None:
    """Agents in the same group write the same artefact; a request needs only one."""
    return _overlap_group(registry, agent_id)


def _overlap_group(registry: AgentRegistry, agent_id: str) -> str | None:
    if agent_id in UNCAPPED_AGENTS:
        return None
    domain = registry.get(agent_id).domain
    return domain if domain in CAPPED_DOMAINS else OVERLAP_GROUPS.get(agent_id)


def _cap_per_domain(registry: AgentRegistry, scores: dict[str, int]) -> dict[str, int]:
    """In overlapping domains or groups keep the top agent plus any strong matches."""
    by_group: dict[str | None, list[str]] = defaultdict(list)
    for agent_id in scores:  # registry order: generalists are listed first
        by_group[_overlap_group(registry, agent_id)].append(agent_id)
    kept: dict[str, int] = {}
    for group, ids in by_group.items():
        if group is None:
            kept.update({a: scores[a] for a in ids})
            continue
        top = max(ids, key=lambda a: scores[a])  # max() keeps the first on ties
        kept[top] = scores[top]
        extra_threshold = max(STRONG_MATCH, scores[top])
        kept.update({a: scores[a] for a in ids if a != top and scores[a] >= extra_threshold})
    return kept


# Supporting roles that accompany most work and say little about its difficulty.
SUPPORT_DOMAINS = frozenset({"product", "quality", "code-quality"})


def _complexity(registry: AgentRegistry, agent_ids: list[str], new_app: bool) -> Complexity:
    domains = {registry.get(a).domain for a in agent_ids} - SUPPORT_DOMAINS
    if new_app or len(domains) >= 5:
        return Complexity.HIGH
    if len(domains) >= 3:
        return Complexity.MEDIUM
    return Complexity.LOW


EDITING_PHASES = frozenset({Phase.BUILD, Phase.RELEASE})


def _fallbacks(registry: AgentRegistry, chosen: dict[str, str], intent: Intent,
               request: str) -> list[tuple[str, str]]:
    """Agents a plan of this intent cannot do without, so no plan is ever empty."""
    if intent == Intent.QUESTION:
        return [] if chosen else [(QUESTION_FALLBACK, "explains the code base")]
    if intent == Intent.INVESTIGATE:
        if is_diagnostic(request):
            return [(DIAGNOSE_FALLBACK, "diagnosis request: find the root cause")]
        return [] if chosen else [(REVIEW_FALLBACK, "review request")]
    if {registry.get(a).phase for a in chosen} & EDITING_PHASES:
        return []
    if docs_only(request):
        return [(DOCS_FALLBACK, "documentation change with no implementer selected")]
    if chosen and artefact_only(request):
        return []  # e.g. "Write user stories ...": the matched writers deliver it
    # Round-3 probe: "Update the dependencies" planned an auditor and nobody to change code.
    return [(IMPLEMENTER_FALLBACK, "change request with no implementer selected")]


def apply_selection_policy(
    registry: AgentRegistry,
    selections: list[Selection],
    *,
    new_app: bool,
    intent: Intent = Intent.CHANGE,
    request: str = "",
) -> tuple[tuple[Selection, ...], Complexity]:
    """Master Agent companion rules, applied after any analyzer.

    These add the minimum supporting agents that the selected work implies
    (tests and review for code changes, design for multi-layer work). Questions
    and investigations change nothing, so they get no build companions.
    """
    chosen: dict[str, str] = {}
    for sel in selections:
        if sel.agent_id in registry:
            chosen.setdefault(sel.agent_id, sel.reason)
    tokens = tokenize(request)
    if is_academic_request(registry, chosen, tokens):
        return academic_selection(registry, chosen, intent, tokens)

    def add(agent_id: str, reason: str) -> None:
        chosen.setdefault(agent_id, reason)

    complexity = _complexity(registry, list(chosen), new_app)
    for agent_id, reason in _fallbacks(registry, chosen, intent, request):
        add(agent_id, reason)
    phases = {registry.get(a).phase for a in chosen}
    domains = {registry.get(a).domain for a in chosen}

    if intent == Intent.CHANGE:
        if Phase.BUILD in phases:
            add("unit-testing-agent", "code is being written or changed")
            add("code-review-agent", "every code change is reviewed")
            if complexity != Complexity.LOW:
                add("requirements-analyst", "multi-area change needs clear requirements")
                add("software-architect", "multi-area change needs a design")
        if {"frontend", "backend"} <= domains or {"mobile", "backend"} <= domains:
            add("integration-testing-agent", "client and server must work together")
        if "authentication-authorisation-agent" in chosen:
            add("api-security-agent", "auth changes expose API security risks")
        if new_app:
            for agent_id in ("product-manager", "requirements-analyst", "software-architect",
                             "database-architect", "ui-ux-designer", "qa-manager",
                             "documentation-agent"):
                add(agent_id, "standard stage for a new application")

    ordered = [s for s in registry.all() if s.agent_id in chosen]
    result = tuple(Selection(s.agent_id, chosen[s.agent_id]) for s in ordered)
    # Complexity reflects the request itself, not the supporting agents added above.
    return result, complexity


def candidates(registry: AgentRegistry, request: str, limit: int) -> tuple[dict, ...]:
    """Shortlist for the Master: keyword matches by score, then the generalists."""
    scores = score_agents(registry, tokenize(request))
    ranked = sorted(scores, key=lambda a: -scores[a])[:limit]
    return tuple({"agent_id": a, "name": registry.get(a).name, "domain": registry.get(a).domain,
                  "phase": registry.get(a).phase.name, "keyword_score": scores.get(a, 0)}
                 for a in dict.fromkeys([*ranked, *GENERALISTS]))


class HeuristicAnalyzer:
    """Deterministic keyword-based analysis. Needs no network access."""

    name = "heuristic"

    def __init__(self, registry: AgentRegistry, *, intent: Intent | None = None,
                 agents: tuple[str, ...] | None = None):
        """``intent`` and ``agents`` let the Master override the keyword rules.

        Companion rules still apply to a Master-chosen set, so essential checks
        (tests, review, API security) cannot be dropped by choosing agents.
        """
        self._registry = registry
        self._by_name = {spec.name.lower(): spec.agent_id for spec in registry.all()}
        self._intent = intent
        unknown = [a for a in agents or () if a not in registry]
        if unknown:
            raise AnalysisError("unknown agent id(s): " + ", ".join(unknown))
        self._agents = tuple(dict.fromkeys(agents)) if agents else None
        if self._agents is not None:
            self.name = "master"

    def _raw(self, request: str, tokens: frozenset[str]) -> list[Selection]:
        if self._agents is not None:
            return [Selection(a, "chosen by the Master Orchestrator") for a in self._agents]
        scores = _cap_per_domain(self._registry, score_agents(self._registry, tokens))
        # Live approval run: "Remove the dead code from pricing.py" planned the gated
        # dead-code-cleaner and, because a .py file was named, python-developer, which
        # did the same work without approval. A language specialist implied only by a
        # file name is dropped when a build agent that needs approval is in the plan.
        implied = extension_tokens(request)
        by_file = {a for a in scores if self._registry.get(a).triggers & tokens <= implied}
        if any(self._registry.get(a).phase == Phase.BUILD and a in AGENT_SENSITIVITY
               for a in scores if a not in by_file):
            scores = {a: s for a, s in scores.items() if a not in by_file}
        return [
            Selection(a, "matched: " + ", ".join(sorted(self._registry.get(a).triggers & tokens)))
            for a in scores
        ]

    def analyze(self, request: str) -> TaskAnalysis:
        if not request.strip():
            raise AnalysisError("request is empty")
        tokens = tokenize(request)
        intent = self._intent or classify_intent(request)
        new_app = "new-app" in tokens and intent == Intent.CHANGE
        selections, complexity = apply_selection_policy(
            self._registry, self._raw(request, tokens), new_app=new_app, intent=intent,
            request=request)
        notes = ("treated as a new application",) if new_app else ()
        if is_academic_plan(self._registry, (s.agent_id for s in selections)):
            notes += ("academic plan: writing and peer review, no code companions",)
        if intent != Intent.CHANGE:
            notes += (f"intent: {intent.value}; agents run read-only",)
        return TaskAnalysis(
            objective=request.strip(),
            complexity=complexity,
            technologies=tuple(sorted(tokens & KNOWN_TECHNOLOGIES)),
            selections=selections,
            analyzer=self.name,
            notes=notes,
            intent=intent,
        )

    def match_expertise(self, expertise: str) -> str | None:
        """Map a free-text expertise request (or an exact id or role name) to one agent id.

        Agents phrase requests as "Backend Developer: fix ..." or "Secrets management
        (key rotation ...)". The leading role phrase weighs most, agent ids count as
        well as triggers, and light stemming joins "manager"/"management". Round-2
        audit: the trigger-only scorer left 22 of 31 real requests unmatched.
        """
        key = expertise.strip().lower()
        if key in self._registry:
            return key
        lead = LEAD_SPLIT.split(key, maxsplit=1)[0].strip()
        named = self._by_name.get(lead)
        if named is not None:
            return named
        lead_terms, all_terms = _stems(tokenize(lead)), _stems(tokenize(key))
        ranked: dict[str, int] = {}
        for spec in self._registry.all():
            terms = _stems(spec.triggers | set(spec.agent_id.split("-")))
            score = (LEAD_WEIGHT * len(terms & lead_terms)
                     + len(terms & (all_terms - lead_terms)))
            if score:
                ranked[spec.agent_id] = score
        if not ranked:
            return None
        # Free text from a model must point clearly at one agent: a tie at the top
        # is ambiguous and is reported instead of guessed.
        best = max(ranked.values())
        top = [a for a, r in ranked.items() if r == best]
        return top[0] if len(top) == 1 else None
