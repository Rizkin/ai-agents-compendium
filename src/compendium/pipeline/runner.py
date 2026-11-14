"""Runner (spec 4.3): the dispatch loop, the stop signal, the status note and the
gate writer."""

from __future__ import annotations

import json
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from pathlib import Path

from compendium.config import gate_path
from compendium.lanes import parse_reset_time
from compendium.pipeline.escalation import (
    MAX_REPROMPTS,
    AcceptFixed,
    RePrompt,
    escalation_prompt,
    parse_decision,
)
from compendium.pipeline.validate import validate

POLL_INTERVAL_S = 0.05
PAUSE_WAIT_SLICE_S = 30.0
DEFAULT_STATUS_INTERVAL_S = 300.0
STATUS_WAKE_S = 0.25
ESCALATION_SLOT_WAIT_SLICE_S = 1.0
ESCALATION_SLOT_REAL_POLL_S = 0.05


class Runner:
    def __init__(
        self,
        store,
        pool,
        clock,
        stage: str,
        sample_only: bool = False,
        stop_path: Path | None = None,
        status_path: Path | None = None,
        status_interval_s: float = DEFAULT_STATUS_INTERVAL_S,
    ):
        self.store = store
        self.pool = pool
        self.clock = clock
        self.stage = stage
        self.sample_only = sample_only
        self.stop_path = stop_path
        self.status_path = status_path
        self.status_interval_s = status_interval_s
        self.last_status_write: float | None = None
        self.stopped = False
        self.blocked: str | None = None
        self.run_id = uuid.uuid4().hex

    def run(self) -> dict:
        self.store.register_run(self.run_id, self.stage)
        self.store.recover_unfinished(self.stage)
        executor = ThreadPoolExecutor(max_workers=self.pool.config.workers)
        futures = []
        try:
            while True:
                self.store.heartbeat_run(self.run_id)
                if self._stop_requested():
                    self.stopped = True
                    break
                eligible = self.pool.eligible()
                if not eligible:
                    if futures:
                        self._wait_for_work(futures)
                        continue
                    if not self.store.has_queued(self.stage, self.sample_only):
                        break
                    if self._no_route_possible():
                        self.blocked = (
                            "no eligible route can run any queued job: "
                            + "; ".join(
                                f"{name}: {reason}"
                                for name, reason in self.pool.refusals.items()
                            )
                        )
                        break
                    self._wait_for_a_route()
                    self._write_status_if_due()
                    continue
                route = eligible[0]
                if not self.pool.reserve_slot(route):
                    self._write_status_if_due()
                    continue
                job = self.store.claim_next(
                    self.stage, self.sample_only, owner=self.run_id
                )
                if job is None:
                    self.pool.release_slot(route)
                    if futures:
                        self._wait_for_work(futures)
                        continue
                    break
                futures.append(executor.submit(self._worker, job, route))
                self._reap(futures)
                self._write_status_if_due()
            while futures:
                self.store.heartbeat_run(self.run_id)
                done_now = [f for f in futures if f.done()]
                if done_now:
                    for future in done_now:
                        future.result()
                        futures.remove(future)
                else:
                    wait(futures, return_when=FIRST_COMPLETED,
                         timeout=STATUS_WAKE_S)
        finally:
            executor.shutdown()
            self.store.release_run(self.run_id)
        if not self.stopped:
            self._write_gate()
        self._write_status_if_due(force=True)
        return {"stopped": self.stopped, "blocked": self.blocked, "stage": self.stage}

    def _no_route_possible(self) -> bool:
        worker_routes = self.pool.config.worker_routes
        if not worker_routes:
            return False
        return all(name in self.pool.refusals for name in worker_routes)

    def _stop_requested(self) -> bool:
        return self.stop_path is not None and self.stop_path.exists()

    def _wait_for_a_route(self) -> None:
        ends = [
            state.paused_until
            for state in self.pool.states.values()
            if state.paused()
        ]
        target = min(ends) if ends else self.clock.now() + POLL_INTERVAL_S
        while self.clock.now() < target and not self._stop_requested():
            step = min(PAUSE_WAIT_SLICE_S, target - self.clock.now())
            if self.status_path is not None and self.last_status_write is not None:
                due = self.last_status_write + self.status_interval_s - self.clock.now()
                step = min(step, max(0.0, due))
            if step > 0:
                self.clock.sleep(step)
            self._write_status_if_due()

    def _reap(self, futures) -> None:
        for future in [f for f in futures if f.done()]:
            future.result()
            futures.remove(future)

    def _wait_for_work(self, futures) -> None:
        wait(futures, return_when=FIRST_COMPLETED, timeout=STATUS_WAKE_S)
        self._reap(futures)
        self._write_status_if_due()

    def _worker(self, job, route_name: str) -> None:
        errors = ()
        try:
            outcome = self.pool.call_route(route_name, job.prompt)
            if outcome.kind == "quota":
                self._apply_quota_backoff(route_name, outcome.text, job)
                return
            if outcome.kind == "reply":
                errors = validate(job.job_type, outcome.output)
                if not errors:
                    self.store.finish(job.key, route_name, outcome.output)
                    return
            self._handle_failure(job, route_name, errors or outcome.errors)
        finally:
            self.pool.release_slot(route_name)

    def _apply_quota_backoff(self, route_name, reply_text, job) -> None:
        until = parse_reset_time(reply_text, self.clock.now())
        if until is None:
            until = self.clock.now() + self.pool.config.quota_pause_default_s
        self.pool.note_quota(route_name, until)
        self.store.requeue(job.key)

    def _handle_failure(self, job, route_name, errors) -> None:
        self.store.record_failure(job.key, route_name, errors)
        if job.attempts >= 1:
            self._escalate(job, errors)
            return
        alternates = self.pool.eligible(exclude={route_name})
        alt = None
        for candidate in alternates:
            if self.pool.reserve_slot(candidate):
                alt = candidate
                break
        if alt is None:
            self.store.record_skip(job.key, "alternate route skipped: none eligible")
            self._escalate(job, errors)
            return
        try:
            outcome = self.pool.call_route(alt, job.prompt)
            if outcome.kind == "quota":
                self._apply_quota_backoff(alt, outcome.text, job)
                return
            if outcome.kind == "reply":
                alt_errors = validate(job.job_type, outcome.output)
                if not alt_errors:
                    self.store.finish(job.key, alt, outcome.output)
                    return
                errors = alt_errors
            else:
                errors = outcome.errors
            self.store.record_failure(job.key, alt, errors)
            self._escalate(job, errors)
        finally:
            self.pool.release_slot(alt)

    def _escalate(self, job, errors) -> None:
        self.store.mark_escalated(job.key)
        route_name = self.pool.config.escalation_route
        route = self.pool.routes.get(route_name)
        refusal = self.pool._refusal_reason(route)
        if refusal:
            self.store.mark_unresolved(
                job.key, f"escalation route unavailable: {refusal}"
            )
            return
        state = self.pool.states[route_name]
        if not self._reserve_escalation_slot(route_name, state):
            self.store.mark_unresolved(
                job.key,
                f"escalation route at capacity for {state.limit.timeout_s:.0f}s",
            )
            return
        try:
            outcome = self.pool.call_route(
                route_name, escalation_prompt(job, errors)
            )
            if outcome.kind == "quota":
                self._apply_quota_backoff(route_name, outcome.text, job)
                return
            if outcome.kind != "reply":
                self.store.mark_unresolved(
                    job.key, f"escalation call failed: {'; '.join(outcome.errors)}"
                )
                return
            decision = parse_decision(outcome.output)
            if decision is None:
                self.store.mark_unresolved(
                    job.key, "escalation decision failed schema validation"
                )
                return
            self._apply_decision(job, route_name, decision)
        finally:
            self.pool.release_slot(route_name)

    def _reserve_escalation_slot(self, route_name, state) -> bool:
        deadline = self.clock.now() + state.limit.timeout_s
        while True:
            if state.paused():
                self.clock.sleep(max(0.0, state.paused_until - self.clock.now()))
                deadline = self.clock.now() + state.limit.timeout_s
                continue
            if self.pool.reserve_slot(route_name, timeout=ESCALATION_SLOT_REAL_POLL_S):
                return True
            now = self.clock.now()
            if now >= deadline:
                return False
            self.clock.sleep(min(ESCALATION_SLOT_WAIT_SLICE_S, deadline - now))

    def _apply_decision(self, job, route_name, decision) -> None:
        if isinstance(decision, AcceptFixed):
            errors = validate(job.job_type, decision.fixed_output)
            if errors:
                self.store.mark_unresolved(
                    job.key,
                    f"accept-fixed output failed validation: {'; '.join(errors)}",
                )
            else:
                self.store.finish(job.key, route_name, decision.fixed_output)
        elif isinstance(decision, RePrompt):
            if job.reprompts >= MAX_REPROMPTS:
                self.store.mark_unresolved(job.key, "re-prompt budget spent")
            else:
                self.store.reprompt(job.key, f"{job.prompt}\n{decision.change}")
        else:
            self.store.mark_unresolved(job.key, decision.reason)

    def _write_status_if_due(self, force: bool = False) -> None:
        if self.status_path is None:
            return
        now = self.clock.now()
        if (
            not force
            and self.last_status_write is not None
            and now - self.last_status_write < self.status_interval_s
        ):
            return
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        self.status_path.write_text(status_text(self.store), encoding="utf-8")
        self.last_status_write = now

    def _write_gate(self) -> None:
        counts = self.store.counts(self.stage)
        passed = counts["total"] > 0 and counts["done"] == counts["total"]
        payload = {
            "task_id": self.stage,
            "status": "PASS" if passed else "FAIL",
            "counts": {key: value for key, value in counts.items() if value},
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        path = gate_path(self.stage)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")


def status_text(store) -> str:
    lines = []
    for stage in store.stages():
        counts = store.counts(stage)
        eta = store.eta_seconds(stage)
        eta_part = f", eta {eta:.0f}s" if eta is not None else ""
        lines.append(
            f"{stage}: done {counts['done']}/{counts['total']}"
            f", queued {counts['queued']}, retry {counts['retry']}"
            f", escalated {counts['escalated']}, unresolved {counts['unresolved']}"
            f"{eta_part}"
        )
    pauses = store.active_pauses()
    if pauses:
        lines.append("quota pauses: " + ", ".join(pauses))
    return "\n".join(lines) + "\n"
