"""Build synthetic PDFs with a known layout for the C-04 seam tests."""

from pathlib import Path

from reportlab.lib.colors import Color
from reportlab.pdfgen import canvas

PAGE_W = 612
PAGE_H = 792
HEADER_Y_FROM_TOP = 40
PAGE_NUMBER_Y_FROM_BOTTOM = 36
WATERMARK_Y_FROM_TOP = 500
BODY_Y_FROM_TOP = (620, 640, 660)
BODY_FONT = "Helvetica"
BODY_SIZE = 10.0
HEADING_SIZE = 14.0


def make_book(
    path,
    pages=1,
    headings=(),
    outline=(),
    header_text=None,
    page_numbers=True,
    watermark=None,
    body_size=BODY_SIZE,
    heading_size=HEADING_SIZE,
):
    """Write a synthetic PDF. headings: (page, title, y_from_top) tuples; outline:
    (title, page, level, dest_y_from_top_or_None) tuples. All page indexes are 0-based."""
    c = canvas.Canvas(str(path), pagesize=(PAGE_W, PAGE_H))
    for i in range(pages):
        if header_text:
            c.setFont(BODY_FONT, BODY_SIZE)
            c.drawString(72, PAGE_H - HEADER_Y_FROM_TOP, header_text)
        if page_numbers:
            c.setFont(BODY_FONT, BODY_SIZE)
            c.drawRightString(PAGE_W - 72, PAGE_NUMBER_Y_FROM_BOTTOM, str(i + 1))
        if watermark:
            c.saveState()
            c.setFillColor(Color(0.75, 0.75, 0.75))
            c.setFont(BODY_FONT, BODY_SIZE)
            c.drawCentredString(PAGE_W / 2, PAGE_H - WATERMARK_Y_FROM_TOP, watermark)
            c.restoreState()
        c.setFillColor(Color(0, 0, 0))
        c.setFont(BODY_FONT, body_size)
        for offset, y in enumerate(BODY_Y_FROM_TOP):
            c.drawString(72, PAGE_H - y, f"Body line {offset} on page {i}")
        for pg, title, y in headings:
            if pg != i:
                continue
            c.setFont(BODY_FONT, heading_size)
            c.drawString(72, PAGE_H - y, title)
        for oi, (title, pg, level, dest_y) in enumerate(outline):
            if pg != i:
                continue
            key = f"o{oi}-{i}-{level}-{dest_y}"
            if dest_y is None:
                c.bookmarkPage(key)
            else:
                c.bookmarkPage(key, fit="XYZ", top=PAGE_H - dest_y)
            c.addOutlineEntry(title, key, level=level, closed=False)
        c.showPage()
    c.showOutline()
    c.save()
    return Path(path)
