# ADR 0002: Region anchoring

Status: accepted, pass rule NOT met (C-04 spike). Scope: later Tasks that cut regions.

## Decision

Anchor outline leaves with pypdf for the bookmark tree and pdfplumber for text lines. Each leaf title (case/spacing/punctuation-normalised) is matched against chrome-filtered lines on the target page, then the neighbouring pages; the best line's box top becomes the anchor y. If a book has no outline, fall back to font-based headings; if no heading stands out, cut at page tops. Regions longer than 8 pages are chunked at page tops and flagged `sub_split`.

## Library choice

- **pypdf** for `read_outline`: its `Destination.dest_array` exposes XYZ destinations (`[page, /XYZ, left, top, zoom]`, top at index 3), which is exactly the `dest_y` the seam needs. pypdfium2's and PyMuPDF's outline APIs also carry positions, but pypdf was already a runtime dependency, so no new dependency was added (pyproject/uv.lock unchanged since the dependency commit).
- **pdfplumber** for lines: `extract_text_lines()` gives per-line text and box top, and its `chars` carry font size, which the font fallback needs.

## Thresholds chosen

- `Y_TOLERANCE = 15` pt: extracted line-box top vs drawn baseline differs by the font ascent (~11 pt at 14 pt Helvetica in the fixtures).
- `MATCH_RATIO = 0.9`, exact matches preferred: at 0.85, "Heading Z" matched "Heading A" (0.889) — chapter-number-style titles must not cross-match.
- Chrome = a line repeating on `>= max(2, 50%)` of pages. The floor of 2 pages exists because on a 2-page document a single occurrence is already 50%; single-occurrence lines are content, not furniture.
- Bands: header = top 60 pt, footer = bottom 60 pt. Page numbers: digit/roman-only lines in the footer band covering at least that share of pages. Watermark: identical non-band lines on that share.
- `HEADING_MIN_DELTA = 2` pt above the modal font size for fallback headings.
- `split_regions(max_pages=8)`: chunk boundaries at page tops (y = 0); the final piece inherits the region end. Region spans measured in pages (`end_page - start.page`).

## Data-shape deviations from docs/forge/C-04.md

- `PageChrome` gains `header_keys` and `footer_keys` (band-repeated text) alongside the four proposed fields; a chrome key only blocks lines inside its own band (the real heading under a header with the same text must stay visible), while `page_number_lines` and `watermark_keys` block everywhere.
- `Anchor.leaf_index` is `int | None`: sub-split piece starts and fallback anchors are not produced by a leaf.
- `Region` semantics: a region runs from its start anchor to the next anchor's (page, y); the last ends at `(page_count - 1, 0.0)`.
- `split_regions` takes only anchors (per the confirmed seam), so its sub-split uses page tops only; font-heading cuts inside a long region would need PDF access and are left to the region-cutting Task.
- `anchor()` applies the font/page fallback only when the outline is empty. The "hit rate < 98% then fallback" rule is left to the caller: the CLI reports `hit_rate` and `method` per book so the decision is made on counts, not hidden inside the seam.

## Miss reason codes

`no_text_match` (title not found near the target page) and `page_out_of_range` (bookmark target outside the document). Misses are never dropped and never counted as hits.

## Real-book proof run (local, read-only originals, counts only)

Pass rule: at least 98% of outline leaves anchored per book. Result: not met on any of the six books.

| book | leaves | anchored | hit rate | misses, title found >3 pages from target | misses, title not found in document |
|---|---|---|---|---|---|
| 1 | 22 | 18 | 82% | 0 | 4 |
| 2 | 190 | 175 | 92% | 15 | 0 |
| 3 | 178 | 165 | 93% | 5 | 8 |
| 4 | 380 | 326 | 86% | 2 (plus 1 within 3 pages) | 51 |
| 5 | 168 | 134 | 80% | 31 | 3 |
| 6 | 214 | 186 | 87% | 10 | 18 |

Causes, as counted by a local diagnostic that is not in git: most misses are either bookmark targets that point more than one page away from the printed heading (the matcher only looks one page either side), or titles that do not appear in the extracted text at all. No leaf was guessed: every miss is listed with its reason code.

## Decision

Outline anchoring alone does not meet the pass rule, so no later Task may treat the outline as the sole source of region starts. The following are carried forward:
- Misses go to the fallback (font-based heading detection, then page-level cuts) for that book. The fallback is UNVERIFIED on real books: the spike built it only for books with no outline, and it has not been measured on real text.
- Widening the match window beyond one page, and searching the whole document for a title, may recover the far-target misses. Not tested. Any widening must keep the 0.9 ratio and must not match chrome.
- Titles missing from extracted text (book 4 in particular) need a text-extraction check before any matcher change. UNVERIFIED.
- Follow-up for C-10 (region table): each book's disposition records its method (outline, font, page) and its misses.

## Verification limits

Synthetic fixtures only for the seam tests (invented titles). The real-book table above is the local proof run, counts only; it is not reproducible from git because the source PDFs are not in the repo.
