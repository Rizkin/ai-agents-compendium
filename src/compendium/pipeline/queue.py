"""Job queue (spec 4.3): SQLite store at COMPENDIUM_DATA/jobs.sqlite, job keys,
one state field per job, crash recovery."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from dataclasses import dataclass

STATES = ("queued", "running", "done", "retry", "escalated", "unresolved")

LEASE_S = 1800.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  key TEXT PRIMARY KEY,
  stage TEXT NOT NULL,
  job_type TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  inputs TEXT NOT NULL,
  prompt TEXT NOT NULL,
  sample INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'queued',
  owner TEXT,
  route TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  escalations INTEGER NOT NULL DEFAULT 0,
  reprompts INTEGER NOT NULL DEFAULT 0,
  errors TEXT NOT NULL DEFAULT '',
  output TEXT,
  created_at REAL NOT NULL,
  started_at REAL,
  finished_at REAL
);
CREATE TABLE IF NOT EXISTS route_state (
  name TEXT PRIMARY KEY,
  paused_until REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  stage TEXT NOT NULL,
  heartbeat REAL NOT NULL,
  pid INTEGER NOT NULL
);
"""


def stable_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def job_key(job_type: str, prompt_version: str, inputs) -> str:
    payload = f"{job_type}\x1f{prompt_version}\x1f{stable_json(inputs)}"
    return hashlib.sha256(payload.encode()).hexdigest()


def _pid_alive(pid) -> bool:
    if pid is None:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@dataclass
class Job:
    key: str
    stage: str
    job_type: str
    prompt_version: str
    prompt: str
    attempts: int
    reprompts: int


_JOB_COLUMNS = (
    "key, stage, job_type, prompt_version, prompt, attempts, reprompts, sample, state"
)


def _row_to_job(row) -> Job:
    return Job(
        key=row[0],
        stage=row[1],
        job_type=row[2],
        prompt_version=row[3],
        prompt=row[4],
        attempts=row[5],
        reprompts=row[6],
    )


class JobStore:
    def __init__(self, path, clock):
        self.clock = clock
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(jobs)")}
        if "owner" not in columns:
            self._conn.execute("ALTER TABLE jobs ADD COLUMN owner TEXT")
        self._conn.commit()

    def enqueue(self, stage, job_type, prompt_version, prompt, inputs, sample=False) -> str:
        key = job_key(job_type, prompt_version, inputs)
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO jobs "
                "(key, stage, job_type, prompt_version, inputs, prompt, sample, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    key,
                    stage,
                    job_type,
                    prompt_version,
                    stable_json(inputs),
                    prompt,
                    int(sample),
                    self.clock.now(),
                ),
            )
            self._conn.commit()
        return key

    def register_run(self, run_id: str, stage: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO runs (run_id, stage, heartbeat, pid) "
                "VALUES (?, ?, ?, ?)",
                (run_id, stage, self.clock.now(), os.getpid()),
            )
            self._conn.commit()

    def heartbeat_run(self, run_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE runs SET heartbeat = ? WHERE run_id = ?",
                (self.clock.now(), run_id),
            )
            self._conn.commit()

    def release_run(self, run_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE runs SET heartbeat = 0 WHERE run_id = ?", (run_id,)
            )
            self._conn.commit()

    def recover_unfinished(self, stage: str, lease_s: float = LEASE_S) -> int:
        now = self.clock.now()
        cutoff = now - lease_s
        with self._lock:
            owners = [
                row[0]
                for row in self._conn.execute(
                    "SELECT DISTINCT owner FROM jobs "
                    "WHERE stage = ? AND state IN ('running', 'retry', 'escalated') "
                    "AND owner IS NOT NULL",
                    (stage,),
                ).fetchall()
            ]
            dead = []
            for owner in owners:
                row = self._conn.execute(
                    "SELECT pid, heartbeat FROM runs WHERE run_id = ?", (owner,)
                ).fetchone()
                if row is None:
                    dead.append(owner)
                    continue
                pid, heartbeat = row
                if heartbeat < cutoff or not _pid_alive(pid):
                    dead.append(owner)
            query = (
                "UPDATE jobs SET state = 'queued', owner = NULL "
                "WHERE stage = ? AND state IN ('running', 'retry', 'escalated') "
                "AND (owner IS NULL"
            )
            params = [stage]
            if dead:
                query += " OR owner IN ({})".format(",".join("?" * len(dead)))
                params += dead
            changed = self._conn.execute(query + ")", params).rowcount
            self._conn.commit()
            return changed

    def claim_next(self, stage: str, sample_only: bool = False, owner=None) -> Job | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_JOB_COLUMNS} FROM jobs "
                "WHERE stage = ? AND state = 'queued' AND (? = 0 OR sample = 1) "
                "ORDER BY created_at, rowid LIMIT 1",
                (stage, int(sample_only)),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE jobs SET state = 'running', started_at = ?, owner = ? "
                "WHERE key = ?",
                (self.clock.now(), owner, row[0]),
            )
            self._conn.commit()
            return _row_to_job(row)

    def finish(self, key: str, route: str, output: dict) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET state = 'done', route = ?, output = ?, finished_at = ? "
                "WHERE key = ?",
                (route, stable_json(output), self.clock.now(), key),
            )
            self._conn.commit()

    def has_queued(self, stage: str, sample_only: bool = False) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM jobs WHERE stage = ? AND state = 'queued' "
                "AND (? = 0 OR sample = 1) LIMIT 1",
                (stage, int(sample_only)),
            ).fetchone()
            return row is not None

    def output(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT output FROM jobs WHERE key = ?", (key,)
            ).fetchone()
            return None if row is None else row[0]

    def job_route(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT route FROM jobs WHERE key = ?", (key,)
            ).fetchone()
            return None if row is None else row[0]

    def attempts(self, key: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT attempts FROM jobs WHERE key = ?", (key,)
            ).fetchone()
            return 0 if row is None else row[0]

    def route_pause(self, name: str) -> float:
        with self._lock:
            row = self._conn.execute(
                "SELECT paused_until FROM route_state WHERE name = ?", (name,)
            ).fetchone()
            return 0.0 if row is None else row[0]

    def requeue(self, key: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET state = 'queued' WHERE key = ?", (key,)
            )
            self._conn.commit()

    def reprompt(self, key: str, new_prompt: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET state = 'queued', prompt = ?, attempts = 0, "
                "reprompts = reprompts + 1 WHERE key = ?",
                (new_prompt, key),
            )
            self._conn.commit()

    def mark_escalated(self, key: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET state = 'escalated', escalations = escalations + 1 "
                "WHERE key = ?",
                (key,),
            )
            self._conn.commit()

    def mark_unresolved(self, key: str, reason: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET state = 'unresolved', errors = ? WHERE key = ?",
                (reason, key),
            )
            self._conn.commit()

    def record_skip(self, key: str, note: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET errors = CASE WHEN errors = '' THEN ? "
                "ELSE errors || '; ' || ? END WHERE key = ?",
                (note, note, key),
            )
            self._conn.commit()

    def job_field(self, key: str, column: str):
        if column not in {
            "state", "prompt", "errors", "attempts", "reprompts", "escalations",
        }:
            raise ValueError(f"no such column: {column}")
        with self._lock:
            row = self._conn.execute(
                f"SELECT {column} FROM jobs WHERE key = ?", (key,)
            ).fetchone()
            return None if row is None else row[0]

    def state(self, key: str):
        return self.job_field(key, "state")

    def prompt(self, key: str):
        return self.job_field(key, "prompt")

    def errors(self, key: str):
        return self.job_field(key, "errors")

    def reprompts(self, key: str) -> int:
        return self.job_field(key, "reprompts") or 0

    def record_failure(self, key: str, route: str, errors) -> None:
        message = "; ".join(errors)
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET state = 'retry', route = ?, "
                "attempts = attempts + 1, errors = ? WHERE key = ?",
                (route, message, key),
            )
            self._conn.commit()

    def counts(self, stage: str | None = None) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT state, COUNT(*) FROM jobs WHERE ? IS NULL OR stage = ? "
                "GROUP BY state",
                (stage, stage),
            ).fetchall()
        counted = {state: 0 for state in STATES}
        for state, n in rows:
            counted[state] = n
        counted["total"] = sum(counted[state] for state in STATES)
        return counted

    def stages(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT stage FROM jobs ORDER BY stage"
            ).fetchall()
        return [row[0] for row in rows]

    def eta_seconds(self, stage: str) -> float | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT AVG(finished_at - started_at) FROM jobs "
                "WHERE stage = ? AND state = 'done' AND started_at IS NOT NULL",
                (stage,),
            ).fetchone()
            remaining = self._conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE stage = ? AND state != 'done' "
                "AND state != 'unresolved'",
                (stage,),
            ).fetchone()[0]
        if row[0] is None:
            return None
        return row[0] * remaining

    def active_pauses(self) -> list[str]:
        now = self.clock.now()
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, paused_until FROM route_state WHERE paused_until > ?",
                (now,),
            ).fetchall()
        return [f"{name} until {until:.0f}" for name, until in rows]

    def set_route_pause(self, name: str, until: float) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO route_state (name, paused_until) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET paused_until = excluded.paused_until",
                (name, until),
            )
            self._conn.commit()
