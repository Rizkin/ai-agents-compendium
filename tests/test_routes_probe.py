import json
import os
import re
import tomllib
from dataclasses import asdict, replace

import pytest

from compendium.lanes import RunResult
from compendium.routes import PROBE_PROMPT, Route, SubprocessProbeRunner, probe
from fakes import FakeClock
from test_routes_schema import VALID_ENTRY, write_toml

GOOD = '{"status": "ok", "route": "glm"}'
BANNER = (
    "codex session header\n"
    "Ignoring 13 permissions.allow entries in project settings\n"
    "── opencode box line ──\n"
)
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


def test_banner_around_json_is_valid(tmp_path):
    runner = RecordingRunner(RunResult(returncode=0, stdout=f"{BANNER}\n{GOOD}\n"))
    result = probe(cli_route(tmp_path), runner, FakeClock(), cwd=tmp_path)
    assert result.json_valid is True


def test_json_after_banner_brace_is_valid(tmp_path):
    banner = "note: config shows {\"stale\": true} banner json\n"
    runner = RecordingRunner(RunResult(returncode=0, stdout=f"{banner}{GOOD}\n"))
    result = probe(cli_route(tmp_path), runner, FakeClock(), cwd=tmp_path)
    assert result.json_valid is True


def test_nested_object_reply_is_judged_on_top_level_keys(tmp_path):
    nested = 'banner\n{"status": "ok", "route": "glm", "meta": {"n": 1}}\n'
    runner = RecordingRunner(RunResult(returncode=0, stdout=nested))
    result = probe(cli_route(tmp_path), runner, FakeClock(), cwd=tmp_path)
    assert result.json_valid is True


def test_prose_only_reply_is_invalid(tmp_path):
    runner = RecordingRunner(RunResult(returncode=0, stdout=f"{BANNER}no json here at all\n"))
    result = probe(cli_route(tmp_path), runner, FakeClock(), cwd=tmp_path)
    assert result.json_valid is False


def test_json_array_reply_is_invalid(tmp_path):
    runner = RecordingRunner(RunResult(returncode=0, stdout='["status", "ok"]\n'))
    result = probe(cli_route(tmp_path), runner, FakeClock(), cwd=tmp_path)
    assert result.json_valid is False


def test_unterminated_brace_reply_is_invalid(tmp_path):
    runner = RecordingRunner(RunResult(returncode=0, stdout='{"status": "ok", "route":\n'))
    result = probe(cli_route(tmp_path), runner, FakeClock(), cwd=tmp_path)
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


def test_probe_record_names_env_removed_and_passed_by_name_only(monkeypatch, tmp_path):
    for name in ("OPENAI_API_KEY", "MY_SERVICE_TOKEN", "EXTRA_TOOL_VAR"):
        monkeypatch.setenv(name, f"SECRET_VALUE_FOR_{name}")
    runner = RecordingRunner()
    result = probe(cli_route(tmp_path), runner, FakeClock(), cwd=tmp_path)
    child_env = runner.calls[0]["env"]
    assert result.env_passed == tuple(sorted(child_env))
    assert "OPENAI_API_KEY" in result.env_removed
    assert "MY_SERVICE_TOKEN" in result.env_removed
    assert "EXTRA_TOOL_VAR" in result.env_removed
    record = json.dumps(asdict(result))
    for secret in ("SECRET_VALUE_FOR_OPENAI_API_KEY", "SECRET_VALUE_FOR_MY_SERVICE_TOKEN",
                   "SECRET_VALUE_FOR_EXTRA_TOOL_VAR"):
        assert secret not in record
    assert all("SECRET_VALUE" not in name for name in result.env_removed + result.env_passed)


@pytest.fixture(autouse=True)
def probe_data_root(tmp_path, monkeypatch):
    root = tmp_path / "probe-data"
    monkeypatch.setenv("COMPENDIUM_DATA", str(root))
    return root


def multi_route_toml(tmp_path, names, script="good.sh"):
    text = "\n".join(
        VALID_ENTRY.replace("[glm]", f"[{name}]")
        .replace('name = "glm"', f'name = "{name}"')
        .replace('argv = ["fake-cli", "-p"]', f'argv = ["{tmp_path / "cli-bin" / script}"]')
        for name in names
    )
    return write_toml(tmp_path, text)


def run_cli(capsys, *argv):
    from compendium.routes import main

    exit_code = main(list(argv))
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return exit_code, lines


def test_cli_prints_one_json_line_for_selected_route(tmp_path, cli_bin, capsys):
    config = multi_route_toml(tmp_path, ["glm"])
    exit_code, lines = run_cli(capsys, "probe", "--config", str(config), "--route", "glm")
    assert exit_code == 0
    assert len(lines) == 1
    record = lines[0]
    assert record["route"] == "glm"
    assert record["json_valid"] is True
    assert isinstance(record["latency_s"], float)
    assert record["quota_hit"] is False
    assert record["reset_hint"] == ""


def test_cli_probes_all_available_routes_without_flag(tmp_path, cli_bin, capsys):
    config = multi_route_toml(tmp_path, ["glm", "haiku"])
    _, lines = run_cli(capsys, "probe", "--config", str(config))
    assert [record["route"] for record in lines] == ["glm", "haiku"]


def test_cli_skips_unavailable_routes(tmp_path, cli_bin, capsys):
    config = multi_route_toml(tmp_path, ["glm", "haiku"])
    raw = config.read_text()
    haiku_block = raw.index("[haiku]")
    available_line = "available = true\n"
    flip_at = raw.index(available_line, haiku_block)
    config.write_text(raw[:flip_at] + "available = false\n" + raw[flip_at + len(available_line) :])
    _, lines = run_cli(capsys, "probe", "--config", str(config))
    assert [record["route"] for record in lines] == ["glm"]


def read_results(out_dir):
    return json.loads((out_dir / "results.json").read_text())


def test_default_run_writes_raw_output_and_results_under_compendium_data(tmp_path, cli_bin, capsys):
    config = multi_route_toml(tmp_path, ["glm"])
    out_dir = tmp_path / "probe-data" / "routes"
    exit_code, lines = run_cli(capsys, "probe", "--config", str(config), "--route", "glm")
    assert exit_code == 0
    assert (out_dir / "glm.txt").read_text().startswith(GOOD[:5])
    records = read_results(out_dir)
    assert len(records) == 1
    assert records[0]["route"] == "glm"
    assert "quota_line" in records[0]
    assert all("quota_line" not in line for line in lines)


def test_stdout_counts_line_drops_quota_text_but_results_keep_it(tmp_path, cli_bin, capsys):
    from compendium.routes import main as routes_main

    config = multi_route_toml(tmp_path, ["glm"], script="quota.sh")
    exit_code = routes_main(
        ["probe", "--config", str(config), "--route", "glm"]
    )
    captured = capsys.readouterr()
    lines = [json.loads(line) for line in captured.out.splitlines()]
    assert exit_code == 0
    assert "quota_line" not in lines[0]
    assert "usage limit" not in captured.out
    record = read_results(tmp_path / "probe-data" / "routes")[0]
    assert record["quota_hit"] is True
    assert "usage limit" in record["quota_line"]
    assert record["reset_hint"] == "17:30"


def test_missing_compendium_data_without_out_errors(tmp_path, cli_bin, capsys, monkeypatch):
    monkeypatch.delenv("COMPENDIUM_DATA", raising=False)
    config = multi_route_toml(tmp_path, ["glm"])
    with pytest.raises(SystemExit) as exc:
        run_cli(capsys, "probe", "--config", str(config), "--route", "glm")
    assert exc.value.code != 0
    assert "COMPENDIUM_DATA" in capsys.readouterr().err


def test_cli_prompt_file_reaches_cli_stdin(tmp_path, cli_bin, capsys):
    copy_path = tmp_path / "stdin-copy.txt"
    script = tmp_path / "cli-bin" / "copy.sh"
    script.write_text(f"#!/bin/sh\ncat > {copy_path}\nprintf '%s' '{GOOD}'\n")
    script.chmod(0o755)
    config = multi_route_toml(tmp_path, ["glm"], script="copy.sh")
    prompt_file = tmp_path / "prompt.txt"
    prompt_file.write_text("synthetic probe prompt\n")
    exit_code, lines = run_cli(
        capsys,
        "probe",
        "--config",
        str(config),
        "--route",
        "glm",
        "--prompt-file",
        str(prompt_file),
    )
    assert exit_code == 0
    assert copy_path.read_text() == "synthetic probe prompt\n"
    assert lines[0]["json_valid"] is True


def test_cli_writes_raw_output_when_out_given(tmp_path, cli_bin, capsys):
    config = multi_route_toml(tmp_path, ["glm"])
    out_dir = tmp_path / "raw"
    exit_code, _ = run_cli(
        capsys, "probe", "--config", str(config), "--route", "glm", "--out", str(out_dir)
    )
    assert exit_code == 0
    assert (out_dir / "glm.txt").read_text().startswith(GOOD[:5])


def test_cli_unknown_route_name_errors(tmp_path, cli_bin, capsys):
    config = multi_route_toml(tmp_path, ["glm"])
    with pytest.raises(SystemExit) as exc:
        run_cli(capsys, "probe", "--config", str(config), "--route", "bogus")
    assert exc.value.code != 0
    assert "unknown route" in capsys.readouterr().err
