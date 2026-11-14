from compendium.lanes import RunResult, lane_command
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes


def test_lane_env_has_bash_timeouts_and_escalation_env_does_not(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: retry")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    lane_env = runner.calls[0][2]
    assert lane_env["BASH_DEFAULT_TIMEOUT_MS"] == "3600000"
    assert lane_env["BASH_MAX_TIMEOUT_MS"] == "3600000"
    opus_env = next(c for c in runner.calls if c[0][3] == "opus")[2]
    assert "BASH_DEFAULT_TIMEOUT_MS" not in opus_env
    assert "BASH_MAX_TIMEOUT_MS" not in opus_env


def test_lane_command_keeps_argv_and_adds_headless_system_prompt():
    assert lane_command("C-01") == [
        "claude",
        "-p",
        "--model",
        "haiku",
        "--permission-mode",
        "auto",
        "--append-system-prompt",
        (
            "You are a headless lane. Never use run_in_background. "
            "Run bin/build and every long command in the foreground. "
            "Do not end your turn until the Task is merged or blocked."
        ),
        "/forge next ai-agents-compendium C-01",
    ]
