import os
import re
import tomllib
from dataclasses import replace

import pytest

from compendium.lanes import RunResult
from compendium.routes import PROBE_PROMPT, Route, SubprocessProbeRunner, probe
from fakes import FakeClock
from test_routes_schema import VALID_ENTRY, write_toml

GOOD = '{"status": "ok", "route": "glm"}'
SCRIPTS = {
    "good": f"cat > /dev/null\nprintf '%s' '{GOOD}'\n",
    "bad": "cat > /dev/null\nprintf '%s' 'not json at all'\n",
    "wrongkeys": "cat > /dev/null\nprintf '%s' '{\"status\": \"ok\"}'\n",
    "quota": "cat > /dev/null\nprintf '%s' 'usage limit reached. plan resets at 17:30'\n",
    "crash": "cat > /dev/null\nexit 3\n",
}


@pytest.fixture
def cli_bin(tmp_path, monkeypatch):
    bin_dir = tmp_path / "cli-bin"
    bin_dir.mkdir()
    for name, body in SCRIPTS.items():
        script = bin_dir / f"{name}.sh"
        script.write_text(f"#!/bin/sh\n{body}")
        script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    return bin_dir


def cli_route(tmp_path, name="good", argv=None, **overrides):
    raw = tomllib.loads((write_toml(tmp_path, VALID_ENTRY)).read_text())["glm"]
    route = Route(
        name=raw["name"],
        argv=argv if argv is not None else [str(tmp_path / "cli-bin" / f"{name}.sh")],
        model=raw["model"],
        stdin_prompt=raw["stdin_prompt"],
        tools_off=raw["tools_off"],
        single_turn=raw["single_turn"],
        auth_mode=raw["auth_mode"],
        env_allow=raw["env_allow"],
        sandbox=raw["sandbox"],
        quota_re=re.compile(raw["quota_pattern"]),
        reset_re=re.compile(raw["reset_pattern"]),
        available=raw["available"],
        notes=raw["notes"],
    )
    return replace(route, **overrides) if overrides else route


class TimingRunner:
    def __init__(self, clock, stdout=GOOD, returncode=0):
        self.clock = clock
        self.stdout = stdout
        self.returncode = returncode
        self.calls = []

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        self.calls.append({"cmd": cmd, "env": env, "stdin": stdin_text, "timeout": timeout})
        self.clock.sleep(1.25)
        return RunResult(returncode=self.returncode, stdout=self.stdout)


class RecordingRunner:
    def __init__(self, result=None):
        self.calls = []
        self.result = result or RunResult(returncode=0, stdout=GOOD)

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        self.calls.append({"cmd": cmd, "cwd": cwd, "env": env, "stdin": stdin_text})
        return self.result


def test_valid_json_marked_valid(tmp_path, cli_bin):
    result = probe(cli_route(tmp_path), SubprocessProbeRunner(), FakeClock(), cwd=tmp_path)
    assert result.json_valid is True
    assert result.returncode == 0
    assert result.auth_ok is True
    assert result.quota_hit is False


def test_invalid_json_marked_invalid(tmp_path, cli_bin):
    result = probe(cli_route(tmp_path, "bad"), SubprocessProbeRunner(), FakeClock(), cwd=tmp_path)
    assert result.json_valid is False
    assert result.quota_hit is False


def test_valid_json_missing_expected_keys_is_invalid(tmp_path, cli_bin):
    result = probe(cli_route(tmp_path, "wrongkeys"), SubprocessProbeRunner(), FakeClock(), cwd=tmp_path)
    assert result.json_valid is False


def test_quota_text_and_reset_hint_captured(tmp_path, cli_bin):
    result = probe(cli_route(tmp_path, "quota"), SubprocessProbeRunner(), FakeClock(), cwd=tmp_path)
    assert result.quota_hit is True
    assert result.reset_hint == "17:30"
    assert result.auth_ok is False


def test_nonzero_exit_fails_auth(tmp_path, cli_bin):
    result = probe(cli_route(tmp_path, "crash"), SubprocessProbeRunner(), FakeClock(), cwd=tmp_path)
    assert result.returncode != 0
    assert result.auth_ok is False
    assert result.json_valid is False


def test_latency_is_measured(tmp_path):
    clock = FakeClock()
    result = probe(cli_route(tmp_path), TimingRunner(clock), clock, cwd=tmp_path)
    assert result.latency_s == 1.25


def test_prompt_goes_to_stdin_not_argv(tmp_path):
    runner = RecordingRunner()
    route = cli_route(tmp_path)
    probe(route, runner, FakeClock(), cwd=tmp_path)
    call = runner.calls[0]
    assert route.argv == call["cmd"]
    assert call["stdin"] is not None


def test_prompt_appended_when_not_stdin_prompt(tmp_path):
    runner = RecordingRunner()
    route = cli_route(tmp_path, stdin_prompt=False)
    probe(route, runner, FakeClock(), cwd=tmp_path)
    call = runner.calls[0]
    assert call["cmd"] == [*route.argv, PROBE_PROMPT]
    assert call["stdin"] is None


def test_child_env_has_no_forbidden_keys(monkeypatch, tmp_path):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ZAI_API_KEY", "MY_SERVICE_TOKEN"):
        monkeypatch.setenv(name, "FAKE_KEY_123")
    runner = RecordingRunner()
    probe(cli_route(tmp_path), runner, FakeClock(), cwd=tmp_path)
    env = runner.calls[0]["env"]
    assert "FAKE_KEY_123" not in env.values()
    assert not {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ZAI_API_KEY", "MY_SERVICE_TOKEN"} & set(env)
