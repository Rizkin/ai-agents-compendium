import threading

from compendium.lanes import RunResult


class FakeClock:
    def __init__(self, start=1_000_000.0):
        self.t = start

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class FakeRunner:
    """Records every call; scripted results are popped in order."""

    def __init__(self, results=None, gate=None):
        self.calls = []
        self.results = list(results or [])
        self.gate = gate
        self._lock = threading.Lock()
        self._gate_lock = threading.Lock()

    def run(self, cmd, cwd, env=None, timeout=None):
        with self._lock:
            self.calls.append((list(cmd), str(cwd), env, timeout))
        if self.gate is not None:
            with self._gate_lock:
                self.gate()
        with self._lock:
            if self.results:
                return self.results.pop(0)
        return RunResult()


def make_driver(tmp_path, tasks, lanes_root, runner, clock, **overrides):
    from compendium.lanes import LaneDriver

    defaults = {
        "tasks_dir": tasks,
        "vault_dir": tmp_path,
        "lanes_root": lanes_root,
        "runner": runner,
        "clock": clock,
        "nvm_bin": "/opt/nvm/bin",
    }
    defaults.update(overrides)
    return LaneDriver(**defaults)
