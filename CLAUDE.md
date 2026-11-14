# ai-agents-compendium rules

Spec: /mnt/d/transcript-notes/Book dumps/compendium-forge-plan.md (sections 1-12). Tasks: Forge/ai-agents-compendium/tasks/.

- Builders: Tier 2 (GLM 5.3) or Tier 3 (opencode only; always pass `--tool opencode` to `bin/build`, Command Code is not a route here) only. Never Sonnet, never Tier 1, bug fixes included. Max 2 GLM and 4 opencode builders at once.
- Reviewers: n=1, openai only. Kimi and the zai reviewer stay off.
- Never put book, web or generated text in git, GitHub, PRs, CI logs, reviewer briefs or the vault. Only code, prompts, schemas, synthetic fixtures, counts.
- Data lives in ~/learning/compendium-data (COMPENDIUM_DATA). Pay-per-token spend is zero. Never delete sources, data, snapshots, cache, outputs or history. Original PDFs are read-only.
- Never invent content, citations or verification results; mark UNRESOLVED or UNVERIFIED.
- Vault writes only inside Forge/ai-agents-compendium/.
- 7. At most 3 fix rounds per Task (a round = one builder fix run after reviewers/verifier findings; first build is not one; count spans every PR of the Task). After round 3 nothing is rebuilt: verifier runs on the current head; PASS or PASS+NOTES with CI green merges, leftover findings logged under `## Follow-ups` in the Task note. New scope from a spec change is not a round.
- 8. Only a hard error blocks and waits for the user. Hard errors: (a) verifier FAIL, real CI failure or data-gate FAIL still present after round 3; (b) a step that would break rules 1-6 with no way inside them; (c) a required route needs a login or paid key; (d) a Task fails again after its one Opus decision, or Opus decides split/re-spec/park. On a hard error: `status: blocked`, `blocked_reason: "HARD: <one line>"`, `needs_user: true`, write `escalations/<id>.md`, exit. Nothing else blocks: leftover findings become follow-ups, usage limits pause and resume, flaky CI is rerun once.
