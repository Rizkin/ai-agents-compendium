# ADR 0002: Crash recovery by run-owner lease

Date: 2026-11-14. Task: C-13 (pipeline runner), fix round 1, findings 3 and 4.

## Decision

A runner that starts work for a stage registers a **run owner id** and
heartbeats it in a `runs` table. Every claimed job row is stamped with that
owner. On start, a runner requeues only the rows of its own stage whose
non-terminal state (`running`, `retry`, `escalated`) belongs to an owner that
is provably gone: its process is dead, its heartbeat is older than the lease
(1800 s, which also covers pid reuse), or it released its lease on a clean
exit. A row with no owner at all is always recoverable.

## Alternatives considered

- **Global recovery, as first built**: on start, requeue every non-terminal
  row, all stages. Rejected: a second runner resets a live runner's claimed
  jobs, so two runners run the same job and answers are written twice.
- **Lock the whole queue per stage**: one runner per stage, second start
  refuses. Rejected: the lane driver restarts the runner whenever pipeline
  code changes on main; a hard lock turns every deploy into a manual drain.
- **File locks on the sqlite file**: same trade-off as the hard lock, and
  stale lock files after a kill add a second failure mode.

## Why this shape

Pid liveness makes a killed process recoverable immediately instead of after
a lease timeout, which keeps kill-resume tests and lane restarts fast. The
heartbeat covers two cases pid liveness cannot: two runners inside one
process, and pid reuse by an unrelated process. Stage scoping keeps one
stage's recovery from rewriting another stage's rows.

## Consequences

- `jobs.sqlite` gains an `owner` column and a `runs` table; both are data
  folder state, never in git.
- A runner whose whole process dies mid-call is recovered by the next start.
- A runner that hangs without dying keeps its lease up to 1800 s; the lane
  driver's restart is the backstop beyond that.
