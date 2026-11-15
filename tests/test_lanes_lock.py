import os
import subprocess
import threading

from compendium import lanes
from compendium.lanes import acquire_start_lock, main, start_lock_path


class _OneTickDriver:
    def __init__(self, **_kwargs):
        self.stopped = False
        self.lanes = {}

    def tick(self):
        self.stopped = True

    def start_observing(self):
        pass

    def finish(self, reason):
        pass


def start(tmp_path, root):
    return main(["start", "--vault", str(tmp_path), "--lanes-root", str(root)])


def test_start_creates_pid_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lanes, "LaneDriver", _OneTickDriver)
    root = tmp_path / "root"
    assert start(tmp_path, root) == 0
    lock = start_lock_path(tmp_path, root)
    assert lock.read_text().strip() == str(os.getpid())


def test_start_refuses_when_live_pid_holds_lock(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(lanes, "LaneDriver", _OneTickDriver)
    root = tmp_path / "root"
    lock = start_lock_path(tmp_path, root)
    lock.parent.mkdir()
    lock.write_text(f"{os.getpid()}\n")
    assert start(tmp_path, root) == 1
    assert "refusing" in capsys.readouterr().err


def test_start_takes_over_stale_pid(tmp_path, monkeypatch):
    monkeypatch.setattr(lanes, "LaneDriver", _OneTickDriver)
    root = tmp_path / "root"
    finished = subprocess.Popen(["true"])
    finished.wait()
    lock = start_lock_path(tmp_path, root)
    lock.parent.mkdir()
    lock.write_text(f"{finished.pid}\n")
    assert start(tmp_path, root) == 0
    assert lock.read_text().strip() == str(os.getpid())


def test_simultaneous_acquires_yield_one_winner(tmp_path):
    root = tmp_path / "root"
    barrier = threading.Barrier(2)
    results = []

    def attempt():
        barrier.wait(5)
        results.append(acquire_start_lock(tmp_path, root))

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert results.count(None) == 1
    assert results.count(start_lock_path(tmp_path, root)) == 1
    assert start_lock_path(tmp_path, root).read_text().strip() == str(os.getpid())


def test_lock_path_is_per_lane_root(tmp_path):
    assert start_lock_path(tmp_path, tmp_path / "a") != start_lock_path(
        tmp_path, tmp_path / "b"
    )
    assert start_lock_path(tmp_path, tmp_path / "a") == start_lock_path(
        tmp_path, tmp_path / "a"
    )
