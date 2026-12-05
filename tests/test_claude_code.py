"""Tests for the Claude Code (Claude plan) backend and the /sati integration."""

import json
import subprocess

import pytest

from sati import claude_code as cc
from sati.analyzer import AnalysisError
from sati.cli import main
from sati.executors import AgentTask, ExecutionError
from sati.integration import command_text, install_command
from sati.registry import AgentRegistry

AUTH = "Add Google authentication to my existing React and FastAPI application."


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


@pytest.fixture(autouse=True)
def fake_claude(monkeypatch):
    monkeypatch.setenv(cc.CLAUDE_BIN_ENV, "claude-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-must-not-leak")


class FakeRunner:
    def __init__(self, payload=None, *, stdout=None, returncode=0, exc=None):
        self.calls = []
        self._payload, self._stdout, self._rc, self._exc = payload, stdout, returncode, exc

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if self._exc:
            raise self._exc
        out = self._stdout if self._stdout is not None else json.dumps(self._payload)
        return subprocess.CompletedProcess(cmd, self._rc, out, "boom")


def success(structured, **usage):
    return {"type": "result", "subtype": "success", "is_error": False,
            "structured_output": structured,
            "usage": {"input_tokens": usage.get("i", 5), "output_tokens": usage.get("o", 40),
                      "cache_read_input_tokens": usage.get("cr", 100),
                      "cache_creation_input_tokens": usage.get("cw", 4000)}}


RESULT = {"summary": "done", "deliverable": "patch", "status": "completed",
          "sensitive_actions": ["file_deletion"], "additional_expertise": ["docker"]}


def task(registry, agent="backend-developer", model="claude-sonnet-5-5"):
    return AgentTask(registry.get(agent), AUTH, "objective", ("fastapi",),
                     (("Software Architect", "use OAuth PKCE"),), model)


def test_executor_uses_plan_auth_lean_flags_and_read_only_tools(registry):
    runner = FakeRunner(success(RESULT))
    result = cc.ClaudeCodeExecutor(runner=runner).execute(task(registry))
    cmd, kw = runner.calls[0]
    assert "ANTHROPIC_API_KEY" not in kw["env"]  # always the Claude plan, never API billing
    assert "--bare" not in cmd  # --bare would only accept API keys
    for flag in cc.LEAN_FLAGS:
        assert flag in cmd
    assert cmd[cmd.index("--tools") + 1] == cc.READ_ONLY_TOOLS
    assert cmd[cmd.index("--model") + 1] == "claude-sonnet-5-5"
    assert "--permission-mode" not in cmd
    assert "use OAuth PKCE" in kw["input"]  # prompt goes through stdin
    assert result.cache_write_tokens == 4000 and result.additional_expertise == ("docker",)


def test_edits_only_when_allowed_and_only_for_build_like_phases(registry, tmp_path):
    (tmp_path / "app.py").write_text("x = 1")
    runner = FakeRunner(success(RESULT))
    executor = cc.ClaudeCodeExecutor(tmp_path, allow_edits=True, runner=runner)
    executor.execute(task(registry))
    executor.execute(task(registry, "software-architect", "claude-opus-5-5"))
    (build_cmd, build_kw), (design_cmd, design_kw) = runner.calls
    assert build_cmd[build_cmd.index("--permission-mode") + 1] == "acceptEdits"
    assert build_cmd[build_cmd.index("--tools") + 1] == cc.EDIT_TOOLS
    assert design_cmd[design_cmd.index("--tools") + 1] == cc.READ_ONLY_TOOLS
    # Edits run in an isolated copy, never in the project itself.
    assert build_kw["cwd"] != str(tmp_path) and design_kw["cwd"] == str(tmp_path)


@pytest.mark.parametrize("placeholder", ["", "   ", "See summary.", "see above", "N/A"])
def test_placeholder_deliverable_fails_so_the_retry_climbs_a_model_rank(registry, placeholder):
    # Audit finding: haiku's structured output failed internally, then it returned
    # valid JSON with deliverable "See summary." and the run counted it as a success.
    runner = FakeRunner(success({**RESULT, "deliverable": placeholder}))
    with pytest.raises(ExecutionError, match="no deliverable"):
        cc.ClaudeCodeExecutor(runner=runner).execute(task(registry))


def test_blocked_agent_may_return_an_empty_deliverable(registry):
    blocked = {**RESULT, "deliverable": "", "status": "blocked"}
    result = cc.ClaudeCodeExecutor(runner=FakeRunner(success(blocked))).execute(task(registry))
    assert result.blocked


def test_edit_workspace_uses_long_path_not_windows_short_name(registry, tmp_path, monkeypatch):
    # Audit finding: %TEMP% as C:\Users\NAME~1 made Claude Code deny all file access.
    project = tmp_path / "proj"
    project.mkdir()
    (project / "app.py").write_text("x = 1")
    real = tmp_path / "Long Name"
    real.mkdir()
    short = tmp_path / "LONGNA~1"
    monkeypatch.setattr(cc.tempfile, "TemporaryDirectory",
                        lambda prefix: __import__("contextlib").nullcontext(str(short)))
    monkeypatch.setattr(cc.os.path, "realpath",
                        lambda p: str(real) if p == str(short) else p)
    runner = FakeRunner(success(RESULT))
    cc.ClaudeCodeExecutor(project, allow_edits=True, runner=runner).execute(task(registry))
    _, kw = runner.calls[0]
    assert "~" not in kw["cwd"] and kw["cwd"] == str(real / "project")


def test_edit_session_returns_changes_without_touching_the_project(registry, tmp_path):
    (tmp_path / "app.py").write_text("x = 1")
    (tmp_path / "old.py").write_text("gone")

    def editing_runner(cmd, **kw):
        ws = __import__("pathlib").Path(kw["cwd"])
        (ws / "app.py").write_text("x = 2")
        (ws / "new.py").write_text("y = 1")
        (ws / "old.py").unlink()
        return subprocess.CompletedProcess(cmd, 0, json.dumps(success(RESULT)), "")

    result = cc.ClaudeCodeExecutor(tmp_path, allow_edits=True,
                                   runner=editing_runner).execute(task(registry))
    assert {(c.path, c.action) for c in result.changes} == {
        ("app.py", "modified"), ("new.py", "added"), ("old.py", "deleted")}
    assert (tmp_path / "app.py").read_text() == "x = 1"  # project untouched
    assert (tmp_path / "old.py").exists() and not (tmp_path / "new.py").exists()


@pytest.mark.parametrize("runner,match", [
    (FakeRunner({"subtype": "error_max_turns", "is_error": True, "usage": {}}), "error_max_turns"),
    (FakeRunner(stdout="not json", returncode=1), "without a result"),
    (FakeRunner({"subtype": "success", "is_error": False, "usage": {}}), "no structured"),
    (FakeRunner(success({"summary": "x"})), "schema"),
    (FakeRunner(exc=subprocess.TimeoutExpired("claude", 5)), "timed out"),
    (FakeRunner(exc=FileNotFoundError("nope")), "could not start"),
])
def test_executor_failures_become_execution_errors(registry, runner, match):
    with pytest.raises(ExecutionError, match=match):
        cc.ClaudeCodeExecutor(runner=runner).execute(task(registry))


def test_failure_keeps_reported_usage(registry):
    payload = {"subtype": "error_during_execution", "is_error": True,
               "usage": {"input_tokens": 7, "output_tokens": 3}}
    with pytest.raises(ExecutionError) as info:
        cc.ClaudeCodeExecutor(runner=FakeRunner(payload)).execute(task(registry))
    assert info.value.input_tokens == 7 and info.value.output_tokens == 3


def test_missing_cli_is_reported(monkeypatch, registry):
    monkeypatch.delenv(cc.CLAUDE_BIN_ENV)
    monkeypatch.setattr(cc.shutil, "which", lambda _: None)
    with pytest.raises(ExecutionError, match="Claude Code CLI not found"):
        cc.ClaudeCodeExecutor(runner=FakeRunner(success(RESULT))).execute(task(registry))


def test_analyzer_selects_registered_agents_via_plan(registry):
    runner = FakeRunner(success({
        "objective": "auth", "complexity": "medium", "technologies": ["react"],
        "is_new_application": False,
        "selections": [{"agent_id": "authentication-authorisation-agent", "reason": "auth"}]}))
    analysis = cc.ClaudeCodeAnalyzer(registry, runner=runner).analyze(AUTH)
    assert analysis.analyzer == "claude-code"
    assert {"api-security-agent", "authentication-authorisation-agent"} <= set(
        analysis.selected_ids)
    cmd = runner.calls[0][0]
    assert cmd[cmd.index("--tools") + 1] == "" and "--system-prompt-file" in cmd
    with pytest.raises(AnalysisError):
        cc.ClaudeCodeAnalyzer(registry, runner=FakeRunner(stdout="x")).analyze(AUTH)
    with pytest.raises(AnalysisError):
        cc.ClaudeCodeAnalyzer(registry, runner=runner).analyze(" ")


# ----------------------------------------------------------- integration
def test_plan_json_contains_only_selected_agents_with_prompts(capsys):
    assert main(["plan", "--json", AUTH]) == 0
    data = json.loads(capsys.readouterr().out)
    agents = [a for s in data["stages"] for a in s["agents"]]
    assert data["activated"] == len(agents) == 9 and data["registered"] == 205
    review = next(a for a in agents if a["agent_id"] == "code-review-agent")
    assert review["essential"] and review["model_alias"] == "sonnet"
    assert review["system_prompt"].startswith("You are the Code Review Agent")
    assert "DISCOVERY" not in review["context_from_phases"]


def test_agent_lookup(capsys):
    assert main(["agent", "--json", "database migration"]) == 0
    assert json.loads(capsys.readouterr().out)["agent_id"] == "data-migration-agent"
    assert main(["agent", "xyzzy"]) == 2


def test_install_command(tmp_path, capsys):
    dest = tmp_path / "commands" / "sati.md"
    assert main(["install-command", "--dest", str(dest)]) == 0
    text = dest.read_text(encoding="utf-8")
    assert "$ARGUMENTS" in text and "{python}" not in text
    assert main(["install-command", "--dest", str(dest)]) == 2  # no silent overwrite
    paths = install_command(dest, force=True)
    assert paths[0] == dest and len(paths) == 3
    assert command_text("py").count('"py" -m sati') == 1  # defined once as SATI
    # Round-3: /sati drives the engine, so it gets isolation, conflict checks,
    # approval gates and checkpoints instead of prose-only rules.
    flat = " ".join(text.split())
    assert "override any global rule" in flat  # precedence over ECC/Ruflo agent rules
    assert "SATI plan --json --candidates" in flat and "direct_answer" in flat
    assert "--executor claude-code --allow-edits --pending-approvals" in flat
    assert "SATI resume <run_id>" in flat and "NEEDS_APPROVAL" in flat and "PAUSED" in flat
    assert '"low" or "medium"' in flat  # risk-based: no approval prompt for low risk
    assert "only when `status` is `SUCCESS`" in flat
    # Enforced central control: no agent-launch tool and no shell for specialists.
    for name, tools in (("sati-specialist-readonly", "Read, Grep, Glob"),
                        ("sati-specialist", "Read, Grep, Glob, Edit, Write")):
        definition = (tmp_path / "agents" / f"{name}.md").read_text(encoding="utf-8")
        tools_line = next(line for line in definition.splitlines() if line.startswith("tools:"))
        assert tools_line == f"tools: {tools}"
        assert not {"Agent", "Task", "Bash"} & {t.strip() for t in tools_line[6:].split(",")}


def test_plan_assigns_restricted_specialist_by_phase(capsys):
    assert main(["plan", "--json", AUTH]) == 0
    data = json.loads(capsys.readouterr().out)
    types = {a["phase"]: a["subagent_type"] for s in data["stages"] for a in s["agents"]}
    assert types["DISCOVERY"] == types["DESIGN"] == "sati-specialist-readonly"
    assert types["BUILD"] == types["VERIFY"] == "sati-specialist"


def test_cli_rejects_exact_count_on_plan_backend(capsys):
    assert main(["run", AUTH, "--executor", "claude-code", "--exact-token-count",
                 "--non-interactive"]) == 2
    assert "API key" in capsys.readouterr().err


def test_report_with_non_ascii_output_does_not_crash(tmp_path):
    # Audit finding: printing agent output with '→' crashed the CLI under cp1252.
    import io
    import subprocess as sp
    import sys

    script = ("import sys; sys.stdout = __import__('io').TextIOWrapper("
              "sys.stdout.buffer, encoding='cp1252'); from sati.cli import _use_utf8_output; "
              "_use_utf8_output(); print('a \u2192 b \u2264 c')")
    out = sp.run([sys.executable, "-c", script], capture_output=True, cwd=str(
        __import__('pathlib').Path(__file__).resolve().parents[1]))
    assert out.returncode == 0, out.stderr
    assert "\u2192".encode("utf-8") in out.stdout
