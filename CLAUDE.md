# ai-agents-compendium rules

Spec: /mnt/d/transcript-notes/Book dumps/compendium-forge-plan.md (sections 1-12). Tasks: Forge/ai-agents-compendium/tasks/.

- Builders: Tier 2 (GLM 5.3) or Tier 3 (opencode/Command Code) only. Never Sonnet, never Tier 1, bug fixes included. Max 2 GLM and 4 opencode/Command Code builders at once.
- Reviewers: n=1, openai only. Kimi and the zai reviewer stay off.
- Never put book, web or generated text in git, GitHub, PRs, CI logs, reviewer briefs or the vault. Only code, prompts, schemas, synthetic fixtures, counts.
- Data lives in ~/learning/compendium-data (COMPENDIUM_DATA). Pay-per-token spend is zero. Never delete sources, data, snapshots, cache, outputs or history. Original PDFs are read-only.
- Never invent content, citations or verification results; mark UNRESOLVED or UNVERIFIED.
- Vault writes only inside Forge/ai-agents-compendium/.
