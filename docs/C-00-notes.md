# C-00 bootstrap notes

## Glossary

- **lane**: one git clone checkout of the repo; a build Task runs in exactly one lane, never two sessions in one checkout. Up to 5 lanes, scaled to 3 while a usage limit is in effect.
- **ready-set**: the Tasks whose note says `status: todo`, whose `blocked_by` ids are all `done`, and whose `data_gate` file (if any) reports `PASS`.
- **gate file**: JSON file under `COMPENDIUM_DATA/gates/` named per Task; its `status` field (PASS/FAIL) gates readiness, and a later FAIL on a done Task re-blocks it with counts and escalates.
- **V0**: the first end-to-end bootstrap milestone of the compendium build (spec sections 1-12); C-00 exists to make V0's lane machinery runnable headless.
- **escalation**: when a lane fails, times out, or hits a gate FAIL, the driver asks Opus with the task note and evidence; the one-word reply (retry, re-tier, split, re-spec, park) is applied to the note and written to `escalations/<task>.md`.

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

## Known limitations (follow-up)

- **Leakscan trusts local remote-tracking refs.** The object enumeration excludes everything reachable from `--remotes=<remote>`. If local remote-tracking refs are stale (a push from another machine or checkout updated the remote without a later `git fetch` here, or refs were pruned), a commit that already reached the remote can be missing from the exclusion set — or, worse, a previously pushed secret-bearing commit can be excluded from the scan by a ref that no longer reflects what the remote actually holds. Mitigation: run `git fetch <remote> --prune` before pushing so the exclusion set matches the remote's true state.
- **Renamed already-pushed blobs skip path rules.** The scan applies path rules per current pushed blob path; a blob that was already pushed and later renamed (or moved) inside a new commit is not re-checked against path rules, because the blob itself is already on the remote and therefore excluded from enumeration. Mitigation: for content that must never leave the data root, rely on the hash/shingle/secret rules (which fire on blob content regardless of path) and keep the blob hash out of the allowlist; treat renames of data-root material as requiring a manual `leakscan check` before push.

## Rules reminder

See the project CLAUDE.md: builders at tier 2/3 only, single openai reviewer, no book/web/generated text in git, vault writes only under `Forge/ai-agents-compendium/`, never invent content or verification results (mark UNRESOLVED/UNVERIFIED).
