# ADR 0001: Page stack = Chromium print + PyMuPDF widget + pdfium read-back

Date: 2026-11-14
Status: accepted
Task: C-02 (synthetic page-stack proof)

## Context

The compendium pipeline must emit letter-size PDF pages with a full-bleed dark
background and a fillable text field whose typed value stays readable. All
content is synthetic; the spike only needs to prove the stack mechanics.

## Decision

- **Stack choice**: render the page with Playwright/Chromium's `page.pdf()`
  (zero margins, `print_background=True`) so the CSS background covers every
  edge pixel, then layer an AcroForm text widget with PyMuPDF
  (`page.add_widget`, incremental save). Read the result back with pypdfium2.
- **pdfium `init_forms` requirement**: pypdfium2 does not draw form fields by
  default. Every read-back that must show widget ink calls
  `PdfDocument.init_forms()` and renders with `may_draw_forms=True`.
  Without both, the field crop renders as bare page background.
- **Widget fallback result**: a widget restyled dark-on-dark renders
  invisible (crop extrema collapse to the page color). `ensure_field_visible`
  detects this via rendered-crop extrema (dark < 80, light > 200 at scale 2)
  and restyles the widget to a light fill with dark text/border; the same
  read-back then shows contrast again. Verified by
  `test_widget_fallback_restores_visibility`.

## Consequences

- Downstream pages can rely on CSS for page chrome and AcroForm widgets for
  fillable areas; both round-trip through pdfium with forms initialized.
- Visibility is judged from rendered pixels, not widget attributes, so it
  matches what a real viewer shows.
