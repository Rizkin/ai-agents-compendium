import threading

from compendium.lanes import RunResult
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


def test_lane_runner_exception_keeps_driver_launching_next_tick(vault):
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
    assert len(runner.calls) == 8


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
    assert "UNPARSEABLE" in escalation
    assert "status: parked" in (tasks / "C-01.md").read_text()
