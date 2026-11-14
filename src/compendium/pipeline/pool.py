"""Worker pool (spec 4.3): per-route concurrency limits, token buckets, quota
backoff, and the tools-off refusal rule."""

from __future__ import annotations

import os
import tempfile
import threading
import tomllib
from dataclasses import dataclass
from pathlib import Path

from compendium.routes import Route, _extract_json_object, route_env

DEFAULTS = {
    "max_concurrency": 2,
    "tokens_per_second": 0.25,
    "bucket_capacity": 1,
    "timeout_s": 600.0,
    "quota_pause_default_s": 900.0,
}

DEFAULT_WORKERS = 16


@dataclass(frozen=True)
class RouteLimit:
    max_concurrency: int
    tokens_per_second: float
    bucket_capacity: int
    timeout_s: float


@dataclass(frozen=True)
class PoolConfig:
    worker_routes: list[str]
    workers: int
    defaults: RouteLimit
    per_route: dict[str, RouteLimit]
    escalation_route: str
    escalation_job_type: str
    quota_pause_default_s: float

    def limit_for(self, name: str) -> RouteLimit:
        return self.per_route.get(name, self.defaults)


def load_pool_config(path) -> PoolConfig:
    raw = tomllib.loads(Path(path).read_text())
    default_limit = _limit(raw.get("defaults", {}))
    per_route = {
        name: _limit(table) for name, table in raw.get("route", {}).items()
    }
    escalation = raw.get("escalation", {})
    return PoolConfig(
        worker_routes=list(raw["worker_routes"]),
        workers=int(raw.get("pool", {}).get("workers", DEFAULT_WORKERS)),
        defaults=default_limit,
        per_route=per_route,
        escalation_route=escalation.get("route", "opus"),
        escalation_job_type=escalation.get("job_type", "escalation"),
        quota_pause_default_s=float(
            raw.get("defaults", {}).get("quota_pause_default_s", 900.0)
        ),
    )


def _limit(table: dict) -> RouteLimit:
    values = {**DEFAULTS, **table}
    return RouteLimit(
        max_concurrency=int(values["max_concurrency"]),
        tokens_per_second=float(values["tokens_per_second"]),
        bucket_capacity=int(values["bucket_capacity"]),
        timeout_s=float(values["timeout_s"]),
    )


class TokenBucket:
    """GCRA: each call is granted a start slot; successive slots are spaced by 1/rate."""

    def __init__(self, rate: float, capacity: int, clock):
        self.rate = float(rate)
        self.capacity = int(capacity)
        self.clock = clock
        self._tat = None
        self._lock = threading.Lock()

    def reserve(self) -> tuple[float, float]:
        """Returns (slot_time, wait_seconds); slot times are never earlier than now."""
        with self._lock:
            now = self.clock.now()
            interval = 1.0 / self.rate if self.rate > 0 else 0.0
            if self._tat is None:
                self._tat = now
            allowed_at = self._tat - (self.capacity - 1) * interval
            wait = max(0.0, allowed_at - now)
            self._tat = max(now, self._tat) + interval
            return now + wait, wait


class RouteState:
    def __init__(self, name: str, limit: RouteLimit, clock):
        self.name = name
        self.limit = limit
        self.clock = clock
        self.bucket = TokenBucket(limit.tokens_per_second, limit.bucket_capacity, clock)
        self.slots = threading.BoundedSemaphore(limit.max_concurrency)
        self.in_flight = 0
        self.paused_until = 0.0

    def has_slot(self) -> bool:
        return self.in_flight < self.limit.max_concurrency

    def take_slot(self, timeout: float = 0.0) -> bool:
        if not self.slots.acquire(blocking=timeout > 0, timeout=timeout or None):
            return False
        self.in_flight += 1
        return True

    def give_slot(self) -> None:
        self.in_flight -= 1
        self.slots.release()

    def paused(self) -> bool:
        return self.clock.now() < self.paused_until

    def pause(self, until: float) -> None:
        self.paused_until = max(self.paused_until, until)


@dataclass
class CallOutcome:
    kind: str  # "reply" | "invalid" | "quota" | "call_failed"
    output: dict | None = None
    errors: tuple[str, ...] = ()
    text: str = ""


class Pool:
    def __init__(self, routes: dict[str, Route], config: PoolConfig, runner, clock, store=None):
        self.routes = routes
        self.config = config
        self.runner = runner
        self.clock = clock
        self.store = store
        self.parent_env = os.environ
        self.states = {
            name: RouteState(name, config.limit_for(name), clock)
            for name in [*config.worker_routes, config.escalation_route]
        }
        if store is not None:
            for name, state in self.states.items():
                state.pause(store.route_pause(name))
        self.refusals: dict[str, str] = {}
        for name in config.worker_routes:
            reason = self._refusal_reason(routes.get(name))
            if reason:
                self.refusals[name] = reason

    def _refusal_reason(self, route: Route | None) -> str | None:
        if route is None:
            return "route missing from routes config"
        if not route.available:
            return "route marked unavailable"
        if not route.tools_off and not route.sandbox:
            return "tools on and no sandbox set"
        return None

    def eligible(self, exclude: set[str] | None = None) -> list[str]:
        skipped = exclude or set()
        return [
            name
            for name in self.config.worker_routes
            if name not in skipped
            and name not in self.refusals
            and not self.states[name].paused()
            and self.states[name].has_slot()
        ]

    def reserve_slot(self, name: str, timeout: float = 0.0) -> bool:
        return self.states[name].take_slot(timeout)

    def release_slot(self, name: str) -> None:
        self.states[name].give_slot()

    def note_quota(self, name: str, until: float) -> None:
        self.states[name].pause(until)
        if self.store is not None:
            self.store.set_route_pause(name, until)

    def call_route(self, name: str, prompt: str) -> CallOutcome:
        route = self.routes[name]
        state = self.states[name]
        _, wait = state.bucket.reserve()
        if wait > 0:
            self.clock.sleep(wait)
        child_env = route_env(route, self.parent_env)
        argv = list(route.argv)
        stdin_text = None
        prompt_file = None
        if route.stdin_prompt:
            stdin_text = prompt
        else:
            fd, prompt_path = tempfile.mkstemp(suffix=".prompt")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(prompt)
            prompt_file = prompt_path
            if route.prompt_file_flag:
                argv.extend([route.prompt_file_flag, prompt_path])
            else:
                argv.append(prompt_path)
        try:
            result = self.runner.run(
                argv, Path.cwd(), child_env, state.limit.timeout_s, stdin_text
            )
        finally:
            if prompt_file is not None:
                os.unlink(prompt_file)
        combined = result.stdout + "\n" + result.stderr
        if route.quota_re.search(combined):
            return CallOutcome(kind="quota", text=combined)
        parsed = _extract_json_object(result.stdout)
        if parsed is None:
            return CallOutcome(kind="invalid", errors=("no JSON object in route reply",), text=combined)
        return CallOutcome(kind="reply", output=parsed)
