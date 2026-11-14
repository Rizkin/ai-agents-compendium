# Architecture

What this repo actually contains and how the pieces fit. Written for someone new to the repo; describes only what exists in `src/compendium/`, `tools/`, `.claude/settings.json`, `.github/workflows/ci.yml` and the vault/data conventions the code reads and writes.

## 1) Purpose and scope

This repo is the bootstrap milestone (C-00 / V0) of the ai-agents-compendium build. It ships three things, all in `src/compendium/`:

- **Lane driver** (`lanes.py`, CLI `lanes`): runs build Tasks in up to 5 git-clone "lanes", decides which Tasks are ready, handles failures via one Opus escalation per Task, and hard-blocks anything that needs a human.
- **Leak scan** (`leakscan.py`, CLI `leakscan`): a pre-push hook that blocks a push when the git objects it enumerates carry banned paths, denylisted content, secret-shaped text, or source text matched by 12-word shingles. The enumeration has two blind spots — stale remote-tracking refs (§8 a) and already-pushed blobs that are later renamed (§8 b) — so it does not catch everything a push could carry.
- **Config loader** (`config.py`): locates the data root (`COMPENDIUM_DATA`, default `~/learning/compendium-data`) and reads gate files.

The driver does not build anything itself: each lane runs `claude -p --model haiku --permission-mode auto "/forge next ai-agents-compendium <task-id>"` and the `/forge next` command owns the Task note's `doing`/`done` transitions. The driver only reads Task notes and mutates them for escalation outcomes. The pipeline runner and crawler from spec 4.2 are planned for C-13/C-12, not built here.

## 2) Component map

```mermaid
flowchart TD
    DRV["Lane driver<br/>(src/compendium/lanes.py, CLI tools/lanes)"]
    V["Obsidian vault<br/>(COMPENDIUM_VAULT)"]
    T["vault/tasks/*.md<br/>(Task notes with frontmatter)"]
    L1["lane clone 1<br/>(ai-agents-compendium-lane1)"]
    L5["lane clone 5<br/>(ai-agents-compendium-lane5)"]
    LC["claude -p --model haiku<br/>/forge next ..."]
    ESC["vault/escalations/*.md"]
    OPUS["claude -p --model opus<br/>(escalation decision)"]
    D["COMPENDIUM_DATA<br/>(default ~/learning/compendium-data)"]
    G["gates/*.json"]
    HOOK["pre-push hook<br/>(leakscan install)"]
    LS["leakscan<br/>(src/compendium/leakscan.py)"]
    CI["GitHub Actions ci.yml<br/>ruff + pytest -m 'not local'"]
    MAIN["main clone<br/>(this checkout)"]

    DRV -->|"reads readiness"| T
    DRV -->|"launches in a free lane"| LC
    L1 --- LC
    L5 --- LC
    DRV -->|"reads/writes status,<br/>escalations counters"| T
    DRV -->|"on failure, one call per Task"| OPUS
    OPUS -->|"decision recorded"| ESC
    DRV -->|"reads PASS/FAIL"| G
    G --- D
    LC -->|"writes gate file when its<br/>stage finishes"| G
    HOOK -->|"exec uv run leakscan hook"| LS
    LS -->|"denylist, allow-hashes"| D
    MAIN --- HOOK
    CI --- MAIN
```

The driver is the only component that launches child sessions. Each lane is a separate clone checkout; one lane runs at most one session at a time. The vault holds the Task notes the driver reads and the escalation records it appends; `COMPENDIUM_DATA` (kept out of git entirely) holds gate files and the leak-scan denylist/allowlist. CI runs only lint and fast fixture tests; `local`-marked tests (Chromium, rendering, crawling) are deselected.

## 3) Process flow: a Task from todo to done

```mermaid
sequenceDiagram
    participant D as Driver tick (every 30s)
    participant N as Task notes (vault/tasks)
    participant L as Lane clone
    participant C as claude -p (haiku)
    participant G as COMPENDIUM_DATA/gates

    D->>N: parse frontmatter (status, blocked_by, data_gate, escalations, needs_user)
    D->>D: ready? status todo + all blocked_by done + blockers' gates PASS
    D->>L: launch "claude -p --model haiku /forge next ..." in a free lane
    C->>N: sets status doing, then done
    C->>G: writes gate file (if data_gate non-empty)
    C-->>D: process exits
    D->>N: re-read note
    alt rc 0 and status is done
        D->>D: Task complete, lane freed
    else rc 0 and note still todo
        D->>D: stalled: "exited without status change", not relaunched this run
    else rc 0 and note still doing
        D->>D: nothing: lane freed, Task left at doing (stalled, no relaunch)
    end
    alt rc != 0 and output says "usage limit" and a reset time parses
        D->>D: no escalation: pause new launches until the reset time,<br/>cap lanes at 3, note stays doing (never relaunched)
    else rc != 0 or timeout otherwise
        D->>D: escalate (see state machine)
    end
```

Every 30 seconds the driver parses all notes in `vault/tasks/*.md`. A Task is ready when its own status is `todo`, every id in its `blocked_by` list is `done`, and — for each blocker that declares a non-empty `data_gate` — that blocker's gate file reads `PASS`. A missing or unreadable gate file counts as FAIL for readiness, so a dependent Task never launches on absent evidence. The launch goes into the lowest-numbered free lane directory (refused if the clone is missing); the child gets a sanitized environment (see §7). When the process exits, the driver re-reads the note: `done` frees the lane, a `todo` note after an rc-0 exit marks the Task stalled for this run, an rc-0 exit with the note still at `doing` does nothing (the lane is freed and the Task is not relaunched), and a nonzero exit or timeout escalates — unless the combined output matches a usage-limit message with a parseable reset time, in which case the driver only pauses new launches and the note stays at `doing`.

## 4) Failure and escalation state machine

```mermaid
stateDiagram-v2
    [*] --> todo

    todo --> doing : lane launches "/forge next"
    doing --> done : lane finishes
    todo --> stalled : rc 0 but note still "todo"<br/>(in-memory, per run only)

    done --> done : gate file missing or unreadable<br/>("check-gates" ignores it, not a FAIL)

    doing --> escalated : lane rc != 0 / timeout<br/>escalations counter is 0
    done --> escalated : gate FAIL<br/>counts appended, escalations counter is 0
    escalated --> todo : Opus says retry
    escalated --> todo : Opus says re-tier (tier flips, 2 to 3 or 3 to 2)
    escalated --> blocked : Opus says split / re-spec / park<br/>or reply unparseable<br/>(blocked_reason "HARD: Opus decided ...")
    escalated --> blocked : Task already used its one escalation<br/>("HARD: failed again after its one Opus decision")

    blocked --> blocked : needs_user true — never launched,<br/>never re-escalated, listed in a "Needs you"<br/>section of lanes/_status.md

    doing --> doing : lane rc != 0 with "usage limit"<br/>driver pauses new launches until the parsed<br/>reset time, then caps lanes at 3 until restart<br/>(note stays "doing" — no relaunch)
```

The escalation budget lives in the Task note itself (`escalations:` frontmatter, absent or non-digit = 0), so it survives driver restarts. On the first failure the driver increments the counter, sends the task note plus evidence to `claude -p --model opus`, and expects a first line of `DECISION: <word>`; `retry` and `re-tier` put the Task back to `todo` and it relaunches, while `split`, `re-spec`, `park` or an unparseable reply hard-block it with `needs_user: true`. A second failure on a Task that already spent its budget skips Opus entirely and hard-blocks. Every call or skipped call is appended as a `record: N` entry in `vault/escalations/<task-id>.md`. `needs_user` Tasks are skipped by launch, result handling and gate checks alike, so nothing loops on them. A usage-limit hit is not a failure: the driver just pauses new launches until the parsed reset time. Two limitations apply. First, the lane cap the hit introduces (3 instead of 5) persists until the driver restarts — `usage_limit_hit` is never cleared. Second, the Task whose lane hit the limit is not relaunched afterward: the lane exits nonzero with the note still at `doing` (the limit path skips escalation and never touches the note), and `ready_tasks` accepts only `todo`, so the Task stays `doing` until a person resets it by hand.

## 5) Leak scan flow

```mermaid
flowchart LR
    PUSH["git push"]
    HOOK["pre-push hook<br/>(installed by leakscan install)"]
    RV["git rev-list --objects local_sha<br/>--not --remotes=remote<br/>(the objects the remote lacks, per local tracking refs)"]
    RULES{"Per blob, in order:"}
    P["1) path rule<br/>(denylist patterns + defaults:<br/>*compendium-data*, *.pdf, *.epub, ...)"]
    A["2) sha256 in allow-hashes.json?<br/>(synthetic fixtures, outside git)"]
    H["3) sha256 in denylist.json hashes?"]
    S["4) any normalized 12-word shingle<br/>matches denylist shingles?"]
    SEC["5) secret patterns<br/>(AWS keys, provider API keys, GitHub/Slack tokens,<br/>private key headers, sk-*)"]
    OK["push proceeds"]
    BLOCK["V0 BLOCKED: push refused<br/>(exit 1)"]

    PUSH --> HOOK --> RV --> RULES
    RULES --> P --> BLOCK
    P -->|no| A
    A -->|allowlisted| OK
    A -->|no| H
    H -->|match| BLOCK
    H -->|no| S
    S -->|match| BLOCK
    S -->|no| SEC
    SEC -->|match| BLOCK
    SEC -->|no| OK
```

`leakscan install` writes `.git/hooks/pre-push` and refuses to overwrite a foreign pre-push hook (one that lacks the `compendium-leakscan` marker). The installed hook shells to `uv run leakscan hook --repo ... --remote ...`, which reads the push's ref lines from stdin. For each updated ref it enumerates the objects the local remote-tracking refs say the remote lacks (`git rev-list --objects <local_sha> --not --remotes=<remote>` — exact only if the tracking refs are current, see §8 (a)), so already-pushed history is never rescanned and add-then-remove leaks stay in range via ancestor reachability. The flip side of that exclusion is §8 (b): a blob that was already pushed and later renamed is not re-checked against the path rules. Each blob is checked in order: path rule, allowlist hash (check 2; a match skips checks 3–5 — this is how synthetic fixtures that cannot be rewritten out of history are allowed through), denylisted hash (check 3), 12-word shingle overlap with the denylist (check 4), then secret-shaped text (check 5). A missing denylist disables the hash and shingle checks, but path and secret rules always apply. The two list files live under `<COMPENDIUM_DATA>/leakscan/`, outside git, and they differ in what they hold. `denylist.json` is not hashes-only: `_load_denylist` reads three kinds of entries — `path_patterns` (glob patterns matched against blob paths), `hashes` (blob sha256s) and `shingles` (normalized 12-word text fragments of protected source, matched against every shingle of each scanned blob). `allow-hashes.json` holds blob sha256s only. Neither file stores bulk content, but denylist shingles are short verbatim text, not hashes.

## 6) Data and config layout

| Path | What | Set by / default |
| --- | --- | --- |
| `COMPENDIUM_DATA` | Data root: everything derived from sources and gates | env var; default `~/learning/compendium-data` (`config.data_root()`) |
| `<data>/gates/<task-id>.json` | Gate files: `status` (PASS/FAIL), `counts`, `timestamp` | Written by the Task's lane session when its stage finishes |
| `<data>/leakscan/denylist.json` | `path_patterns`, `hashes`, `shingles` | Maintained outside git |
| `<data>/leakscan/allow-hashes.json` | `allow_hashes`: blob sha256s of synthetic fixtures | Maintained outside git |
| `COMPENDIUM_VAULT` | Obsidian vault: Task notes, lanes state, escalations | Not required: every `lanes` subcommand accepts `--vault`, and this env var is only the default when the flag is absent. With neither, the CLI exits with code 2 |
| `<vault>/tasks/*.md` | Task notes: YAML frontmatter (`status`, `blocked_by`, `tier`, `data_gate`, `escalations`, `needs_user`, `blocked_reason`) | Task id = filename prefix matching `^[A-Za-z]+-\d+` (e.g. `C-00-bootstrap.md` → `C-00`); explicit `id:` field wins |
| `<vault>/lanes/_stop` | Stop flag: driver drains and exits | `lanes stop` |
| `<vault>/lanes/_status.md` | Driver snapshot: busy lanes, refusals, stalled list, `## Needs you` | Rewritten at most every 300 s; `lanes status` prints it |
| `<vault>/lanes/start-<hash>.pid` | Start lock, keyed to the resolved lanes root | `acquire_start_lock`; refuses a second driver while the recorded pid is alive |
| `<vault>/escalations/<task-id>.md` | Escalation records, appended as `record: N` blocks | Driver, on every escalation or hard block |
| `<lanes-root>/ai-agents-compendium-laneN` | Lane clone checkouts, N = 1..5 | Default lanes root `~/projects` |

Two wrappers in `tools/` (`tools/lanes`, `tools/leakscan`) exec `uv run python -m compendium.<module>`, and `pyproject.toml` exposes the same as console scripts (`lanes`, `leakscan`). The driver CLI has subcommands `start`, `stop`, `status` and `check-gates` (one-shot gate reopen check). The project is a `uv`/hatchling package, Python ≥ 3.12, no runtime dependencies; dev deps are pytest and ruff.

## 7) Caps and rules in effect

- **Lanes:** at most 5 concurrently (`max_lanes=5`); once a usage limit is hit the cap drops to 3, and it stays at 3 until the driver restarts (`usage_limit_hit` is never cleared). One lane = one clone; never two sessions in one checkout.
- **Tier caps:** builders run at tier 2 or 3 only (`DEFAULT_TIER_CAPS = {2: 2, 3: 4}`). A Task whose `tier` is not 2 or 3 is refused and listed in `_status.md` as refused; a tier at cap is skipped that tick.
- **Child environment allowlist:** lane and Opus children get only `PATH`, `HOME`, `TERM`, `LANG`, `USER`, `COMPENDIUM_DATA`, `XDG_*` vars, git identity vars, plus the lexicographically last nvm node bin prepended to `PATH` (a plain string sort over `~/.nvm/versions/node/*/bin` — `v9` sorts after `v22`, so it is not necessarily the newest node). Then a belt-and-braces strip removes `OPENAI_API_KEY`/`OPENROUTER_API_KEY`/`ANTHROPIC_API_KEY`, anything starting `ANTHROPIC_`/`ZAI_`/`OPENAI_`/`OPENROUTER_`, and anything matching `*_KEY`/`*_TOKEN`/`*_SECRET`.
- **Session settings** (`.claude/settings.json`): read/edit allowed generally, but `Read(**/.env)`/`Edit(**/.env.*)` and `Read(~/.config/forge/**)` are denied, force pushes (`--force`/`-f`) and `rm -rf` are denied, and `git status/diff/add/commit/log/push`, `uv run`, the two `tools/` wrappers, and `ls` are allowlisted.
- **Escalation:** one Opus decision per Task, enforced durably via the note's `escalations:` counter (see §4).
- **Note edits:** `_update_note` edits only the `status`/`tier`/`escalations`/`needs_user`/`blocked_reason` lines in place and appends a counts line to the body; every other frontmatter line stays byte-identical.
- **Tests:** CI runs `ruff check` and `pytest -m "not local"`; `local`-marked tests (rendering/Chromium/crawling) never run in CI. Lane launches go through an injectable `runner`/`clock` seam, so tests use fakes and never spawn real `claude` sessions.

## 8) Known limitations

Items (a), (c), (d) and (e) are recorded in `docs/C-00-notes.md`; the corrected rename-gap item (b) and the two driver items (f) and (g) were found in the code. Each is stated as the code behaves.

- **(a) Leakscan trusts local remote-tracking refs.** The scan's exclusion set comes from `--remotes=<remote>`; stale tracking refs (push from another machine, missing `git fetch`, pruned refs) can wrongly exclude — or miss excluding — commits. Mitigation: `git fetch <remote> --prune` before pushing.
- **(b) Renamed already-pushed blobs are not re-checked — by any rule.** The hook checks only the blobs `git rev-list --objects <local_sha> --not --remotes=<remote>` enumerates. A blob that was already pushed is reachable from the remote-tracking ref, so a later commit that renames it is scanned while the blob itself is excluded from enumeration — the path rule never runs on it, and neither does any other rule. What is certain from the code is that a renamed already-pushed blob is not re-checked against the path rules. There is no rule-based mitigation inside the tool: `leakscan check --base` excludes the base the same way, so it misses these blobs too; finding them requires a scan that does not exclude already-pushed history.
- **(f) The 3-lane usage-limit cap persists until the driver restarts.** Once a lane's output matches "usage limit", `usage_limit_hit` is set and never cleared; `max_concurrent()` returns 3 for the rest of the driver process, even after the parsed reset time passes. Only a restart restores the 5-lane cap.
- **(g) A Task left at `doing` by a usage-limit hit is not relaunched after the reset.** The lane exits nonzero, the limit path skips escalation and leaves the note at `doing`, and `ready_tasks` accepts only `todo` — so the Task sits at `doing` until a person resets its status by hand.
- **(c) One driver per vault.** The stop flag and status file are shared per vault, but the start lock is keyed to the lanes root; two drivers on different lane roots over one vault both pass the lock and clobber each other's `_status.md`/`_stop`.
- **(d) Stale-lock takeover can race.** Two starters that both see a dead-pid lock in the same window can each `os.replace` it; the second write wins and two drivers end up running.
- **(e) Pipeline runner / crawler not built.** Spec 4.2's pipeline-runner and crawler start is planned for C-13/C-12 — planned, not built in C-00; the lane driver runs build Tasks only.
