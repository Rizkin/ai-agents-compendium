"""Lane driver (spec 4.2): run ready Tasks in up to 5 clone lanes."""

from __future__ import annotations

import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from compendium.config import read_gate


@dataclass(frozen=True)
class Task:
    id: str
    status: str
    blocked_by: list[str]
    tier: int | None
    data_gate: str | None
    path: Path


@dataclass(frozen=True)
class RunResult:
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False


class SubprocessRunner:
    def run(self, cmd, cwd, env=None, timeout=None) -> RunResult:
        try:
            out = subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                timeout=timeout,
                capture_output=True,
                text=True,
                check=False,
            )
            return RunResult(out.returncode, out.stdout, out.stderr)
        except subprocess.TimeoutExpired as exc:
            stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
            stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
            return RunResult(returncode=124, stdout=stdout, stderr=stderr, timed_out=True)


LANE_COMMAND = ("claude", "-p", "--model", "haiku", "--permission-mode", "auto")
DEFAULT_TASK_TIMEOUT_S = 7200.0
DEFAULT_TIER_CAPS = {2: 2, 3: 4}


def lane_command(task_id: str) -> list[str]:
    return [*LANE_COMMAND, f"/forge next ai-agents-compendium {task_id}"]


class LaneDriver:
    """One lane = one clone checkout; never two sessions in one checkout."""

    def __init__(
        self,
        tasks_dir: Path,
        vault_dir: Path,
        lanes_root: Path,
        runner,
        clock,
        repo_name: str = "ai-agents-compendium",
        max_lanes: int = 5,
        tier_caps: dict[int, int] | None = None,
        task_timeout_s: float = DEFAULT_TASK_TIMEOUT_S,
        nvm_bin: str | None = None,
    ):
        self.tasks_dir = Path(tasks_dir)
        self.vault_dir = Path(vault_dir)
        self.lanes_root = Path(lanes_root)
        self.runner = runner
        self.clock = clock
        self.repo_name = repo_name
        self.max_lanes = max_lanes
        self.tier_caps = dict(tier_caps or DEFAULT_TIER_CAPS)
        self.task_timeout_s = task_timeout_s
        self.nvm_bin = nvm_bin
        self.executor = ThreadPoolExecutor(max_workers=max_lanes)
        self.lanes: dict[int, object] = {}
        self.refusals: list[str] = []
        self.paused_until: float | None = None
        self.usage_limit_hit = False
        self.stopped = False

    def lane_dir(self, n: int) -> Path:
        return self.lanes_root / f"{self.repo_name}-lane{n}"

    def max_concurrent(self) -> int:
        return 3 if self.usage_limit_hit else self.max_lanes

    def tier_running(self, tier: int) -> int:
        return sum(
            1 for lane in self.lanes.values() if lane.task.tier == tier
        )

    def tick(self) -> None:
        self._reap()
        if self.stopped:
            return
        if self.paused_until is not None and self.clock.now() < self.paused_until:
            return
        for task in ready_tasks(self.tasks_dir):
            if len(self.lanes) >= self.max_concurrent():
                break
            if task.tier not in self.tier_caps:
                self.refusals.append(
                    f"{task.id}: tier {task.tier} refused "
                    "(builders run at tier 2 or 3 only)"
                )
                continue
            if self.tier_running(task.tier) >= self.tier_caps[task.tier]:
                continue
            self._launch(task)

    def drain(self) -> None:
        while self.lanes:
            for future in self.lanes.values():
                future.future.result()
            self._reap()

    def stop(self) -> None:
        self.stopped = True

    def _launch(self, task: Task) -> None:
        for n in range(1, self.max_concurrent() + 1):
            if n not in self.lanes:
                break
        else:
            return
        if not self.lane_dir(n).is_dir():
            self.refusals.append(f"{task.id}: lane clone missing: {self.lane_dir(n)}")
            return
        future = self.executor.submit(
            self.runner.run,
            lane_command(task.id),
            self.lane_dir(n),
            self.child_env(),
            self.task_timeout_s,
        )
        self.lanes[n] = _LaneRun(task, future)

    def child_env(self) -> dict:
        env = dict(os.environ)
        if self.nvm_bin:
            env["PATH"] = f"{self.nvm_bin}:{env.get('PATH', '')}"
        return env

    def _reap(self) -> None:
        for n in sorted(self.lanes):
            lane = self.lanes[n]
            if not lane.future.done():
                continue
            del self.lanes[n]
            self._handle_result(lane.task, lane.future.result())

    def _handle_result(self, task: Task, result: RunResult) -> None:
        del task, result  # escalation lands in the next slice


@dataclass
class _LaneRun:
    task: Task
    future: object


_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _frontmatter_fields(text: str) -> dict[str, str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}
    fields = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _parse_ids(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def parse_task_note(path: Path) -> Task:
    fields = _frontmatter_fields(path.read_text())
    tier_raw = fields.get("tier", "")
    return Task(
        id=fields.get("id") or path.stem,
        status=fields.get("status", ""),
        blocked_by=_parse_ids(fields.get("blocked_by", "")),
        tier=int(tier_raw) if tier_raw.isdigit() else None,
        data_gate=fields.get("data_gate") or None,
        path=path,
    )


def load_tasks(tasks_dir: Path) -> list[Task]:
    return [parse_task_note(p) for p in sorted(tasks_dir.glob("*.md"))]


def gate_passes(task: Task) -> bool:
    if task.data_gate is None:
        return True
    return read_gate(task.data_gate).status == "PASS"


def ready_tasks(tasks_dir: Path) -> list[Task]:
    tasks = {t.id: t for t in load_tasks(tasks_dir)}
    ready = []
    for task in tasks.values():
        if task.status != "todo":
            continue
        deps_ok = all(
            dep in tasks and tasks[dep].status == "done" for dep in task.blocked_by
        )
        if deps_ok and gate_passes(task):
            ready.append(task)
    return ready
