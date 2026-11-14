# C-03 routes spike notes

## Glossary

- **route**: one way to send a prompt to a model — a CLI command (argv), a model name, a credential mode, and the flags and env it needs; defined as one table in `config/routes.toml` and addressed by name (`glm`, `opencode`, `command-code`, `astra`, `opus`, `haiku`).
- **zero-shot JSON job**: one prompt with no examples, asking for a small JSON object back; used by the probe to check a route end-to-end with a single call.
- **subscription-billed**: a route that runs on a plan login (for example a ChatGPT or Claude plan session), so each call costs plan quota, not pay-per-token API spend; pay-per-token spend stays at zero.

## ADR: the probe owns a stdin-capable runner; the lane runner shape stays fixed

**Status:** accepted (2026-11-14)

**Context.** Some route CLIs take the prompt on stdin (`stdin_prompt = true`); lane launches never do. The first attempt put `stdin_text` on `lanes.SubprocessRunner`, which forced `tests/fakes.FakeRunner` to record a 5-tuple and broke every lane test that unpacks `runner.calls` (for example `test_lanes_escalation`), changing a call shape the whole lane suite leans on.

**Decision.** `routes.py` defines its own seam, `SubprocessProbeRunner.run(cmd, cwd, env, timeout, stdin_text)`, returning `lanes.RunResult` like every other runner. `lanes.py`, `tests/fakes.py` and the lane tests keep their committed 4-argument shape unchanged; the probe passes the prompt as argv itself when `stdin_prompt` is false, and on stdin when it is true.

**Consequences.** Two runner classes share the same result type but not the same signature — acceptable, because no caller passes a lane runner to the probe or vice versa. A future lane-side need for stdin should widen the lane seam deliberately, with the lane tests updated in the same commit, not piggyback on a routes change.
