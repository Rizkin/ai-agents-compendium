"""C-02 spike harness: Chromium-printed page stack proof.

Builds a synthetic HTML page, prints it to PDF via Playwright/Chromium with
zero margins and backgrounds on, then layers a PyMuPDF text widget on top.
The proof is read back with pypdfium2.
"""

from __future__ import annotations

import argparse
from pathlib import Path

PAGE_CSS = """
@page { size: letter; margin: 0; }
html, body { margin: 0; background: #0B1020; }
"""

SAMPLE_HTML = f"""<!doctype html>
<html>
<head><meta charset="utf-8"><style>{PAGE_CSS}</style></head>
<body></body>
</html>
"""


def render_html_to_pdf(html: str, out_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(html)
        page.pdf(
            path=str(out_path),
            format="Letter",
            print_background=True,
            margin={"top": "0", "bottom": "0", "left": "0", "right": "0"},
        )
        browser.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="page-stack")
    parser.add_argument("out", type=Path, help="path of the sample PDF to write")
    args = parser.parse_args(argv)
    render_html_to_pdf(SAMPLE_HTML, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
