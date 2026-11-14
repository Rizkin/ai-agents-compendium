import subprocess
import threading
import time

from compendium.lanes import RunResult, SubprocessRunner
from conftest import write_task
from fakes import FakeClock, make_driver
from test_lanes_driver import make_lanes


class HaikuExplodesRunner:
    """Lane runs raise; Opus escalation runs succeed with retry."""

    def __init__(self):
        self.calls = []
        self._lock = threading.Lock()

    def run(self, cmd, cwd, env=None, timeout=None):
        with self._lock:
            self.calls.append(list(cmd))
        if cmd[3] == "haiku":
            raise OSError("claude binary missing")
        return RunResult(stdout="DECISION: retry")


def test_lane_runner_exception_escalates_and_does_not_stop_other_lanes(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    write_task(tasks, "C-02", tier=2)
    make_lanes(tmp_path, 5)
    runner = HaikuExplodesRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    opus_calls = [c for c in runner.calls if c[3] == "opus"]
    assert len(opus_calls) == 2
    assert (tmp_path / "escalations" / "C-01.md").exists()
    assert (tmp_path / "escalations" / "C-02.md").exists()
    assert "status: todo" in (tasks / "C-01.md").read_text()
    assert "status: todo" in (tasks / "C-02.md").read_text()


def test_lane_runner_exception_second_tick_hard_blocks_without_opus(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    write_task(tasks, "C-02", tier=2)
    make_lanes(tmp_path, 5)
    runner = HaikuExplodesRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 6
    for task_id in ("C-01", "C-02"):
        note = (tasks / f"{task_id}.md").read_text()
        assert "status: blocked" in note
        assert 'blocked_reason: "HARD: failed again after its one Opus decision"' in note


class AllExplodeRunner:
    def run(self, cmd, cwd, env=None, timeout=None):
        raise OSError("claude binary missing")


def test_escalation_runner_exception_does_not_propagate(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    driver = make_driver(tmp_path, tasks, lanes_root, AllExplodeRunner(), FakeClock())
    driver.tick()
    driver.drain()
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "Opus call failed, rc=127" in escalation
    assert "claude binary missing" in escalation
    note = (tasks / "C-01.md").read_text()
    assert "status: blocked" not in note
    assert "needs_user: true" not in note


def test_timeout_kills_grandchild(tmp_path):
    sleeper = tmp_path / "grandchild-sleeper-9f3a.sh"
    sleeper.write_text("#!/bin/sh\nexec sleep 30\n")
    sleeper.chmod(0o755)
    parent = tmp_path / "spawning-parent-9f3a.sh"
    parent.write_text(f"#!/bin/sh\n'{sleeper}' &\nexec sleep 30\n")
    parent.chmod(0o755)
    result = SubprocessRunner().run([str(parent)], str(tmp_path), timeout=0.5)
    assert result.timed_out
    assert result.returncode == 124
    time.sleep(0.2)
    leftover = subprocess.run(
        ["pgrep", "-f", "grandchild-sleeper-9f3a"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert leftover.returncode == 1, leftover.stdout
