"""Lane driver (spec 4.2): run ready Tasks in up to 5 clone lanes."""

from __future__ import annotations

import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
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
        combined = result.stdout + "\n" + result.stderr
        if result.returncode != 0 and USAGE_LIMIT_RE.search(combined):
            reset = parse_reset_time(combined, self.clock.now())
            if reset is not None:
                self.paused_until = reset
                self.usage_limit_hit = True
                return
        if result.returncode == 0 and not result.timed_out:
            return
        issue = "timed out" if result.timed_out else "lane failed"
        session_log = (result.stdout + "\n" + result.stderr).strip()[-4000:]
        self._escalate(task, issue, f"Session log (tail):\n{session_log}")

    def check_gates(self) -> list[str]:
        """Reopen done Tasks whose gate file now reports FAIL."""
        reopened = []
        for task in load_tasks(self.tasks_dir):
            if task.status != "done" or task.data_gate is None:
                continue
            gate = read_gate(task.data_gate)
            if gate.status != "FAIL":
                continue
            self._reopen_with_gate(task, gate)
            reopened.append(task.id)
        return reopened

    def _reopen_with_gate(self, task: Task, gate) -> None:
        counts = json.dumps(gate.counts, sort_keys=True)
        _update_note(task, "blocked", counts_line=f"gate FAIL counts: {counts}")
        self._escalate(task, "gate FAIL", f"Gate file:\nstatus: FAIL\ncounts: {counts}")

    def _escalate(self, task: Task, issue: str, evidence: str) -> str:
        prompt = (
            f"Task {task.id} {issue} in a build lane.\n"
            f"Task note:\n{task.path.read_text()}\n"
            f"{evidence}\n"
            "Reply with exactly one decision word: retry, re-tier, split, "
            "re-spec, park."
        )
        reply = self.runner.run(
            ["claude", "-p", "--model", "opus", prompt],
            self.vault_dir,
            self.child_env(),
            ESCALATION_TIMEOUT_S,
        )
        decision = parse_decision(reply.stdout)
        effect = apply_decision(task, decision)
        self._write_escalation(task, issue, decision, effect, reply)
        return decision

    def _write_escalation(
        self, task: Task, issue: str, decision: str, effect: str, reply: RunResult
    ) -> None:
        escalations = self.vault_dir / "escalations"
        escalations.mkdir(parents=True, exist_ok=True)
        shown = decision if decision else "UNPARSEABLE"
        lines = [
            f"issue: {task.id} {issue} (rc={reply.returncode})",
            f"decision: {shown} (Opus)",
            f"effect: {effect}",
        ]
        (escalations / f"{task.id}.md").write_text("\n".join(lines) + "\n")


DECISIONS = ("retry", "re-tier", "split", "re-spec", "park")
ESCALATION_TIMEOUT_S = 1800.0
OPPOSITE_TIER = {2: 3, 3: 2}
USAGE_LIMIT_RE = re.compile(r"usage limit", re.IGNORECASE)
RESET_TIME_RE = re.compile(r"resets?\s+(?:at\s+)?(\d{1,2}):(\d{2})", re.IGNORECASE)


def parse_reset_time(text: str, now: float) -> float | None:
    match = RESET_TIME_RE.search(text)
    if not match:
        return None
    reset = datetime.fromtimestamp(now).replace(
        hour=int(match.group(1)), minute=int(match.group(2)), second=0, microsecond=0
    )
    if reset.timestamp() <= now:
        reset += timedelta(days=1)
    return reset.timestamp()


def parse_decision(stdout: str) -> str | None:
    lowered = stdout.lower()
    for word in DECISIONS:
        if re.search(rf"\b{re.escape(word)}\b", lowered):
            return word
    return None


def _update_note(
    task: Task, status: str, tier: int | None = None, counts_line: str | None = None
) -> None:
    text = task.path.read_text()
    match = _FRONTMATTER.match(text)
    if not match:
        return
    head, body = text[: match.end()], text[match.end() :]
    lines = []
    for line in head.splitlines():
        if line.startswith("status:"):
            line = f"status: {status}"
        elif line.startswith("tier:") and tier is not None:
            line = f"tier: {tier}"
        lines.append(line)
    if counts_line:
        body = body.rstrip("\n") + f"\n\n{counts_line}\n"
    task.path.write_text("\n".join(lines) + "\n" + body)


def apply_decision(task: Task, decision: str | None) -> str:
    if decision == "retry":
        _update_note(task, "todo")
        return f"{task.id} returned to todo"
    if decision == "re-tier":
        new_tier = OPPOSITE_TIER.get(task.tier)
        _update_note(task, "todo", tier=new_tier)
        return f"{task.id} re-tiered to {new_tier}"
    if decision == "split":
        _update_note(task, "blocked")
        return f"{task.id} parked as blocked pending split into new Tasks"
    if decision == "re-spec":
        _update_note(task, "blocked")
        return f"{task.id} parked as blocked pending re-spec within section 11"
    if decision == "park":
        _update_note(task, "parked")
        return f"{task.id} parked"
    _update_note(task, "blocked")
    return f"{task.id} blocked; Opus reply had no decision word"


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
