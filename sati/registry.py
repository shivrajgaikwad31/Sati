"""Read-only registry of specialised agents.

The registry only describes agents. It has no way to run, activate or
schedule them: that authority belongs to the MasterOrchestrator alone.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Iterable, Mapping

from sati.catalog import build_specs
from sati.models import AgentSpec

EXPECTED_AGENT_COUNT = 205  # 156 original agents + 46 inventory roles + 3 academic roles


class RegistryError(ValueError):
    pass


class AgentRegistry:
    def __init__(self, specs: Iterable[AgentSpec], expected_count: int | None = None):
        by_id: dict[str, AgentSpec] = {}
        for spec in specs:
            if spec.agent_id in by_id:
                raise RegistryError(f"duplicate agent id: {spec.agent_id}")
            by_id[spec.agent_id] = spec
        if expected_count is not None and len(by_id) != expected_count:
            raise RegistryError(f"expected {expected_count} agents, found {len(by_id)}")
        self._specs: Mapping[str, AgentSpec] = MappingProxyType(by_id)

    @classmethod
    def default(cls) -> "AgentRegistry":
        return cls(build_specs(), expected_count=EXPECTED_AGENT_COUNT)

    def __len__(self) -> int:
        return len(self._specs)

    def __contains__(self, agent_id: object) -> bool:
        return agent_id in self._specs

    def get(self, agent_id: str) -> AgentSpec:
        try:
            return self._specs[agent_id]
        except KeyError:
            raise RegistryError(f"unknown agent id: {agent_id}") from None

    def all(self) -> tuple[AgentSpec, ...]:
        return tuple(self._specs.values())

    def domains(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(s.domain for s in self._specs.values()))
