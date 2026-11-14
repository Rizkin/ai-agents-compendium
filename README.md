# ai-agents-compendium

Build tooling for the ai-agents-compendium pipeline. This repo holds the code that runs and guards the build: a lane driver that runs build Tasks headless, a push-time leak scan, and the shared config loader. The compendium content itself is not in this repo.

See docs/ARCHITECTURE.md for diagrams.

## Status

- **Done:** bootstrap (C-00). The config loader, lane driver, leak scan, tool wrappers, tests and CI are in place.
- **Planned:** later Tasks (C-01 onward) are not built yet. The pipeline runner and crawler from spec section 4.2 are planned for later Tasks (C-12 and C-13 per `docs/C-00-notes.md`).

The build spec is kept outside this repo.

## Requirements

- Python 3.12 (pinned in `.python-version`; `requires-python` is `>=3.12`)
- `uv` (runs the project and the tests)
- `git` (the leak scan and the lane driver call it)
- `gh` (for the PR workflow; the code does not call it)
- `claude` CLI (the lane driver runs `claude -p` for lanes and Opus escalations)

## Quick start

```sh
uv sync
uv run pytest -m "not local"
uv run ruff check .
```

These are the same checks CI runs.

## Configuration

- **`COMPENDIUM_DATA`** sets the data root. Default: `~/learning/compendium-data`. Everything below lives under it.
- **Gate files:** `<COMPENDIUM_DATA>/gates/<task-id>.json`. A Task with a non-empty `data_gate` writes this file when its stage finishes. The `status` field is `PASS` or `FAIL`; `counts` and `timestamp` are optional. A missing or unreadable file counts as `FAIL` for readiness.
- **Leak scan lists:** `<COMPENDIUM_DATA>/leakscan/denylist.json` (path patterns, hashes, shingles) and `<COMPENDIUM_DATA>/leakscan/allow-hashes.json` (blob sha256 values only). Both stay outside git. A missing denylist turns off the hash and shingle checks; the path and secret checks always run.
- **`COMPENDIUM_VAULT`** is the default for `--vault` in the lane driver.
- **Lane child environment:** lanes get only an allowlist of variables (PATH, HOME, TERM, LANG, USER, `COMPENDIUM_DATA`, `XDG_*`, git identity variables). Provider keys and any `*_KEY`, `*_TOKEN` or `*_SECRET` variable are removed.

## Lane driver

Run as `tools/lanes` (a wrapper for `uv run python -m compendium.lanes`).

| Command | What it does |
| --- | --- |
| `lanes start` | Takes the start lock, clears any old stop flag, then ticks every 30 seconds until stopped. |
| `lanes check-gates` | Reopens each `done` Task whose gate file says `FAIL`, prints `reopened: <id>`, and exits. Only Tasks with a non-empty `data_gate` are checked. Each reopen sets the note to `blocked` and makes one Opus call the first time; a Task that already spent its escalation hard-blocks with no call. |
| `lanes stop` | Writes the `_stop` flag. The running driver stops launching and exits once its lanes finish. |
| `lanes status` | Prints `<vault>/lanes/_status.md`, or `no driver state` if it does not exist. |

Flags:

- `--vault PATH` (all commands). Defaults to `COMPENDIUM_VAULT`. Without either, the command exits with code 2.
- `--tasks-dir DIR` (`start`, `check-gates`). Default: `<vault>/tasks`.
- `--lanes-root DIR` (`start`, `check-gates`). Default: `~/projects`. Lane clones are `<repo>-lane<n>` under this directory.
- `--nvm-bin DIR` (`start`, `check-gates`). Prepended to PATH for lanes. Default: the lexicographically last `~/.nvm/versions/node/*/bin` directory, if present. This is a plain string sort, not a version sort — `v9` sorts after `v22` — so the picked bin is not necessarily the newest node installed.

What it does:

1. A Task is ready when its note says `status: todo`, every `blocked_by` Task is `done`, and each blocker that has a `data_gate` has a `PASS` gate file.
2. Each ready Task runs in one free lane clone with `claude -p --model haiku --permission-mode auto "/forge next ai-agents-compendium <id>"`. One checkout never runs two sessions.
3. Only tier 2 and tier 3 builders run. Tier 2 is capped at 2 at once and tier 3 at 4. Up to 5 lanes run; once a usage limit is hit, the cap drops to 3 and stays at 3 until the driver restarts. Other tiers are refused and listed in `_status.md`.
4. A lane failure, a timeout (2 hours per lane) or a gate `FAIL` triggers one Opus escalation per Task, counted in the note's `escalations:` field. Opus replies `retry`, `re-tier`, `split`, `re-spec` or `park`. Retry and re-tier put the Task back to `todo`. The other words, and any unreadable reply, are hard blocks.
5. A second failure after the one escalation is a hard block: the note gets `status: blocked`, `needs_user: true` and a `blocked_reason`. The driver skips these Tasks until a person edits the note. `_status.md` lists them under `## Needs you`.
6. A usage-limit message pauses new launches until the `resets HH:MM` time it names. If no reset time can be read, the failure is handled like any other lane failure. The Task whose lane hit the limit is not relaunched after the reset: its note stays at `doing`, and only a person can reset it to `todo`.
7. A lane that exits 0 but leaves the note at `todo` is listed as `exited without status change` and is not relaunched in that run.
8. Each escalation is written to `<vault>/escalations/<id>.md`, one record per decision.

## Leak scan

Run as `tools/leakscan` (a wrapper for `uv run python -m compendium.leakscan`).

- `leakscan check --base REF --head REF [--repo DIR]` scans the objects in `base..head` and exits 1 on any violation.
- `leakscan install [--repo DIR]` writes `.git/hooks/pre-push`. It refuses to overwrite a hook it did not write.
- `leakscan hook --remote NAME` is what the pre-push hook runs. It reads git's ref lines from stdin and scans only objects the remote does not have yet. Deletions are skipped.

Each blob is checked in this order:

1. **Path rule:** `*compendium-data*`, `*.pdf`, `*.epub`, `*.mobi`, `*.azw3`, `*.djvu`, any path part named `compendium-data`, and any denylist path pattern.
2. **Blob hash:** the sha256 is on the allowlist (skip the rest) or on the denylist (block).
3. **Shingles:** any normalized 12-word shingle matches the denylist.
4. **Secrets:** known key shapes such as AWS, OpenAI, Anthropic, GitHub, Slack and private-key headers.

The allowlist cannot bypass the path rule. Violations print as `V0 BLOCKED: <rule>: <path>`.

Before you push, run `git fetch <remote> --prune`. The scan trusts local remote-tracking refs, and a blob that was already pushed and later renamed is skipped entirely — it is not re-checked against the path rules or any other rule, because the enumeration excludes it (see known limitations in `docs/C-00-notes.md`).

## Repository layout

```
.
├── CLAUDE.md                  project rules for agents and contributors
├── README.md                  this file
├── pyproject.toml             package metadata, dependencies, pytest and ruff settings
├── uv.lock                    locked dependency versions
├── .python-version            Python 3.12
├── src/compendium/
│   ├── config.py              data root, gate file paths, gate reads
│   ├── lanes.py               lane driver: start, check-gates, stop, status
│   ├── leakscan.py            push-time leak scan and hook installer
│   └── __init__.py            package marker
├── tools/
│   ├── lanes                  shell wrapper for the lane driver
│   └── leakscan               shell wrapper for the leak scan
├── tests/                     pytest suite; conftest.py and fakes.py hold shared fixtures
├── docs/
│   └── C-00-notes.md          bootstrap notes: glossary, design decisions, known limitations
├── .github/workflows/ci.yml   CI: ruff and fast tests
└── .claude/settings.json      project permission allow and deny lists
```

## Development rules

The full rules are in `CLAUDE.md`. In short:

- No book, web or generated text in git, GitHub, PRs, CI logs, reviewer briefs or the vault. Only code, prompts, schemas, synthetic fixtures and counts.
- Build Tasks use tier 2 (GLM) or tier 3 (opencode or Command Code) builders only. No Sonnet builders and no tier 1, bug fixes included. At most 2 GLM and 4 opencode or Command Code builders run at once.
- One reviewer per review, from OpenAI only.
- At most 3 fix rounds per Task. After round 3 nothing is rebuilt; leftover findings go under `## Follow-ups` in the Task note.
- Only hard errors block and wait for a person: a failed verifier, a real CI failure, or a data gate that persists after round 3; a step that breaks the rules with no way around; a route that needs a login or paid key; or a Task that fails again after its one Opus decision, or that Opus sends to `split`, `re-spec` or `park`.
- Never invent content, citations or verification results. Mark them UNRESOLVED or UNVERIFIED.
- Original PDFs are read-only. Never delete sources, data, snapshots, cache, outputs or history.
- Vault writes stay inside `Forge/ai-agents-compendium/`.

## Testing and CI

- `uv run pytest -m "not local"` runs the fast suite. Tests that need Chromium, rendering or crawling carry the `local` marker, which is registered in `pyproject.toml`. No test in the repo uses it yet.
- `uv run ruff check .` lints the code and tests (line length 100).
- CI (`.github/workflows/ci.yml`) runs on pull requests and on pushes to `main`. It sets up uv with Python 3.12, runs ruff, then runs the non-local tests.

## Troubleshooting

- **`refusing to start: another lanes driver (pid N) holds ...`**. The lock file is `<vault>/lanes/start-<hash>.pid`. If process N is alive, the other driver is running; stop it first. If it is dead, the next `start` replaces the lock on its own, so you do not need to delete the file. A clean exit does not remove the file.
- **Driver exits at once, or `_status.md` says `stopped: draining`.** A `_stop` flag is in `<vault>/lanes/`. `start` clears it after taking the lock, so a flag left over from an earlier run is harmless. If `stop` was just issued, the driver exits within about 30 seconds after its lanes finish.
- **A `todo` Task never launches.** Check `_status.md` for `refused:` lines (tier not 2 or 3, or `lane clone missing`). Check its blockers: a blocker with a `data_gate` needs a `PASS` file at `<COMPENDIUM_DATA>/gates/<id>.json`. A missing file counts as `FAIL`. Check for `needs_user: true` in the note.
- **A Task appears under `## Needs you`.** It hit a hard error. The driver will not touch it again. Read `<vault>/escalations/<id>.md`, fix the note by hand, and clear `needs_user` and `blocked_reason` only after the cause is resolved.
- **`<id>: exited without status change` in `_status.md`.** The lane exited 0 but the note still says `todo`. The driver will not relaunch it until the next `start`. Check whether the lane ran `/forge next` to completion.
- **A push is blocked with `V0 BLOCKED`.** Read the rule and path on the line. Path-rule hits cannot be allowlisted. For a hash, shingle or secret-pattern hit on a synthetic fixture, the blob's sha256 can be copied into `allow-hashes.json` outside git — the allowlist is checked after the path rule and skips the hash, shingle and secret checks (checks 3–5), but it cannot bypass a path-rule hit. Never add content to the repo to get past the scan.
