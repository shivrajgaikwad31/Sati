"""Immutable domain types shared across the orchestration platform."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from sati.intent import Intent


class AgentState(str, Enum):
    """Lifecycle states. Every specialised agent starts INACTIVE."""

    INACTIVE = "INACTIVE"
    SELECTED = "SELECTED"
    QUEUED = "QUEUED"
    ACTIVE = "ACTIVE"
    REVIEW = "REVIEW"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    STOPPED = "STOPPED"


class Phase(int, Enum):
    """Development stages, executed in ascending order."""

    DISCOVERY = 1
    DESIGN = 2
    BUILD = 3
    VERIFY = 4
    RELEASE = 5


# Phases whose agents may write code: implementation, tests, build and CI config.
EDIT_PHASES = frozenset({Phase.BUILD, Phase.VERIFY, Phase.RELEASE})


class ModelTier(str, Enum):
    """How much reasoning an agent's work needs; mapped to an LLM model."""

    DEEP = "deep"
    STANDARD = "standard"
    LIGHT = "light"


class Complexity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class OperatingMode(str, Enum):
    """REVIEW (default) asks a human before sensitive actions. AUTO only logs."""

    REVIEW = "review"
    AUTO = "auto"


class SensitiveAction(str, Enum):
    """Actions that always need human approval in REVIEW mode."""

    ARCHITECTURE_CHANGE = "architecture_change"
    DESTRUCTIVE_DB_OPERATION = "destructive_db_operation"
    FILE_DELETION = "file_deletion"
    EXTERNAL_COMMUNICATION = "external_communication"
    FINANCIAL_TRANSACTION = "financial_transaction"
    PRODUCTION_DEPLOYMENT = "production_deployment"
    SECURITY_DECISION = "security_decision"
    # A change to a research finding, method, number or conclusion (academic plans).
    RESEARCH_CONTENT_CHANGE = "research_content_change"
    # Raised by the Master Agent itself, never reported by a specialist.
    BUDGET_OVERRUN = "budget_overrun"
    # A change to a file the Master later executes (tests, build, CI config).
    EXECUTION_CONFIG_CHANGE = "execution_config_change"


MASTER_ONLY_ACTIONS = frozenset({SensitiveAction.BUDGET_OVERRUN,
                                 SensitiveAction.EXECUTION_CONFIG_CHANGE})


@dataclass(frozen=True)
class AgentSpec:
    """A registered specialised agent. Pure description: it cannot run itself."""

    agent_id: str
    name: str
    domain: str
    phase: Phase
    triggers: frozenset[str]
    tier: ModelTier
    description: str


@dataclass(frozen=True)
class Selection:
    agent_id: str
    reason: str


@dataclass(frozen=True)
class TaskAnalysis:
    """The Master Agent's understanding of a request."""

    objective: str
    complexity: Complexity
    technologies: tuple[str, ...]
    selections: tuple[Selection, ...]
    analyzer: str
    notes: tuple[str, ...] = ()
    intent: Intent = Intent.CHANGE

    @property
    def selected_ids(self) -> tuple[str, ...]:
        return tuple(s.agent_id for s in self.selections)


@dataclass(frozen=True)
class Stage:
    """Agents in one stage run in parallel; stages run in sequence."""

    phase: Phase
    agent_ids: tuple[str, ...]


@dataclass(frozen=True)
class ActivationPlan:
    analysis: TaskAnalysis
    stages: tuple[Stage, ...]
    not_required_count: int

    @property
    def agent_ids(self) -> tuple[str, ...]:
        return tuple(a for stage in self.stages for a in stage.agent_ids)


@dataclass(frozen=True)
class FileChange:
    """One file change made by an agent in its isolated workspace."""

    path: str  # relative POSIX path inside the project
    action: str  # "added" | "modified" | "deleted"
    content: bytes | None
    base_sha: str | None  # hash of the project file when the workspace was copied


@dataclass(frozen=True)
class CriterionResult:
    """A verifier's verdict on one acceptance criterion."""

    criterion: str
    met: bool
    evidence: str = ""


SEVERITIES = ("critical", "high", "medium", "low")
# The Master fixes these before a run can succeed; lower severities are only reported.
BLOCKING_SEVERITIES = frozenset({"critical", "high"})


@dataclass(frozen=True)
class Finding:
    """One defect an agent reports, structured so the Master can act on it."""

    severity: str  # one of SEVERITIES
    file: str
    line: int  # 0 when the defect has no single line
    issue: str
    fix: str = ""

    @property
    def blocking(self) -> bool:
        return self.severity in BLOCKING_SEVERITIES

    def describe(self) -> str:
        where = f"{self.file}:{self.line}" if self.line else self.file
        fix = f" Fix: {self.fix}" if self.fix else ""
        return f"[{self.severity}] {where}: {self.issue}.{fix}"


@dataclass(frozen=True)
class ExecutionResult:
    """What an executor returns for one agent task."""

    summary: str
    deliverable: str
    blocked: bool = False
    sensitive_actions: tuple[SensitiveAction, ...] = ()
    additional_expertise: tuple[str, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    from_cache: bool = False
    changes: tuple[FileChange, ...] = ()  # applied by the Master only after approval
    workspace_notes: tuple[str, ...] = ()  # edits that could not be carried over
    # Structured note for downstream agents: decisions, interfaces, files, open issues.
    handover: str = ""
    acceptance_criteria: tuple[str, ...] = ()  # proposed by discovery agents
    criteria_results: tuple[CriterionResult, ...] = ()  # reported by the verifier
    findings: tuple[Finding, ...] = ()  # defects reported by reviewers and auditors
    turns: int = 0  # tool turns the session used, when the executor reports them

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_read_tokens + self.cache_write_tokens


@dataclass(frozen=True)
class TurnSample:
    """Tool turns one agent session used, for tuning the turn limits."""

    agent_id: str
    turns: int
    hit_limit: bool  # the session stopped at its turn limit
    edits: bool  # an editing session (more tool turns) rather than a read-only one


@dataclass(frozen=True)
class AgentRun:
    """One agent's execution record. Replaced, never mutated, on each transition."""

    agent_id: str
    state: AgentState = AgentState.INACTIVE
    attempts: int = 0
    result: ExecutionResult | None = None
    error: str | None = None
    history: tuple[AgentState, ...] = field(default=(AgentState.INACTIVE,))


@dataclass(frozen=True)
class OrchestrationReport:
    request: str
    plan: ActivationPlan
    runs: tuple[AgentRun, ...]
    events: tuple[str, ...]
    total_input_tokens: int
    total_output_tokens: int
    escalations: tuple[str, ...] = ()  # issues the Master Agent raised to the human
    files_changed: tuple[str, ...] = ()  # applied after approval
    test_runs: tuple = ()  # sati.testing.TestRun records, in order
    # A build request ran with edit rights but applied no change (round-2 audit finding).
    undelivered: bool = False
    run_id: str = ""
    criteria: tuple[str, ...] = ()  # acceptance criteria the run was checked against
    unmet_criteria: tuple[str, ...] = ()
    # Sensitive actions denied only because no human was asked: (agent_id, action).
    pending_approvals: tuple[tuple[str, str], ...] = ()
    paused: str = ""  # why the run stopped early but can be resumed (e.g. usage limit)
    # Critical/high findings in changed files that no fix round resolved.
    open_findings: tuple[str, ...] = ()
    # Routing data (agent review, item 8): agents added mid-run, files applied per
    # agent, and expertise requests that matched no registered agent.
    added: tuple[str, ...] = ()
    applied_by: tuple[tuple[str, int], ...] = ()
    unmatched_expertise: tuple[str, ...] = ()
    # Earlier attempts replaced by a re-run (a re-check, fix round or resume), kept so
    # a stale or wrong first verdict can still be traced.
    turn_samples: tuple[TurnSample, ...] = ()
    superseded: tuple[AgentRun, ...] = ()

    @property
    def succeeded(self) -> bool:
        # The last Master test run must pass too (wf2 live rerun: red tests said SUCCESS).
        tests_green = not self.test_runs or self.test_runs[-1].passed
        return (not self.undelivered and tests_green and not self.unmet_criteria
                and not self.open_findings
                and not self.paused and not self.pending_approvals
                and all(r.state == AgentState.COMPLETED for r in self.runs))
