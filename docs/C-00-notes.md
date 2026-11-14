# C-00 bootstrap notes

## Glossary

- **lane**: one git clone checkout of the repo; a build Task runs in exactly one lane, never two sessions in one checkout. Up to 5 lanes; once a usage limit is hit the cap drops to 3 and stays at 3 until the driver restarts.
- **ready-set**: the Tasks whose note says `status: todo`, whose `blocked_by` ids are all `done`, and — for each blocker that produces a gate file — whose blocker's gate file reports `PASS`.
- **gate file**: the JSON file `<COMPENDIUM_DATA>/gates/<task-id>.json` that a Task with a non-empty `data_gate` writes when its stage finishes; its `status` field (PASS/FAIL) gates the readiness of Tasks blocked on it, and a later FAIL on a done Task re-blocks it with counts and escalates.
- **V0**: the first end-to-end bootstrap milestone of the compendium build (spec sections 1-12); C-00 exists to make V0's lane machinery runnable headless.
- **escalation**: when a lane fails, times out, or hits a gate FAIL, the driver asks Opus with the task note and evidence; the one-word reply (retry, re-tier, split, re-spec, park) is applied to the note and written to `escalations/<task>.md`. `retry`/`re-tier` return the Task to `todo`; `split`, `re-spec`, `park` and an unparseable reply hard-block it (`status: blocked`, `needs_user: true`, `blocked_reason: "HARD: ..."`). The old `parked` status is gone — park no longer sets a separate status.

## ADR: injectable runner, env allowlist, push-time leakscan

**Status:** accepted (2026-11-14)

**Context.** Lane launches shell out to `claude -p`; tests must not spawn real sessions or inherit a parent environment that holds provider keys, and nothing must leak book/web/generated text into git.

**Decision.**

1. *Injectable runner.* `LaneDriver` takes a `runner` and `clock` object; production passes `SubprocessRunner`/`RealClock`, tests pass `FakeRunner`/`FakeClock`. All launches (lanes and Opus escalations) go through the same seam.
2. *Env allowlist.* `child_env()` builds the child environment from an allowlist (PATH with the nvm bin prepended, HOME, TERM, LANG, USER, `XDG_*`, git identity vars, COMPENDIUM_DATA) instead of copying `os.environ`, then strips `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, any `ANTHROPIC_*`/`ZAI_*` var and anything matching `*_KEY`/`*_TOKEN`/`*_SECRET`. Belt and braces: the allowlist already excludes unknown vars; the strip guards against future allowlist growth.
3. *Push-time leakscan.* `compendium.leakscan` (wrapper `tools/leakscan`) scans staged content for banned text before any push; `tools/lanes` wraps the driver for headless runs. Both call `main()` via `uv run`.

**Consequences.** Child processes see only the variables needed to run git/python; a planted secret in the parent env cannot reach a lane. Tests assert absence by key name and a fake sentinel value, never by printing environment content.

## ADR: object-based push scan with a data-root blob allowlist

**Status:** accepted (2026-11-14; supersedes the per-commit range walk)

**Context.** The per-commit `base..head` walk failed review twice: it had to resolve a base (origin/HEAD fallback, merge-base, empty-tree hack) and a wrong base silently under- or over-scanned the pushed objects.

**Decision.** The hook no longer resolves a base. For each pushed ref it enumerates exactly the objects the remote lacks — `git rev-list --objects <local_sha> --not --remotes=<remote>` (remote name from the hook's argv[1]) — and applies the path/hash/shingle/secret rules to each blob. Ancestor reachability keeps add-then-remove and merge-conflict-resolution leaks in range; anything already on the remote is excluded, so pushed history is never rescanned. `leakscan check --base --head` maps to the same enumeration with `--not base`. Blob sha256 allowlisting lives only in `<COMPENDIUM_DATA>/leakscan/allow-hashes.json` (outside git, hashes only, never content); a repo-local `leakscan-allow.json` is ignored and has been removed from the repo. No hash is ever added by hand in git.

**Consequences.** No base resolution to get wrong; already-pushed objects are never rescanned. `check --base main --head HEAD` on this repo flags the historical synthetic-fixture blob (an old committed test fixture matching the secret patterns) until its hash is copied into the data-root allowlist; that copy happens outside git.

## ADR: Task id from filename prefix; frontmatter lists and quotes

**Status:** accepted (2026-11-14)

**Context.** The first parser assumed a simplified note shape (`id:` field present, bare comma `blocked_by`). Real vault Task notes have no `id:` field, bracket lists (`blocked_by: [C-00, C-01]`), quoted wikilink values (`story: "[[...]]"`) and quoted or empty `data_gate`.

**Decision.** The Task id is the filename prefix matching `^[A-Za-z]+-\d+[a-z]?(?=-|$)` — one optional lowercase suffix letter only when followed by `-` or the end of the stem — (`C-00-bootstrap.md` → `C-00`, `C-00c-lane-exit-safety-net.md` → `C-00c`); an explicit `id:` field still wins. Launch commands, escalation files and status lines use this short id. `blocked_by` strips one surrounding `[` `]` and splits on commas; `[]` parses as empty. `data_gate` is unquoted; empty or missing means no gate. A non-empty `data_gate` is only a marker that this Task produces a gate file — it writes `<COMPENDIUM_DATA>/gates/<task-id>.json` when its stage finishes — and the value is never parsed as a path, so a `COMPENDIUM_DATA` override relocates every gate lookup. A todo Task is ready when every `blocked_by` Task is `done` and, for each blocker with a non-empty `data_gate`, that blocker's canonical gate file reports PASS; a missing or unreadable gate file reads as FAIL, and a Task's own gate is never its own precondition. `check_gates` reopens a done Task whose canonical gate file reports FAIL (counts attached, escalation), and its dependents are then not ready. The driver only reads Task status: `/forge next` (the lane command) owns the `doing`/`done` writes, and the driver mutates status only for escalation outcomes (retry/re-tier → `todo`; split/re-spec/park and an unparseable reply → `blocked` with `needs_user: true` and a `blocked_reason` of `"HARD: Opus decided <word>"`; gate FAIL → `blocked`, then escalated). A lane that exits rc 0 while the note still reads `todo` is added to an in-memory per-run set, shown in `_status.md` as `<id>: exited without status change`, and is not relaunched in that run — a fresh driver run relaunches it. A usage-limit hit is not escalated: the lane exits nonzero with the note still at `doing`, the driver pauses new launches until the parsed reset time and caps lanes at 3, and the Task is NOT relaunched after the reset — `ready_tasks` accepts only `todo`, so the note stays at `doing` until a person resets it by hand. Any other nonzero exit or timeout still escalates. Wikilink values are opaque text the field parser never looks inside, so they cannot break frontmatter parsing. `_update_note` edits the `status`/`tier`/`escalations`/`needs_user`/`blocked_reason` lines in place and appends the counts line to the body; when `escalations`, `needs_user` or `blocked_reason` is set but its key is missing from the frontmatter, the key is inserted just before the closing `---`. Every other frontmatter line stays byte-identical (round-trip test).

**Consequences.** Fixtures in `tests/conftest.py` keep the simplified shape for existing behavior tests; `tests/test_lanes_real_format.py` pins the real shape with a synthetic copy. Notes whose filename lacks the prefix fall back to the full stem.

## ADR: one Opus escalation per Task; only hard errors wait for the user

**Status:** accepted (2026-11-14)

**Decision.** Each Task note carries `escalations:` in its frontmatter (absent = 0, non-digit = 0). A lane failure, timeout or gate FAIL escalates to Opus at most once per Task: the driver reads the counter before calling, and at budget it hard-blocks instead (`status: blocked`, `blocked_reason: "HARD: failed again after its one Opus decision"`, `needs_user: true`, `escalations/<id>.md` with `hard: true`). After a call the counter is incremented; `retry`/`re-tier` relaunch (status `todo`), while `split`/`re-spec`/`park` and an unparseable reply are themselves hard errors with `blocked_reason: "HARD: Opus decided <word>"` — the old `parked` status is gone. Tasks with `needs_user: true` are never launched or re-escalated (`tick`, `_handle_result` and `check_gates` all skip them; independent Tasks keep running), and `_status.md` gains a `## Needs you` section listing each as `- <id>: <blocked_reason>`, omitted when empty.

**Consequences.** The one-decision budget is durable across driver restarts because it lives in the note, not in driver memory; a hard-blocked Task stays put until a human edits the note, and gate FAILs on it are ignored by `check_gates` so nothing loops.

## ADR: lane exit safety net — relaunch a doing Task whose builder died

**Status:** accepted (2026-11-14)

**Context.** Confirmed cause of stalled Tasks: a headless Haiku lane (`claude -p`) starts the Tier 2 builder with `run_in_background`, ends its turn and exits rc 0; the builder child dies with the lane session, so the note stays `doing` and nothing ever resumes it. The rc 0 exit looked like success to the driver, which did nothing.

**Decision.**

1. *Headless instruction at launch.* The lane argv gains `--append-system-prompt` (before the slash-command prompt) telling the lane to never use `run_in_background`, run `bin/build` in the foreground, and not end its turn until the Task is merged or blocked; the existing argv and slash-command string are unchanged.
2. *Long-command headroom in the lane child env only.* `_launch` adds `BASH_DEFAULT_TIMEOUT_MS=3600000` and `BASH_MAX_TIMEOUT_MS=3600000` to the lane env after the secret/prefix stripping; the Opus escalation env does not get them. The variable names are UNVERIFIED — not confirmed against the harness docs.
3. *Safety net on rc 0 + doing.* `_handle_result` re-reads the note: rc 0, not timed out, status `doing`, and no builder process alive → the Task is queued for relaunch. An injectable `builder_alive(task)` decides liveness; the default scans `/proc/*/cmdline` for an argv containing `bin/build` with `--task <id>` or a `--worktree` value containing the id, and any `/proc` OSError reads as not alive. A live builder means the lane was monitoring — do nothing.
4. *Durable cap in the note.* The relaunch count is `lane_relaunches:` in the frontmatter (absent = 0, quoted/padded like `escalations`), written via `_update_note` before the relaunch is queued. At most 2 relaunches; the exit with the count already at 2 hard-blocks (`status: blocked`, `blocked_reason: "HARD: lane keeps exiting mid-Task"`, `needs_user: true`, appended record in `escalations/<id>.md` with `hard: true`).
5. *Relaunches respect the driver's rules.* The pending relaunch list is consumed by `tick` ahead of new ready Tasks, re-reading the note fresh: `needs_user` Tasks are dropped, lane and tier caps and tier refusal apply, and `ready_tasks` still accepts only `todo`. rc 0 + `todo` (stalled), rc ≠ 0 and timeout (Opus budget) paths are unchanged.

**Consequences.** A lane that keeps exiting mid-Task burns at most two rebuilds before a human is paged; the cap survives driver restarts because it lives in the note. The `builder_alive` /proc scan is Linux-only and heuristic — a builder whose argv no longer names `bin/build --task` (e.g. deep inside a grandchild process) reads as dead, costing one extra relaunch.

## ADR: relaunch queue survives a driver restart; consumption re-checks the note

**Status:** accepted (2026-11-14)

**Context.** The pending-relaunch queue is memory-only. A Task whose note carries `lane_relaunches >= 1` but that died before the relaunch ran stayed `doing` forever after any driver restart, and the queue itself could act on stale notes.

**Decision.**

1. *Restart recovery.* Every `tick` re-queues a Task that is `doing` with `lane_relaunches >= 1`, not `needs_user`, in no lane, not already queued, with no builder process alive (per `builder_alive`) — once per driver run, tracked in an in-memory per-run set. Recovery re-queues only; the cap is not re-checked there — the next rc 0 + `doing` exit applies the count-2 hard block as usual.
2. *Fresh note at consumption.* Before a queued relaunch launches, the note is re-read: it is skipped and dropped unless status is still `doing` and `needs_user` is false (someone fixed or resolved the Task while it waited).
3. *Same-tick exclusion.* The ready loop skips Tasks that are in a lane or in the pending-relaunch queue as of after consumption, not the pre-tick snapshot, so a Task relaunched in a tick is never also launched by the ready loop in that tick.
4. *Robust builder matching.* `builder_alive` accepts an injected argv list (tests); the default scans `/proc` as before. An argv counts as a build when any element is `bin/build`, ends with `/bin/build` (covers `./bin/build` and absolute paths), or is `build` directly after a python-interpreter element. The task matches via `--task <id>`, `--task=<id>`, or a `--worktree` value in either form containing the id; every argv element is examined, including the last.

**Consequences.** A restart mid-relaunch costs at most one relaunch (the per-run set and the cap together bound it); a queue entry whose note moved on is silently dropped rather than relaunched over a newer state. Builder detection still misses grandchildren whose argv has shed `bin/build` — same heuristic limit as before, now with more accepted launch shapes.

## Known limitations (follow-up)

- **(a) Leakscan trusts local remote-tracking refs.** The object enumeration excludes everything reachable from `--remotes=<remote>`. If local remote-tracking refs are stale (a push from another machine or checkout updated the remote without a later `git fetch` here, or refs were pruned), a commit that already reached the remote can be missing from the exclusion set — or, worse, a previously pushed secret-bearing commit can be excluded from the scan by a ref that no longer reflects what the remote actually holds. Mitigation: run `git fetch <remote> --prune` before pushing so the exclusion set matches the remote's true state.
- **(b) Renamed already-pushed blobs are skipped entirely.** The scan enumerates only objects the exclusion set does not reach; a blob that was already pushed is reachable from the remote-tracking ref, so a later commit that renames it is scanned while the blob itself is not enumerated — it is not re-checked against the path rules, and no other rule (hash, shingle, secret) runs on it either. There is no rule-based mitigation inside the tool: `leakscan check --base` excludes the base the same way, so it misses these blobs too; finding them requires a scan that does not exclude already-pushed history.
- **(c) One driver per vault.** The stop flag and status file live in the shared vault (`<vault>/lanes/_stop`, `<vault>/lanes/_status.md`), but the start lock is keyed to the lanes root. Two drivers started on different lane roots but pointing at one vault both pass the lock and then race on the shared `_status.md`/`_stop` files, clobbering each other's state. One driver per vault is expected; cross-vault detection is follow-up work.
- **(d) Stale-lock takeover can race between two starters.** `acquire_start_lock` replaces the lock file via `os.replace` when the recorded pid is dead; two starters that both observe the stale lock in the same window can each perform the replace, and the second write silently wins, leaving two drivers running with one lock file.
- **(e) Spec 4.2 pipeline-runner/crawler start is out of scope here.** The lane driver only runs build Tasks; starting the pipeline runner and crawler described in spec 4.2 belongs to C-13/C-12 and is intentionally not implemented in C-00.

## Follow-ups

- A usage-limit message or a timeout on the Opus escalation call itself is not paused or retried like a lane-level usage limit: it surfaces as an unparseable decision and hard-blocks the Task.
- A driver crash mid-Opus-call on the gate FAIL path leaves the note at `blocked` without `needs_user`: `_reopen_with_gate` writes `blocked` before the escalation runs, so the Task is neither launched nor listed under `## Needs you` until a person edits the note.

## Rules reminder

See the project CLAUDE.md: builders at tier 2/3 only, single openai reviewer, no book/web/generated text in git, vault writes only under `Forge/ai-agents-compendium/`, never invent content or verification results (mark UNRESOLVED/UNVERIFIED).
