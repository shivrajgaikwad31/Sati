"""Structured findings from reviewers and auditors, and how the Master scopes them.

Agent review (item 2): findings were free text in the deliverable, so a critical
defect in the code this run changed could still end in SUCCESS. Critical and high
findings in changed files now get a fix round and a re-check by the agent that
reported them; other findings are reported only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from sati.models import SEVERITIES, Finding


def normalise_path(path: str) -> str:
    """Compare paths the way agents write them: either slash, optional leading ./"""
    cleaned = path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def blocking_in_scope(findings: Iterable[Finding], changed_files: Iterable[str]
                      ) -> tuple[Finding, ...]:
    """Critical/high findings in files this run changed: the ones the Master must fix.

    Findings in untouched files describe existing code, which is outside the request.
    """
    changed = {normalise_path(p) for p in changed_files}
    return tuple(f for f in findings if f.blocking and normalise_path(f.file) in changed)


def findings_event(agent_id: str, findings: Iterable[Finding]) -> str:
    counts = Counter(f.severity for f in findings)
    listed = ", ".join(f"{counts[s]} {s}" for s in SEVERITIES if counts[s])
    return f"[FINDINGS] {agent_id}: {listed}"


def fix_note(reporter: str, findings: Iterable[Finding]) -> tuple[str, str]:
    """Guidance for the remediation agent, in the (source, text) form of session notes."""
    lines = "\n".join(f"- {f.describe()}" for f in findings)
    return (f"{reporter} findings",
            f"Fix these defects in the changed code:\n{lines}\n"
            "Keep the existing tests passing.")
