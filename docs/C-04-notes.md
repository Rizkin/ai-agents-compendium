# C-04 spike note: region anchoring

Method: synthetic PDFs (reportlab) with known headings, running header, page numbers and a watermark; pypdf reads the bookmark tree, pdfplumber reads text lines. `anchor` matches each outline leaf title (normalised, 0.9 fuzzy threshold, exact preferred) to chrome-filtered lines within ±1 page of the target page; `detect_chrome` finds band-repeated headers/footers, footer page numbers and repeated mid-page lines; `split_regions` chunks any region over 8 pages at page tops, flagged `sub_split`; no outline falls back to font headings, then page cuts.

Outcome on the synthetic suite (12 tests): 100% leaf hit rate; the header that repeats a leaf title is correctly ignored; misses carry `no_text_match` / `page_out_of_range` reasons. Decision in `docs/adr/0002-region-anchoring.md`.
