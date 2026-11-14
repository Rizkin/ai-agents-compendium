"""C-02 spike harness: Chromium-printed page stack proof.

Builds a synthetic HTML page, prints it to PDF via Playwright/Chromium with
zero margins and backgrounds on, then layers a PyMuPDF text widget on top.
The proof is read back with pypdfium2.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pymupdf

FIELD_NAME = "sample_field"
FIELD_RECT = pymupdf.Rect(72, 620, 404, 652)
RENDER_SCALE = 2
VISIBLE_LIGHT_MIN = 200
VISIBLE_DARK_MAX = 80
FALLBACK_FILL = (0.93, 0.94, 0.95)
FALLBACK_TEXT = (0.08, 0.10, 0.16)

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


def add_text_widget(pdf_path: Path) -> None:
    doc = pymupdf.open(pdf_path)
    page = doc[0]
    widget = pymupdf.Widget()
    widget.field_name = FIELD_NAME
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.rect = FIELD_RECT
    widget.text_color = (0.93, 0.94, 0.95)
    widget.border_color = (0.55, 0.58, 0.65)
    widget.border_width = 0.75
    page.add_widget(widget)
    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()


def fill_field(pdf_path: Path, value: str) -> None:
    doc = pymupdf.open(pdf_path)
    page = doc[0]
    for widget in page.widgets():
        if widget.field_name == FIELD_NAME:
            widget.field_value = value
            widget.update()
            break
    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()


def _field_extrema(pdf_path: Path) -> tuple[int, int]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(pdf_path)
    pdf.init_forms()
    image = pdf[0].render(scale=RENDER_SCALE, may_draw_forms=True).to_pil().convert("L")
    pdf.close()
    left, top, right, bottom = (int(v * RENDER_SCALE) for v in FIELD_RECT)
    return image.crop((left, top, right, bottom)).getextrema()


def field_is_visible(pdf_path: Path) -> bool:
    dark, light = _field_extrema(pdf_path)
    return dark < VISIBLE_DARK_MAX and light > VISIBLE_LIGHT_MIN


def ensure_field_visible(pdf_path: Path) -> bool:
    if field_is_visible(pdf_path):
        return True
    doc = pymupdf.open(pdf_path)
    for widget in doc[0].widgets():
        if widget.field_name == FIELD_NAME:
            widget.fill_color = FALLBACK_FILL
            widget.text_color = FALLBACK_TEXT
            widget.border_color = FALLBACK_TEXT
            widget.update()
    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()
    return field_is_visible(pdf_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="page-stack")
    parser.add_argument("out", type=Path, help="path of the sample PDF to write")
    args = parser.parse_args(argv)
    render_html_to_pdf(SAMPLE_HTML, args.out)
    add_text_widget(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
