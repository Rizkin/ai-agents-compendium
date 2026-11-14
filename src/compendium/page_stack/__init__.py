from __future__ import annotations

import argparse
import base64
import subprocess
from pathlib import Path

import pymupdf

FIELD_NAME = "sample_field"
FIELD_RECT = pymupdf.Rect(72, 620, 404, 652)
RENDER_SCALE = 2
CONTRAST_MIN = 150
MIN_TEXT_PIXELS = 24
BORDER_INSET = 6
FALLBACK_FILL = (0.93, 0.94, 0.95)
FALLBACK_TEXT = (0.08, 0.10, 0.16)

FONT_FORMATS = {".ttf": ("font/ttf", "truetype"), ".otf": ("font/otf", "opentype")}
HEADING_FONT_CANDIDATES = (
    (Path("/usr/share/fonts/opentype/inter/Inter-Regular.otf"), "Inter"),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), "DejaVu Sans"),
)
MONO_FONT_CANDIDATES = (
    (Path("/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf"), "JetBrains Mono"),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"), "DejaVu Sans Mono"),
)
HEADING_RECT = pymupdf.Rect(54, 52, 560, 118)
HEADING_TEXT = "page-stack probe\nlane=C-02 stack=chromium+pymupdf+pdfium"
HEADING_COLOR = (0.91, 0.93, 0.96)

DOT_SOURCE = """
digraph probe {
  rankdir=LR;
  graph [bgcolor="transparent"];
  node [shape=box style=rounded fontcolor="#E8ECF4" color="#5A6478" fontname="Inter"];
  edge [color="#5A6478" fontcolor="#E8ECF4" fontname="Inter"];
  ingest -> forge [label="synthetic"];
  forge -> proof [label="fixture"];
}
"""


class FontNotFoundError(RuntimeError):
    pass


def resolve_font(candidates: tuple[tuple[Path, str], ...]) -> tuple[Path, str]:
    for path, family in candidates:
        if path.exists():
            return path, family
    listing = ", ".join(str(path) for path, _ in candidates)
    raise FontNotFoundError(f"no usable font found in candidate paths: {listing}")


def _font_face(font: tuple[Path, str]) -> str:
    path, family = font
    mime, fmt = FONT_FORMATS[path.suffix]
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"@font-face {{ font-family: '{family}'; src: url(data:{mime};base64,{data}) format('{fmt}'); }}"


def diagram_svg() -> str:
    result = subprocess.run(
        ["dot", "-Tsvg"], input=DOT_SOURCE, text=True, capture_output=True, check=True
    )
    return result.stdout


def build_sample_html(mono_font: tuple[Path, str]) -> str:
    css = f"""
@page {{ size: letter; margin: 0; }}
html, body {{ margin: 0; background: #0B1020; }}
body {{ color: #E8ECF4; font-family: '{mono_font[1]}', monospace; padding: 54pt; }}
{_font_face(mono_font)}
figure {{ margin: 24pt 0; }}
svg {{ background: transparent; }}
"""
    body = f"""
<figure>{diagram_svg()}</figure>
<pre>stage=print margins=0 background=on</pre>
"""
    return f"""<!doctype html>
<html>
<head><meta charset="utf-8"><style>{css}</style></head>
<body>{body}</body>
</html>
"""


def stamp_inter_text(pdf_path: Path, heading_font: tuple[Path, str]) -> None:
    # Chromium turns CFF/OTF fonts into unnamed Type3 on print, so Inter goes
    # in via PyMuPDF, which embeds it as a named Type0 font.
    doc = pymupdf.open(pdf_path)
    page = doc[0]
    page.insert_font(fontname="heading", fontfile=str(heading_font[0]))
    page.insert_textbox(
        HEADING_RECT, HEADING_TEXT, fontname="heading", fontsize=18, color=HEADING_COLOR
    )
    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()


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


def _field_histogram(pdf_path: Path) -> tuple[int, ...]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(pdf_path)
    pdf.init_forms()
    image = pdf[0].render(scale=RENDER_SCALE, may_draw_forms=True).to_pil().convert("L")
    pdf.close()
    left, top, right, bottom = (int(v * RENDER_SCALE) for v in FIELD_RECT)
    # Trim past the widget border frame so only the typed value counts.
    field = image.crop((left, top, right, bottom))
    width, height = field.size
    crop = field.crop(
        (BORDER_INSET, BORDER_INSET, width - BORDER_INSET, height - BORDER_INSET)
    )
    return crop.histogram()


def text_contrast_pixels(pdf_path: Path) -> int:
    histogram = _field_histogram(pdf_path)
    fill = max(range(256), key=histogram.__getitem__)
    return sum(histogram[v] for v in range(256) if abs(v - fill) >= CONTRAST_MIN)


def field_is_visible(pdf_path: Path) -> bool:
    return text_contrast_pixels(pdf_path) >= MIN_TEXT_PIXELS


def _pdf_color(color: tuple[float, float, float]) -> str:
    return " ".join(f"{c:.3g}" for c in color)


def _restyle_field_ink(doc: pymupdf.Document, xref: int, fill: str, text: str) -> None:
    # pymupdf 2.1 regenerates widget appearance from its own parsed state, so
    # Widget.text_color assignments do not reach the rendered ink. pdfium does
    # honour /MK, /DA and rebuilds a deleted /AP, so write those directly.
    doc.xref_set_key(xref, "MK", f"<</BC[{text}]/BG[{fill}]>>")
    doc.xref_set_key(xref, "DA", pymupdf.get_pdf_str(f"{text} rg /Helv 10 Tf"))
    doc.xref_set_key(xref, "AP", "null")


def ensure_field_visible(pdf_path: Path) -> bool:
    if field_is_visible(pdf_path):
        return True
    doc = pymupdf.open(pdf_path)
    fill = _pdf_color(FALLBACK_FILL)
    text = _pdf_color(FALLBACK_TEXT)
    for widget in doc[0].widgets():
        if widget.field_name == FIELD_NAME:
            _restyle_field_ink(doc, widget.xref, fill, text)
    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()
    return field_is_visible(pdf_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="page-stack")
    parser.add_argument("out", type=Path, help="path of the sample PDF to write")
    args = parser.parse_args(argv)
    heading_font = resolve_font(HEADING_FONT_CANDIDATES)
    mono_font = resolve_font(MONO_FONT_CANDIDATES)
    render_html_to_pdf(build_sample_html(mono_font), args.out)
    stamp_inter_text(args.out, heading_font)
    add_text_widget(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
