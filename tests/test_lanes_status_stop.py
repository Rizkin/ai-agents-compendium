import threading

from compendium.lanes import main
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes


def test_status_written_first_tick_then_every_interval(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=1)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    clock = FakeClock()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, clock, status_interval_s=300.0)
    driver.tick()
    status_file = tmp_path / "lanes" / "_status.md"
    first = status_file.read_text()
    assert "C-01" in first and "refused" in first
    write_task(tasks, "C-02", tier=1)
    clock.t += 299
    driver.tick()
    assert status_file.read_text() == first
    clock.t += 1
    driver.tick()
    assert "C-02" in status_file.read_text()


def test_status_lists_running_lane(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-07", tier=2)
    make_lanes(tmp_path, 5)
    release = threading.Event()
    runner = FakeRunner(gate=lambda: release.wait(5))
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    content = (tmp_path / "lanes" / "_status.md").read_text()
    release.set()
    driver.drain()
    assert "lane1: C-07 (tier 2) running" in content


def test_stop_method_drains_and_blocks_new_launches(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-07", tier=2)
    write_task(tasks, "C-08", tier=2, blocked_by=("C-07",))
    make_lanes(tmp_path, 5)
    release = threading.Event()
    runner = FakeRunner(gate=lambda: release.wait(5))
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.stop()
    driver.tick()
    release.set()
    driver.drain()
    assert len(runner.calls) == 1


def test_lane_running_at_stop_keeps_doing_note_and_no_relaunch(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-07", tier=2)
    make_lanes(tmp_path, 5)
    release = threading.Event()
    runner = FakeRunner(gate=lambda: release.wait(5))
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.stop()
    driver.tick()
    assert "status: doing" in (tasks / "C-07.md").read_text()
    release.set()
    driver.drain()
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 1
    assert "status: doing" in (tasks / "C-07.md").read_text()


def test_stop_flag_file_blocks_new_launches(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-07", tier=2)
    make_lanes(tmp_path, 5)
    (tmp_path / "lanes").mkdir()
    (tmp_path / "lanes" / "_stop").write_text("")
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert runner.calls == []
    assert driver.stopped


def test_cli_stop_writes_flag(tmp_path):
    assert main(["stop", "--vault", str(tmp_path)]) == 0
    assert (tmp_path / "lanes" / "_stop").exists()


class _OneTickDriver:
    def __init__(self, **_kwargs):
        self.stopped = False
        self.lanes = {}

    def tick(self):
        self.stopped = True


def test_cli_start_clears_stale_stop_flag(tmp_path, monkeypatch):
    (tmp_path / "lanes").mkdir()
    (tmp_path / "lanes" / "_stop").write_text("")
    monkeypatch.setattr("compendium.lanes.LaneDriver", _OneTickDriver)
    assert main(["start", "--vault", str(tmp_path)]) == 0
    assert not (tmp_path / "lanes" / "_stop").exists()


def test_cli_status_prints_status_file(tmp_path, capsys):
    (tmp_path / "lanes").mkdir()
    (tmp_path / "lanes" / "_status.md").write_text("lanes busy: 1/5\n")
    assert main(["status", "--vault", str(tmp_path)]) == 0
    assert "lanes busy: 1/5" in capsys.readouterr().out


def test_cli_status_without_state_reports_no_driver(tmp_path, capsys):
    assert main(["status", "--vault", str(tmp_path)]) == 0
    assert "no driver state" in capsys.readouterr().out
