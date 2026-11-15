"""Lane-driver observability, through the Forge CLI (`bin/obs`, `bin/reap`).

The driver is project code, so it never imports Forge: it calls the CLI. Every call fails open; a missing or broken Forge
means the driver runs exactly as before. Events carry ids, numbers and fixed words only (see Forge `reference/observability.md`):
Task ids, lane numbers, tiers, exit codes, an error class, a wait reason, a decision word. Never text from a lane or an Opus reply.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

LANES_TASK = "_lanes"
SHIP_EVERY_S = 60.0
SPAN_ID = re.compile(r"^[0-9a-f]{16}$")
MARKER_ENV = ("FORGE_RUN_ID", "FORGE_OWNER_PID", "FORGE_RUN_PARENTS", "FORGE_PARENT_SPAN")
_CLASSES = (
    ("balance", re.compile(r"insufficient balance|top up|use balance|credit", re.IGNORECASE)),
    (
        "auth",
        re.compile(
            r"unauthori[sz]ed|invalid api key|authentication|forbidden|\b401\b|\b403\b",
            re.IGNORECASE,
        ),
    ),
    (
        "rate_limit",
        re.compile(
            r"\b429\b|rate.?limit|usage limit|limit reached|quota|too many requests", re.IGNORECASE
        ),
    ),
    ("timeout", re.compile(r"timeout|timed out|\bhung\b|\bidle\b", re.IGNORECASE)),
)
DRIVER_OUTCOME = {"drained": "done", "stopped": "stopped", "error": "error"}


def error_class(text: str) -> str:
    """A fixed class for an error text. The text itself is never recorded."""
    for name, rx in _CLASSES:
        if rx.search(text or ""):
            return name
    return "unknown"


class NullObserver:
    """Does nothing. The driver uses it when Forge's CLI is not installed."""

    enabled = False

    def driver_start(self):
        pass

    def driver_end(self, reason):
        pass

    def lane_start(self, lane, task):
        return None

    def lane_end(self, handle, outcome):
        pass

    def sync_waits(self, waiting):
        pass

    def escalation(self, task_id, exit_code, text, decision):
        pass

    def quota(self, task_id):
        pass

    def reap(self):
        pass

    def tick(self, now):
        pass

    def running_block(self):
        return []


def _call(argv, env, timeout=10):
    return subprocess.run(
        argv, env=env, capture_output=True, text=True, timeout=timeout, check=False
    ).stdout


def _spawn(argv, env):
    subprocess.Popen(
        argv,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


class ForgeObserver(NullObserver):
    enabled = True

    def __init__(self, forge_bin, project, run, call=None, spawn=None):
        self.bin, self.project, self.run = Path(forge_bin), project, run
        self.call, self.spawn = call or _call, spawn or _spawn
        self.driver_id = None
        self.waits: dict[str, tuple[str, str | None]] = {}
        self._last_ship = None

    def _env(self, parent=None):
        env = {k: v for k, v in os.environ.items() if k not in MARKER_ENV}
        env["FORGE_TRACE_RUN"] = self.run
        if parent:
            env["FORGE_PARENT_SPAN"] = parent
        return env

    def _obs(self, *args, parent=None):
        try:
            argv = [str(self.bin / "obs"), *args, "--project", self.project, "--task", LANES_TASK]
            return (self.call(argv, self._env(parent)) or "").strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    @staticmethod
    def _attrs(**attrs):
        out = []
        for key, value in attrs.items():
            if value is not None:
                out += ["--attr", f"{key}={value}"]
        return out

    def _start(self, name, **attrs):
        out = self._obs(
            "span-start",
            name,
            *self._attrs(**attrs),
            parent=self.driver_id if name != "driver" else None,
        )
        return out if SPAN_ID.match(out) else None

    def _end(self, span_id, outcome=None):
        if span_id:
            self._obs("span-end", span_id, *(["--outcome", outcome] if outcome else []))

    def driver_start(self):
        self.driver_id = self._start("driver")

    def driver_end(self, reason):
        self._obs("point", "driver.exit", *self._attrs(reason=reason), parent=self.driver_id)
        self._end(self.driver_id, DRIVER_OUTCOME.get(reason, "error"))
        self._ship()

    def lane_start(self, lane, task):
        return self._start("lane", lane=lane, task_id=task.id, tier=task.tier)

    def lane_end(self, handle, outcome):
        self._end(handle, outcome)

    def sync_waits(self, waiting):
        for task_id, (reason, span_id) in list(self.waits.items()):
            if waiting.get(task_id) != reason:
                self._end(span_id)
                del self.waits[task_id]
        for task_id, reason in waiting.items():
            if task_id not in self.waits:
                self.waits[task_id] = (reason, self._start("wait", task_id=task_id, reason=reason))

    def escalation(self, task_id, exit_code, text, decision):
        self._obs(
            "point",
            "escalation",
            *self._attrs(
                task_id=task_id,
                exit_code=exit_code,
                error_class=error_class(text),
                decision=decision,
            ),
            parent=self.driver_id,
        )

    def quota(self, task_id):
        self._obs(
            "point",
            "quota.limit_hit",
            *self._attrs(task_id=task_id, reason="usage_limit", error_class="rate_limit"),
            parent=self.driver_id,
        )

    def _ship(self):
        try:
            self.spawn([str(self.bin / "obs"), "ship"], self._env())
        except OSError:
            pass

    def reap(self):
        try:
            self.spawn([str(self.bin / "reap"), "--kill"], self._env())
        except OSError:
            pass

    def tick(self, now):
        if self._last_ship is None or now - self._last_ship >= SHIP_EVERY_S:
            self._last_ship = now
            self._ship()

    def running_block(self):
        try:
            argv = [str(self.bin / "obs"), "status", "--md"]
            lines = (self.call(argv, self._env()) or "").splitlines()
        except (OSError, subprocess.SubprocessError):
            return []
        return lines if lines and lines[0] == "## Running now" else []


def from_forge(forge_bin, project, run):
    """A ForgeObserver when Forge's `obs` CLI is installed there, else a NullObserver."""
    if (Path(forge_bin) / "obs").exists():
        return ForgeObserver(forge_bin, project, run)
    return NullObserver()
