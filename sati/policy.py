"""Quality policy shared by the optimisation services.

Essential agents carry the checks that token optimisation must never drop:
requirements verification, testing, security and code review. They get a
protected budget reserve and are never routed to a weaker model.
"""

from __future__ import annotations

from sati.models import AgentSpec

ESSENTIAL_DOMAINS = frozenset({"quality", "security"})
ESSENTIAL_AGENTS = frozenset({"code-review-agent", "requirements-analyst"})


def is_essential(spec: AgentSpec) -> bool:
    return spec.domain in ESSENTIAL_DOMAINS or spec.agent_id in ESSENTIAL_AGENTS
