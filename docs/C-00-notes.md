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

## ADR: per-commit push scan with a synthetic-fixture blob allowlist

**Status:** accepted (2026-11-14)

**Context.** Round-3 review requires the leakscan to scan every commit in the pushed range, not just the net diff, so add-then-remove leaks are caught. The branch's own history (immutable by project rule) contains an older version of `tests/test_leakscan.py` whose synthetic fixture (an Anthropic API-key-shaped string, runtime-built since commit a4b9b5e) matches the secret patterns, so a per-commit scan of `main..HEAD` blocks the branch itself.

**Decision.** `scan_diff` walks `git rev-list base..head` and scans each commit's changed files pairwise, so a secret added and later removed is still flagged. Blobs whose sha256 is listed in `<repo>/leakscan-allow.json` skip the content checks (path rule still applies). The allowlist stores hashes only, never content, and currently holds exactly one hash: the historical synthetic-fixture blob. New fixtures must keep being built at runtime; the allowlist never grows for new content.

**Consequences.** Add-then-remove leaks anywhere in a pushed range are blocked, while the branch's own immutable history passes the scan. A reverted-to-allowlisted blob would silently skip content checks, which is acceptable because the allowlisted content is a known synthetic fixture.

## Rules reminder

See the project CLAUDE.md: builders at tier 2/3 only, single openai reviewer, no book/web/generated text in git, vault writes only under `Forge/ai-agents-compendium/`, never invent content or verification results (mark UNRESOLVED/UNVERIFIED).
