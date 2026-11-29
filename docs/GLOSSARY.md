# Glossary

Recon terms used by the C-05 crawl spike and the later crawler.

- **seed**: one starting URL for reconnaissance, identified by an id such as `W01`; the seed table is the CSV file `id,url` kept under `COMPENDIUM_DATA`, never in git.
- **in-scope**: same scheme and host (including port) as the seed, and a path under the seed's directory prefix; links outside it are counted as out-of-scope and not crawled.
- **robots allow/disallow**: the longest matching `Allow`/`Disallow` prefix in `robots.txt` decides whether a path may be fetched; an allow wins a length tie. A disallowed URL is counted and never requested.
- **sitemap urlset**: a sitemap document whose `<urlset>` lists page URLs.
- **sitemap index**: a sitemap document whose `<sitemapindex>` lists child sitemap URLs; the spike expands these recursively with a depth cap so a cyclic index cannot loop.
- **static fetch**: a plain HTTP request that reads the response body as served, without running JavaScript.
- **rendered fetch**: a browser fetch (Playwright, local only) that runs the page's JavaScript before reading the DOM.
- **JS-only page**: a page whose served HTML has little or no text but whose rendered DOM gains text; when no renderer is used the spike flags a script-bearing page with little static text.
- **login-only page**: a page that answers 401/403, redirects to a login/signin path, or serves a password input. The spike records it and never attempts a login or sends credentials.
- **redirect chain**: the ordered URLs followed from a requested URL to its final response; `hops` is the number of redirects in that chain.
- **duplicate URL**: a second or later occurrence of an already-seen normalized URL (fragment removed, host lowercased), from a seed, sitemap or link; counted and fetched once.
- **triage unit**: an estimate of GLM Lite triage load, counted as one unit per 25 in-scope pages (rounded up). The 25-page assumption is an ESTIMATE, not a measured batch size.
- **politeness rate**: the fixed minimum delay the CLI sleeps between HTTP requests, and the reason the spike never bursts a host.

Theme and block terms used by the C-40 renderer (`compendium.render`).

- **palette token**: one of the eight named colours in `compendium.render.theme.PALETTE`; templates use tokens and never a hard-coded hex value. The tokens: background `#0B1020`, panels `#192339`, text `#F4F7FF`, supporting `#B9C5D9`, lime `#C7FF38`, cyan `#38DBFF`, coral `#FF668A`, violet `#B99AFF`.
- **lime rule**: lime marks the one dominant next action a page may carry; no block template uses it, so a block page holds at most one lime element.
- **block**: one boxed content unit on a page, built from a block type, a body, and the extra fields its type requires.
- **block type**: one of nine: `ORIGINAL` (carries book and page), `ADDED`, `DELTA`, `CURRENT STATE` (carries URL and date), `WEB SUPPLEMENT` (carries URLs), `DATED`, `PARTIAL`, `UNVERIFIED`, `UNRESOLVED`. `ADDED`, `DELTA`, `DATED`, `PARTIAL`, `UNVERIFIED` and `UNRESOLVED` carry body plus type label only.
- **block template**: the per-type label, border shape and accent token in `compendium.render.templates`. The shape differs per type so blocks stay distinguishable when the page is printed in grayscale; the label is the type name itself.
- **accent**: the palette token a template draws its border and label with: supporting for `ORIGINAL` and `DATED`, violet for `ADDED` and `DELTA` (mechanisms), cyan for `CURRENT STATE` and `WEB SUPPLEMENT` (navigation), coral for `PARTIAL`, `UNVERIFIED` and `UNRESOLVED` (errors and blockers).
- **meta line**: the supporting-coloured line under a block body that carries its required fields: `book, page` for `ORIGINAL`, URL and date for `CURRENT STATE`, each URL for `WEB SUPPLEMENT`.

Pipeline terms used by the C-13 runner (`compendium.run`, `compendium.status`).

- **job key**: the sha256 of (job type, prompt version, inputs in a stable serialized form); the same job always gets the same key, so a re-run skips what is already done.
- **job state**: the one field every job row carries: `queued`, `running`, `done`, `retry`, `escalated`, or `unresolved`; not several booleans, so a job is in exactly one state at a time.
- **token bucket**: the per-route rate limit; each route call spends a slot, tokens refill at a fixed rate, and a small burst capacity is allowed before calls must wait their spacing.
- **quota signature**: the text pattern in a route reply that says the subscription quota ran out (with a reset time); the runner treats it as backoff, never as a bad answer.
- **UNRESOLVED**: the terminal state of a job no route and no escalation decision could fix; UNRESOLVED jobs are kept, counted and listed, never dropped or retried forever.

Prompt and validation terms used by C-14 (compendium.prompts, compendium.validators).

- **job**: one unit of prompt work, such as building a card, triaging URLs or writing a quiz; each job has its own output schema, semantic validator and prompt template.
- **job type**: the stable snake_case identifier from `compendium.job_types.JobType` that selects a job's schema, validator and prompt.
- **prompt template**: a versioned Markdown file under `prompts/` with the role, task, input placeholders, output schema and rules for one job type.
- **render**: fill a prompt template's `{{placeholder}}` fields with supplied values while leaving unknown placeholders untouched.
- **schema**: the pydantic model in `compendium.schemas` that checks a job output's shape, field types, enums and counts before semantic checks run.
- **semantic validator**: the per-job function in `compendium.validators` that checks meaning the schema cannot express, such as whether an anchor occurs in its source text.
- **anchor**: a short exact quote from source text used to tie a claim back to where it came from; matching is casefolded, whitespace-collapsed and quote-normalized.
- **golden fixture**: a synthetic good, bad and context JSON set under `tests/fixtures/prompts/<job>/` used to prove a validator accepts valid output and reports the intended failure.
- **ValidationContext**: a frozen dataclass holding the source texts, vocabularies, ids, snapshots and URLs a semantic validator needs, with every field empty by default.
- **ValidationResult**: the value returned by `validate`, carrying the job type, an `ok` flag, the collected failures and any deferred notes; it never raises on bad model output.
- **deferred note**: a note beginning `deferred:` that records an execution check left to a later gate, such as a sandbox run, lint or a dot-compile.
- **capstone template fields**: the fixed fields `title`, `objective`, `scenario`, `tasks`, `deliverable`, `rubric` and `timebox` that every mini and final assessment capstone must fill.

Source and data-gate terms used by C-10 (`compendium.registry`, `compendium.regions`).

- **region**: one run of pages of one book with a single job, built by `compendium.regions`; it is `keep` or `remove`, never both. Distinct from the content-block sense of "region" in `page_stack`, which is a bbox on one page — a C-10 region spans whole pages.
- **gate**: a pass/fail JSON file under `COMPENDIUM_DATA/gates/<task>.json` recording a check on the data, not the code; `C-10.json` passes only when no page is uncovered or double-claimed and no original hash changed.

