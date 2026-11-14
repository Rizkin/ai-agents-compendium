# C-04 spike note: region anchoring

Method: pypdf reads the outline; pdfplumber reads text lines; each leaf title is matched (0.9 ratio) to chrome-filtered lines on its target page and one page either side. Chrome detection finds repeated headers, footers, page numbers, watermark lines. Regions over 8 pages are chunked at page tops.

Synthetic suite (12 tests): 100% leaf hit rate; a header repeating a leaf title is ignored; misses carry reason codes.

Real books (local read-only proof, counts only): hit rate 80% to 93% per book, against the 98% pass rule. Not met on any book. Misses: bookmark targets more than one page off, and titles missing from extracted text. Decision and follow-ups in docs/adr/0002-region-anchoring.md.
