"""Lane driver (spec 4.2): run ready Tasks in up to 5 clone lanes."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from compendium import forge_obs
from compendium.config import gate_file_status, read_gate


@dataclass(frozen=True)
class Task:
    id: str
    status: str
    blocked_by: list[str]
    tier: int | None
    data_gate: str | None
    path: Path
    escalations: int = 0
    needs_user: bool = False
    blocked_reason: str | None = None
    relaunches: int = 0


@dataclass(frozen=True)
class RunResult:
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False


class SubprocessRunner:
    def run(self, cmd, cwd, env=None, timeout=None) -> RunResult:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate()
            return RunResult(
                returncode=124, stdout=stdout or "", stderr=stderr or "", timed_out=True
            )
        return RunResult(proc.returncode, stdout, stderr)


LANE_COMMAND = ("claude", "-p", "--model", "haiku", "--permission-mode", "auto")
HEADLESS_LANE_PROMPT = (
    "You are a headless lane. Never use run_in_background. "
    "Run bin/build and every long command in the foreground. "
    "Do not end your turn until the Task is merged or blocked."
)
DEFAULT_TASK_TIMEOUT_S = 7200.0
LANE_BASH_TIMEOUT_MS = "3600000"
DEFAULT_TIER_CAPS = {2: 2, 3: 4}


TIER3_LANE_PROMPT = (
    " For every Tier 3 build run bin/build with --tool opencode; "
    "Command Code is not a builder route in this project."
)


def lane_command(task_id: str, tier: int | None = None) -> list[str]:
    prompt = HEADLESS_LANE_PROMPT + (TIER3_LANE_PROMPT if tier == 3 else "")
    return [
        *LANE_COMMAND,
        "--append-system-prompt",
        prompt,
        f"/forge next ai-agents-compendium {task_id}",
    ]


@dataclass(frozen=True)
class _PendingEscalation:
    task: Task
    issue: str
    evidence: str
    lane_rc: int | None
    due_at: float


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
        status_interval_s: float = 300.0,
        builder_alive=None,
        observer=None,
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
        self.refusals: dict[str, str] = {}
        self.stalled: dict[str, str] = {}
        self.paused_until: float | None = None
        self.usage_limit_hit = False
        self.stopped = False
        self.status_interval_s = status_interval_s
        self.last_status_write: float | None = None
        self.builder_alive = builder_alive or default_builder_alive
        self.pending_relaunches: list[Task] = []
        self.recovered: set[str] = set()
        self.pending_escalations: dict[str, _PendingEscalation] = {}
        self.escalation_failures: dict[str, int] = {}
        self.observer = observer or forge_obs.NullObserver()

    def _obs(self, name: str, *args, default=None):
        """Call the observer; whatever it does, the driver carries on."""
        try:
            return getattr(self.observer, name)(*args)
        except Exception:  # noqa: BLE001 - an observer must never stop the driver
            return default

    def start_observing(self) -> None:
        self._obs("driver_start")
        self._obs("reap")

    def finish(self, reason: str) -> None:
        """The driver is exiting: leave a status note that says so, and close the driver span."""
        lines = [ln for ln in self.snapshot_lines(running=False) if not re.match(r"lane\d+: ", ln)]
        lines[0] = f"lanes busy: 0/{self.max_lanes}"
        stamp = datetime.fromtimestamp(self.clock.now(), tz=UTC).strftime("%Y-%m-%d %H:%M:%SZ")
        lines.insert(1, f"driver: exited {stamp} ({reason})")
        status_dir = self.vault_dir / "lanes"
        status_dir.mkdir(parents=True, exist_ok=True)
        (status_dir / STATUS_FILE).write_text("\n".join(lines) + "\n")
        self._obs("driver_end", reason)

    def _waiting(self) -> dict[str, str]:
        """Why each todo Task is not running: needs_user, paused, blocker or slot."""
        running = {lane.task.id for lane in self.lanes.values()}
        paused = self.stopped or (self.paused_until is not None and self.clock.now() < self.paused_until)
        tasks = {t.id: t for t in load_tasks(self.tasks_dir)}
        waiting: dict[str, str] = {}
        for task in tasks.values():
            if task.status != "todo" or task.id in running:
                continue
            if task.needs_user:
                waiting[task.id] = "needs_user"
            elif paused:
                waiting[task.id] = "paused"
            elif any(dep not in tasks or tasks[dep].status != "done" for dep in task.blocked_by) or (
                task.data_gate and any(not tasks[d].data_gate or read_gate(d).status != "PASS" for d in task.blocked_by if d in tasks)
            ):
                waiting[task.id] = "blocker"
            else:
                waiting[task.id] = "slot"
        for task in self.pending_relaunches:
            if task.id not in running:
                waiting.setdefault(task.id, "paused" if paused else "slot")
        return waiting

    def lane_dir(self, n: int) -> Path:
        return self.lanes_root / f"{self.repo_name}-lane{n}"

    def max_concurrent(self) -> int:
        return 3 if self.usage_limit_hit else self.max_lanes

    def tier_running(self, tier: int) -> int:
        return sum(
            1 for lane in self.lanes.values() if lane.task.tier == tier
        )

    def tick(self) -> None:
        self._check_stop_flag()
        if not self.stopped:
            self.check_gates()
        self._reap()
        if not self.stopped and not (
            self.paused_until is not None and self.clock.now() < self.paused_until
        ):
            self._run_due_escalations()
            lane_ids = {lane.task.id for lane in self.lanes.values()}
            queued_ids = {t.id for t in self.pending_relaunches}
            held_ids = set(self.pending_escalations)
            self._recover_stranded(lane_ids | queued_ids | held_ids)
            self._consume_relaunches(lane_ids | held_ids)
            active_ids = (
                {lane.task.id for lane in self.lanes.values()}
                | {t.id for t in self.pending_relaunches}
                | held_ids
            )
            for task in ready_tasks(self.tasks_dir):
                if task.id in active_ids:
                    continue
                if task.id in self.stalled:
                    continue
                if task.needs_user:
                    continue
                if len(self.lanes) >= self.max_concurrent():
                    break
                if task.tier not in self.tier_caps:
                    self.refusals[task.id] = (
                        f"{task.id}: tier {task.tier} refused "
                        "(builders run at tier 2 or 3 only)"
                    )
                    continue
                if self.tier_running(task.tier) >= self.tier_caps[task.tier]:
                    continue
                self._launch(task)
        self._write_status_if_due()
        if self.observer.enabled:
            self._obs("sync_waits", self._waiting())
        self._obs("tick", self.clock.now())

    def _recover_stranded(self, active_ids: set[str]) -> None:
        for task in load_tasks(self.tasks_dir):
            if (
                task.status == "doing"
                and task.relaunches >= 1
                and not task.needs_user
                and task.id not in active_ids
                and task.id not in self.recovered
                and not self.builder_alive(task)
            ):
                self.recovered.add(task.id)
                self.pending_relaunches.append(task)

    def _consume_relaunches(self, active_ids: set[str]) -> None:
        pending, self.pending_relaunches = self.pending_relaunches, []
        for task in pending:
            if task.id in active_ids:
                continue
            fresh = parse_task_note(task.path)
            if fresh.status != "doing" or fresh.needs_user:
                continue
            if len(self.lanes) >= self.max_concurrent():
                self.pending_relaunches.append(task)
                continue
            if fresh.tier not in self.tier_caps:
                self.refusals[fresh.id] = (
                    f"{fresh.id}: tier {fresh.tier} refused "
                    "(builders run at tier 2 or 3 only)"
                )
                continue
            if self.tier_running(fresh.tier) >= self.tier_caps[fresh.tier]:
                self.pending_relaunches.append(task)
                continue
            self._launch(fresh)

    def _check_stop_flag(self) -> None:
        if (self.vault_dir / "lanes" / STOP_FLAG).exists():
            self.stopped = True

    def snapshot_lines(self, running: bool = True) -> list[str]:
        lines = [f"lanes busy: {len(self.lanes)}/{self.max_concurrent()}"]
        if self.stopped:
            lines.append("stopped: draining")
        if self.paused_until is not None:
            lines.append(f"paused until: {self.paused_until:.0f}")
        for n, lane in sorted(self.lanes.items()):
            lines.append(f"lane{n}: {lane.task.id} (tier {lane.task.tier}) running")
        lines += [f"refused: {r}" for r in self.refusals.values()]
        lines += list(self.stalled.values())
        lines += [
            f"{task_id}: Opus escalation retry pending "
            f"(failure {self.escalation_failures.get(task_id, 0)} of {MAX_ESCALATION_CALL_FAILURES})"
            for task_id in self.pending_escalations
        ]
        needs = [
            f"- {t.id}: {t.blocked_reason or 'needs_user set'}"
            for t in load_tasks(self.tasks_dir)
            if t.needs_user
        ]
        if needs:
            lines.append("## Needs you")
            lines += needs
        if running:
            lines += self._obs("running_block", default=[]) or []
        return lines

    def _write_status_if_due(self) -> None:
        now = self.clock.now()
        if self.last_status_write is not None and now - self.last_status_write < self.status_interval_s:
            return
        status_dir = self.vault_dir / "lanes"
        status_dir.mkdir(parents=True, exist_ok=True)
        (status_dir / STATUS_FILE).write_text(
            "\n".join(self.snapshot_lines()) + "\n"
        )
        self.last_status_write = now

    def drain(self) -> None:
        while self.lanes:
            for future in self.lanes.values():
                future.wait()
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
            self.refusals[task.id] = f"{task.id}: lane clone missing: {self.lane_dir(n)}"
            return
        env = self.child_env()
        env["BASH_DEFAULT_TIMEOUT_MS"] = LANE_BASH_TIMEOUT_MS
        env["BASH_MAX_TIMEOUT_MS"] = LANE_BASH_TIMEOUT_MS
        future = self.executor.submit(
            self.runner.run,
            lane_command(task.id, task.tier),
            self.lane_dir(n),
            env,
            self.task_timeout_s,
        )
        self.lanes[n] = _LaneRun(task, future, self._obs("lane_start", n, task))

    def child_env(self) -> dict:
        env = {}
        source = os.environ
        for key in ENV_ALLOWLIST:
            if key in source:
                env[key] = source[key]
        for key, value in source.items():
            if key.startswith("XDG_") or key in GIT_IDENTITY_VARS:
                env[key] = value
        if self.nvm_bin:
            env["PATH"] = f"{self.nvm_bin}:{env.get('PATH', '')}"
        for key in list(env):
            if key in FORBIDDEN_ENV or key.startswith(FORBIDDEN_ENV_PREFIXES) or SECRET_SUFFIX_RE.search(key):
                del env[key]
        return env

    def _reap(self) -> None:
        for n in sorted(self.lanes):
            lane = self.lanes[n]
            if not lane.future.done():
                continue
            del self.lanes[n]
            outcome = self._handle_result(lane.task, lane.wait())
            self._obs("lane_end", lane.span, outcome)
            self._obs("reap")

    def _handle_result(self, task: Task, result: RunResult) -> str:
        """Handle a finished lane. Returns how it ended: done, relaunched, escalated, hard, stopped or infra."""
        fresh = parse_task_note(task.path)
        if fresh.needs_user:
            return "hard"
        combined = result.stdout + "\n" + result.stderr
        if result.returncode != 0 and USAGE_LIMIT_RE.search(combined):
            reset = parse_reset_time(combined, self.clock.now())
            if reset is not None:
                self.paused_until = reset
                self.usage_limit_hit = True
                self._obs("quota", task.id)
                return "infra"
        if result.returncode == 0 and not result.timed_out:
            if fresh.status == "todo":
                return self._exit_before_start(task, fresh, result)
            if fresh.status == "doing":
                return self._exit_safety_net(task, fresh, result)
            return "done" if fresh.status == "done" else "stopped"
        issue = "timed out" if result.timed_out else "lane failed"
        session_log = (result.stdout + "\n" + result.stderr).strip()[-4000:]
        self._escalate(task, issue, f"Session log (tail):\n{session_log}", lane_rc=result.returncode)
        return "hard" if parse_task_note(task.path).needs_user else "escalated"

    def _exit_before_start(self, task: Task, fresh: Task, result: RunResult) -> str:
        """rc 0 with the note still todo: the lane never began the Task.

        Counts against the same lane_relaunches budget as a mid-Task exit. The ready loop
        relaunches a todo note on its own, so nothing is queued here."""
        if self.builder_alive(fresh):
            self.stalled[task.id] = f"{task.id}: exited without status change"
            return "stopped"
        if fresh.relaunches >= MAX_LANE_RELAUNCHES:
            self._hard_block_lane_exit(task, fresh, result, "before the Task starts")
            return "hard"
        _update_note(fresh, fresh.status, relaunches=fresh.relaunches + 1)
        return "relaunched"

    def _hard_block_lane_exit(
        self, task: Task, fresh: Task, result: RunResult, when: str
    ) -> None:
        issue = f"lane keeps exiting {when}"
        _update_note(
            fresh, "blocked", needs_user=True, blocked_reason=f"HARD: {issue}"
        )
        self._write_escalation(
            task,
            issue,
            None,
            f"{task.id} blocked as hard error",
            lane_rc=result.returncode,
            hard=True,
            reason=f"{issue} after {MAX_LANE_RELAUNCHES} relaunches",
        )

    def _exit_safety_net(self, task: Task, fresh: Task, result: RunResult) -> str:
        if self.builder_alive(fresh):
            return "stopped"
        if fresh.relaunches >= MAX_LANE_RELAUNCHES:
            self._hard_block_lane_exit(task, fresh, result, "mid-Task")
            return "hard"
        _update_note(fresh, fresh.status, relaunches=fresh.relaunches + 1)
        self.pending_relaunches.append(fresh)
        return "relaunched"

    def check_gates(self) -> list[str]:
        """Reopen done Tasks whose gate file exists and reports FAIL."""
        reopened = []
        running = {lane.task.id for lane in self.lanes.values()}
        for task in load_tasks(self.tasks_dir):
            if task.id in running:
                continue
            if task.needs_user or task.status != "done" or not task.data_gate:
                continue
            if gate_file_status(task.id) != "FAIL":
                continue
            self._reopen_with_gate(task, read_gate(task.id))
            reopened.append(task.id)
        return reopened

    def _reopen_with_gate(self, task: Task, gate) -> None:
        counts = json.dumps(gate.counts, sort_keys=True)
        _update_note(task, "blocked", counts_line=f"gate FAIL counts: {counts}")
        self._escalate(task, "gate FAIL", f"Gate file:\nstatus: FAIL\ncounts: {counts}")

    def _escalate(self, task: Task, issue: str, evidence: str, lane_rc: int | None = None) -> str | None:
        fresh = parse_task_note(task.path)
        if fresh.escalations >= 1:
            _update_note(
                fresh,
                "blocked",
                needs_user=True,
                blocked_reason="HARD: failed again after its one Opus decision",
            )
            self._write_escalation(
                task,
                issue,
                None,
                f"{task.id} blocked as hard error",
                lane_rc=lane_rc,
                hard=True,
            )
            return None
        prompt = (
            f"Task {task.id} {issue} in a build lane.\n"
            f"Task note:\n{task.path.read_text()}\n"
            f"{evidence}\n"
            'Reply with the first line exactly "DECISION: <word>" where <word> '
            "is one of: retry, re-tier, split, re-spec, park."
        )
        counted = parse_task_note(task.path)
        _update_note(counted, counted.status, escalations=counted.escalations + 1)
        try:
            reply = self.runner.run(
                ["claude", "-p", "--model", "opus", prompt],
                self.vault_dir,
                self.child_env(),
                ESCALATION_TIMEOUT_S,
            )
        except OSError as exc:
            reply = RunResult(returncode=127, stderr=f"escalation failed: {exc}")
        if reply.returncode != 0:
            self._obs("escalation", task.id, reply.returncode, reply.stderr + "\n" + reply.stdout, None)
            self._escalation_call_failed(
                task, issue, evidence, lane_rc, reply, counted.escalations
            )
            return None
        self.escalation_failures.pop(task.id, None)
        decision = parse_decision(reply.stdout)
        self._obs("escalation", task.id, 0, reply.stderr, decision)
        counted = parse_task_note(task.path)
        effect = apply_decision(counted, decision)
        self._write_escalation(
            task,
            issue,
            decision,
            effect,
            reply,
            lane_rc=lane_rc,
            hard=decision not in ("retry", "re-tier"),
        )
        return decision

    def _escalation_call_failed(
        self,
        task: Task,
        issue: str,
        evidence: str,
        lane_rc: int | None,
        reply: RunResult,
        escalations_before: int,
    ) -> None:
        """The Opus call itself exited non-zero: that is not a decision and costs no escalation."""
        current = parse_task_note(task.path)
        _update_note(current, current.status, escalations=escalations_before)
        failures = self.escalation_failures.get(task.id, 0) + 1
        self.escalation_failures[task.id] = failures
        if failures >= MAX_ESCALATION_CALL_FAILURES:
            self.pending_escalations.pop(task.id, None)
            self.escalation_failures.pop(task.id, None)
            current = parse_task_note(task.path)
            _update_note(
                current,
                "blocked",
                needs_user=True,
                blocked_reason="HARD: Opus escalation unavailable",
            )
            self._write_escalation(
                task,
                issue,
                None,
                f"{task.id} blocked as hard error after {failures} failed Opus calls",
                lane_rc=lane_rc,
                hard=True,
                call_failed=reply,
            )
            return
        delay = ESCALATION_RETRY_BACKOFF_S[failures - 1]
        self.pending_escalations[task.id] = _PendingEscalation(
            task, issue, evidence, lane_rc, self.clock.now() + delay
        )
        self._write_escalation(
            task,
            issue,
            None,
            f"{task.id} held; Opus call retried in {delay:.0f}s "
            f"(failure {failures} of {MAX_ESCALATION_CALL_FAILURES})",
            lane_rc=lane_rc,
            call_failed=reply,
        )

    def _run_due_escalations(self) -> None:
        now = self.clock.now()
        for task_id, pending in list(self.pending_escalations.items()):
            if pending.due_at > now:
                continue
            del self.pending_escalations[task_id]
            if parse_task_note(pending.task.path).needs_user:
                self.escalation_failures.pop(task_id, None)
                continue
            self._escalate(pending.task, pending.issue, pending.evidence, pending.lane_rc)

    def _write_escalation(
        self,
        task: Task,
        issue: str,
        decision: str | None,
        effect: str,
        reply: RunResult | None = None,
        lane_rc: int | None = None,
        hard: bool = False,
        reason: str | None = None,
        call_failed: RunResult | None = None,
    ) -> None:
        escalations = self.vault_dir / "escalations"
        escalations.mkdir(parents=True, exist_ok=True)
        rc_part = f" (lane rc={lane_rc})" if lane_rc is not None else ""
        lines = [f"issue: {task.id} {issue}{rc_part}"]
        if call_failed is not None:
            lines.append(f"decision: none (Opus call failed, rc={call_failed.returncode})")
            lines.append(f"stderr: {redact_stderr(call_failed.stderr)}")
        elif reply is None and reason is not None:
            lines.append("decision: none (Opus not called)")
            lines.append(f"reason: {reason}")
        elif reply is None:
            lines.append("decision: budget spent (Opus not called)")
            lines.append("reason: one Opus decision already used")
        else:
            shown = decision if decision else "UNPARSEABLE"
            lines.append(f"decision: {shown} (Opus rc={reply.returncode})")
            if decision == "park" or decision is None:
                lines.append(f"reason: {parse_decision_reason(reply.stdout)}")
        lines.append(f"effect: {effect}")
        if hard:
            lines.append("hard: true")
        path = escalations / f"{task.id}.md"
        records = len(_RECORD_RE.findall(path.read_text())) if path.exists() else 0
        record = "\n".join([f"record: {records + 1}", *lines])
        if path.exists():
            previous = path.read_text().rstrip("\n")
            path.write_text(f"{previous}\n\n---\n\n{record}\n")
        else:
            path.write_text(record + "\n")


DECISIONS = ("retry", "re-tier", "split", "re-spec", "park")
ESCALATION_TIMEOUT_S = 1800.0
MAX_LANE_RELAUNCHES = 2
MAX_ESCALATION_CALL_FAILURES = 3
ESCALATION_RETRY_BACKOFF_S = (900.0, 3600.0)
STDERR_TAIL_CHARS = 600
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(
        r"(?i)\b[\w.-]*(?:token|key|secret|password|passwd|credential|authorization)"
        r"[\w.-]*\s*[=:]\s*\S+"
    ),
    re.compile(r"\b(?:sk|pk|ghp|gho|ghs|github_pat|xox[a-z])[-_][A-Za-z0-9_-]{8,}"),
    re.compile(r"(?=[A-Za-z0-9+/_=-]*\d)[A-Za-z0-9+/_=-]{32,}"),
)


def redact_stderr(text: str, limit: int = STDERR_TAIL_CHARS) -> str:
    """One line, secrets masked, last `limit` characters: safe to keep in the vault."""
    flat = " ".join(text.split())
    for pattern in _SECRET_PATTERNS:
        flat = pattern.sub("<redacted>", flat)
    return flat[-limit:] or "(empty)"
STOP_FLAG = "_stop"
STATUS_FILE = "_status.md"
OPPOSITE_TIER = {2: 3, 3: 2}
USAGE_LIMIT_RE = re.compile(r"usage limit", re.IGNORECASE)
_RECORD_RE = re.compile(r"(?m)^record: \d+$")
TASK_ID_RE = re.compile(r"^[A-Za-z]+-\d+[a-z]?(?=-|$)")
RESET_TIME_RE = re.compile(r"resets?\s+(?:at\s+)?(\d{1,2}):(\d{2})", re.IGNORECASE)
ENV_ALLOWLIST = ("PATH", "HOME", "TERM", "LANG", "USER", "COMPENDIUM_DATA")
GIT_IDENTITY_VARS = (
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
)
FORBIDDEN_ENV = {"OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"}
FORBIDDEN_ENV_PREFIXES = ("ANTHROPIC_", "ZAI_", "OPENAI_", "OPENROUTER_")
SECRET_SUFFIX_RE = re.compile(r"_(KEY|TOKEN|SECRET)\Z")


def parse_reset_time(text: str, now: float) -> float | None:
    match = RESET_TIME_RE.search(text)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    reset = datetime.fromtimestamp(now).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if reset.timestamp() <= now:
        reset += timedelta(days=1)
    return reset.timestamp()


DECISION_LINE_RE = re.compile(r"(?i)^\s*DECISION:\s*([a-z][a-z-]*)\s*$")


def parse_decision(stdout: str) -> str | None:
    for line in stdout.splitlines():
        if not line.strip():
            continue
        match = DECISION_LINE_RE.match(line)
        if not match:
            return None
        word = match.group(1).lower()
        return word if word in DECISIONS else None
    return None


def parse_decision_reason(stdout: str) -> str:
    for line in stdout.splitlines():
        if not line.strip():
            continue
        match = DECISION_LINE_RE.match(line)
        if not match:
            return "unparseable"
        return match.group(1).lower()
    return "unparseable"


def _update_note(
    task: Task,
    status: str,
    tier: int | None = None,
    counts_line: str | None = None,
    escalations: int | None = None,
    needs_user: bool | None = None,
    blocked_reason: str | None = None,
    relaunches: int | None = None,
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
        elif line.startswith("escalations:") and escalations is not None:
            line = f"escalations: {escalations}"
        elif line.startswith("needs_user:") and needs_user is not None:
            line = f"needs_user: {'true' if needs_user else 'false'}"
        elif line.startswith("blocked_reason:") and blocked_reason is not None:
            line = f'blocked_reason: "{blocked_reason}"'
        elif line.startswith("lane_relaunches:") and relaunches is not None:
            line = f"lane_relaunches: {relaunches}"
        lines.append(line)
    missing = []
    if escalations is not None and not any(
        line.startswith("escalations:") for line in lines
    ):
        missing.append(f"escalations: {escalations}")
    if needs_user is not None and not any(
        line.startswith("needs_user:") for line in lines
    ):
        missing.append(f"needs_user: {'true' if needs_user else 'false'}")
    if blocked_reason is not None and not any(
        line.startswith("blocked_reason:") for line in lines
    ):
        missing.append(f'blocked_reason: "{blocked_reason}"')
    if relaunches is not None and not any(
        line.startswith("lane_relaunches:") for line in lines
    ):
        missing.append(f"lane_relaunches: {relaunches}")
    if missing:
        closing = max(i for i, line in enumerate(lines) if line.strip() == "---")
        lines[closing:closing] = missing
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
    word = decision if decision else "unparseable"
    _update_note(
        task, "blocked", needs_user=True, blocked_reason=f"HARD: Opus decided {word}"
    )
    if decision == "split":
        return f"{task.id} blocked as hard error pending split into new Tasks"
    if decision == "re-spec":
        return f"{task.id} blocked as hard error pending re-spec within section 11"
    if decision == "park":
        return f"{task.id} parked as hard error"
    return f"{task.id} blocked as hard error; decision unparseable"


@dataclass
class _LaneRun:
    task: Task
    future: object
    span: object = None

    def wait(self) -> RunResult:
        try:
            return self.future.result()
        except OSError as exc:
            return RunResult(returncode=1, stderr=f"runner error: {exc!r}")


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
    raw = raw.strip().removeprefix("[").removesuffix("]")
    return [part.strip() for part in raw.split(",") if part.strip()]


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _task_id(path: Path, fields: dict[str, str]) -> str:
    explicit = fields.get("id", "").strip()
    if explicit:
        return explicit
    match = TASK_ID_RE.match(path.stem)
    return match.group(0) if match else path.stem


def parse_task_note(path: Path) -> Task:
    fields = _frontmatter_fields(path.read_text())
    tier_raw = fields.get("tier", "")
    escalations_raw = _unquote(fields.get("escalations", "")).strip()
    relaunches_raw = _unquote(fields.get("lane_relaunches", "")).strip()
    return Task(
        id=_task_id(path, fields),
        status=fields.get("status", ""),
        blocked_by=_parse_ids(fields.get("blocked_by", "")),
        tier=int(tier_raw) if tier_raw.isdigit() else None,
        data_gate=_unquote(fields.get("data_gate", "")) or None,
        path=path,
        escalations=int(escalations_raw) if escalations_raw.isdigit() else 0,
        needs_user=_unquote(fields.get("needs_user", "")).strip().lower() == "true",
        blocked_reason=_unquote(fields.get("blocked_reason", "")) or None,
        relaunches=int(relaunches_raw) if relaunches_raw.isdigit() else 0,
    )


def load_tasks(tasks_dir: Path) -> list[Task]:
    return [parse_task_note(p) for p in sorted(tasks_dir.glob("*.md"))]


def ready_tasks(tasks_dir: Path) -> list[Task]:
    tasks = {t.id: t for t in load_tasks(tasks_dir)}
    ready = []
    for task in tasks.values():
        if task.status != "todo":
            continue
        deps_ok = all(
            dep in tasks and tasks[dep].status == "done" for dep in task.blocked_by
        )
        gates_ok = all(
            not tasks[dep].data_gate or read_gate(dep).status == "PASS"
            for dep in task.blocked_by
            if dep in tasks
        )
        if deps_ok and gates_ok:
            ready.append(task)
    return ready


def default_builder_alive(task: Task, argvs: list[list[str]] | None = None) -> bool:
    if argvs is None:
        argvs = _proc_cmdlines(Path("/proc"))
    for argv in argvs:
        if _is_build_argv(argv) and _argv_mentions_task(argv, task.id):
            return True
    return False


def _proc_cmdlines(proc_root: Path) -> list[list[str]]:
    argvs = []
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return argvs
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv = [part.decode(errors="replace") for part in raw.split(b"\0") if part]
        if argv:
            argvs.append(argv)
    return argvs


def _is_build_argv(argv: list[str]) -> bool:
    for i, part in enumerate(argv):
        if part == "bin/build" or part.endswith("/bin/build"):
            return True
        if part == "build" and i > 0 and Path(argv[i - 1]).name.startswith("python"):
            return True
    return False


def _worktree_has_task_id(value: str, task_id: str) -> bool:
    return (
        re.search(re.escape(task_id) + r"(?![A-Za-z0-9]|-\d)", value) is not None
    )


def _argv_mentions_task(argv: list[str], task_id: str) -> bool:
    for i, part in enumerate(argv):
        if part == "--task" and i + 1 < len(argv) and argv[i + 1] == task_id:
            return True
        if part == f"--task={task_id}":
            return True
        if part == "--worktree" and i + 1 < len(argv) and _worktree_has_task_id(
            argv[i + 1], task_id
        ):
            return True
        if part.startswith("--worktree=") and _worktree_has_task_id(
            part.removeprefix("--worktree="), task_id
        ):
            return True
    return False


class RealClock:
    def now(self) -> float:
        import time

        return time.time()

    def sleep(self, seconds: float) -> None:
        import time

        time.sleep(seconds)


def discover_nvm_bin() -> str | None:
    versions = Path.home() / ".nvm" / "versions" / "node"
    bins = sorted(versions.glob("*/bin"))
    return str(bins[-1]) if bins else None


def _default_vault() -> Path | None:
    import os

    raw = os.environ.get("COMPENDIUM_VAULT")
    return Path(raw).expanduser() if raw else None


def start_lock_path(vault_dir: Path, lanes_root: Path) -> Path:
    key = hashlib.sha256(str(Path(lanes_root).resolve()).encode()).hexdigest()[:16]
    return Path(vault_dir) / "lanes" / f"start-{key}.pid"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _lock_holder(path: Path) -> str:
    for _ in range(50):
        try:
            raw = path.read_text().strip()
        except FileNotFoundError:
            time.sleep(0.001)
            continue
        if raw:
            return raw
        time.sleep(0.001)
    return ""


def acquire_start_lock(vault_dir: Path, lanes_root: Path) -> Path | None:
    path = start_lock_path(vault_dir, lanes_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = f"{os.getpid()}\n".encode()
    replaced = False
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if replaced:
                return None
            raw = _lock_holder(path)
            if raw.isdigit() and _pid_alive(int(raw)):
                return path
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            tmp.write_bytes(payload)
            os.replace(tmp, path)
            replaced = True
            continue
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        return None
    return None if replaced else path


def make_observer(forge_bin, run):
    return forge_obs.from_forge(forge_bin, "ai-agents-compendium", run)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="lanes")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("start", "check-gates"):
        p = sub.add_parser(name)
        p.add_argument("--tasks-dir")
        p.add_argument("--vault", default=None)
        p.add_argument("--lanes-root")
        p.add_argument("--nvm-bin", default=None)
        p.add_argument("--forge-bin", default=None)
    sub.add_parser("stop").add_argument("--vault", default=None)
    sub.add_parser("status").add_argument("--vault", default=None)

    args = parser.parse_args(argv)
    vault = Path(args.vault).expanduser() if args.vault else _default_vault()
    if vault is None:
        print("error: --vault or COMPENDIUM_VAULT required", file=sys.stderr)
        return 2

    if args.command == "stop":
        flag_dir = vault / "lanes"
        flag_dir.mkdir(parents=True, exist_ok=True)
        (flag_dir / STOP_FLAG).write_text("")
        return 0

    if args.command == "status":
        status = vault / "lanes" / STATUS_FILE
        print(status.read_text() if status.exists() else "no driver state")
        return 0

    tasks_dir = (
        Path(args.tasks_dir).expanduser() if args.tasks_dir else vault / "tasks"
    )
    lanes_root = (
        Path(args.lanes_root).expanduser()
        if args.lanes_root
        else Path.home() / "projects"
    )

    if args.command == "start":
        holder = acquire_start_lock(vault, lanes_root)
        if holder is not None:
            print(
                f"refusing to start: another lanes driver (pid "
                f"{holder.read_text().strip()}) holds {holder}",
                file=sys.stderr,
            )
            return 1
        stale_flag = vault / "lanes" / STOP_FLAG
        if stale_flag.exists():
            stale_flag.unlink()

    observer = None
    if args.command == "start":
        forge_bin = args.forge_bin or os.environ.get("FORGE_BIN") or str(Path.home() / ".claude/skills/forge/bin")
        run = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        observer = make_observer(forge_bin, run)
    driver = LaneDriver(
        tasks_dir=tasks_dir,
        vault_dir=vault,
        lanes_root=lanes_root,
        runner=SubprocessRunner(),
        clock=RealClock(),
        nvm_bin=args.nvm_bin or discover_nvm_bin(),
        observer=observer,
    )

    if args.command == "check-gates":
        for task_id in driver.check_gates():
            print(f"reopened: {task_id}")
        return 0

    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    driver.start_observing()
    reason = "error"
    try:
        while True:
            driver.tick()
            if driver.stopped and not driver.lanes:
                reason = "drained"
                return 0
            driver.clock.sleep(30)
    except KeyboardInterrupt:
        reason = "stopped"
        raise
    finally:
        driver.finish(reason)


if __name__ == "__main__":
    raise SystemExit(main())
