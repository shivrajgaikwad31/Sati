"""Quality policy shared by the optimisation services.

Essential agents carry the checks that token optimisation must never drop:
requirements verification, testing, security and code review. They get a
protected budget reserve and are never routed to a weaker model.
"""

from __future__ import annotations

from sati.models import AgentSpec

ESSENTIAL_DOMAINS = frozenset({"quality", "security"})
ESSENTIAL_AGENTS = frozenset({"code-review-agent", "requirements-analyst"})
# Checks the acceptance criteria and the quality gate. The planner runs it after the
# other agents of its phase, so it judges finished work (live run 20261204-121023-8b40:
# run beside the testing agent, it judged the code before the tests existed).
CRITERIA_VERIFIER = "code-review-agent"


def is_essential(spec: AgentSpec) -> bool:
    return spec.domain in ESSENTIAL_DOMAINS or spec.agent_id in ESSENTIAL_AGENTS
