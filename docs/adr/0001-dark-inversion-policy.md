# ADR 0001: dark inversion policy

Date: 2026-11-14. Status: accepted for the synthetic spike; real-book rows pending the orchestrator proof run.

## Context

Dark-mode rendering inverts page content with an overlay stack: a mandatory opaque white paper
layer, a Difference white rect over the clip (step a), a second Difference white rect over each
raster figure box (step b), and a Lighten navy `(16, 24, 48)` rect over the clip (step c).
`invert` = steps 0, a, c. `keep_light` = steps 0, a, b, c (raster figures keep their originals).
Measured per region kind with the C-01 spike harness on synthetic fixtures
(`docs/forge/C-01.md`); metric values live in the PR body.

## Decision rule

- `keep_light` if the book has a raster figure with keep_light raster fidelity >= 0.90, and every
  text and code region has contrast >= 4.5 and `selectable_text` true.
- `invert` if the book has no raster figure and the same contrast and selectable conditions hold.
- Otherwise `UNRESOLVED`, with no guessing; that is an escalation.

## Per-book policy

| book | policy | basis |
|---|---|---|
| synthetic fixture (`book-1`) | `keep_light` | has a raster figure; keep_light fidelity 0.9634 >= 0.90; text 17.57 and code 17.54 contrast >= 4.5; selectable 19/19 and 9/9 |
| real books | UNRESOLVED | proof run not executed by this task; region files and metrics pending under `$COMPENDIUM_DATA/spikes/C-01/` |

## Consequences

- Books with raster figures get `keep_light`: figure boxes are un-inverted by step b so diagrams
  stay readable, at the cost of one extra page object per figure box.
- Books with no raster figure get `invert` (cheaper stack, no figure boxes needed).
- Any `UNRESOLVED` book blocks on the escalation path instead of being tuned to fit.

## Spike note

Method: clip one region per kind (text, code, raster, vector) on synthetic fixtures, apply each
overlay step, render with pypdfium2, and check hand-computed literals for contrast, fidelity,
probes and selectable text. Outcome: all overlay steps and metrics verified; the synthetic book
with a raster figure resolves to `keep_light` by the decision rule; real books are pending the
proof run. No spike-failure condition occurred.
