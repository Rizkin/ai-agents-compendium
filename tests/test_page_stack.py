from pathlib import Path

import pymupdf
import pypdfium2 as pdfium
import pytest

from compendium import page_stack
from compendium.page_stack import (
    FALLBACK_FILL,
    FALLBACK_TEXT,
    FIELD_NAME,
    FIELD_RECT,
    MIN_TEXT_PIXELS,
    add_text_widget,
    ensure_field_visible,
    field_is_visible,
    fill_field,
    main,
    text_contrast_pixels,
)

DARK = (11, 16, 32)
DARK_FILL = tuple(v / 255 for v in DARK)
RENDER_SCALE = 2


def dark_fixture(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(page.rect, fill=DARK_FILL, color=None)
    out = tmp_path / "dark-fixture.pdf"
    doc.save(out)
    doc.close()
    return out


def field_crop(image):
    left, top, right, bottom = (int(v * RENDER_SCALE) for v in (*FIELD_RECT, ))
    return image.crop((left, top, right, bottom))


def test_resolve_font_falls_back_to_dejavu():
    candidates = (
        (Path("/nonexistent/JetBrainsMono-Regular.ttf"), "JetBrains Mono"),
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"), "DejaVu Sans Mono"),
    )
    assert page_stack.resolve_font(candidates) == (candidates[1][0], candidates[1][1])


def test_resolve_font_raises_when_no_candidate_exists():
    missing = ((Path("/nonexistent/nowhere.ttf"), "Missing"),)
    with pytest.raises(page_stack.FontNotFoundError):
        page_stack.resolve_font(missing)


def test_main_raises_before_writing_pdf_when_no_font_exists(tmp_path, monkeypatch):
    missing = ((Path("/nonexistent/nowhere.ttf"), "Missing"),)
    monkeypatch.setattr(page_stack, "HEADING_FONT_CANDIDATES", missing)
    monkeypatch.setattr(page_stack, "MONO_FONT_CANDIDATES", missing)
    out = tmp_path / "sample.pdf"
    with pytest.raises(page_stack.FontNotFoundError):
        main([str(out)])
    assert not out.exists()


@pytest.mark.local
def test_sample_pdf_falls_back_to_dejavu_when_preferred_fonts_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        page_stack,
        "HEADING_FONT_CANDIDATES",
        (
            (Path("/nonexistent/Inter-Regular.otf"), "Inter"),
            (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), "DejaVu Sans"),
        ),
    )
    monkeypatch.setattr(
        page_stack,
        "MONO_FONT_CANDIDATES",
        (
            (Path("/nonexistent/JetBrainsMono-Regular.ttf"), "JetBrains Mono"),
            (Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"), "DejaVu Sans Mono"),
        ),
    )
    out = tmp_path / "sample.pdf"
    assert main([str(out)]) == 0
    doc = pymupdf.open(out)
    names = [info[3] for info in doc[0].get_fonts()]
    assert any("DejaVu" in name for name in names), names
    doc.close()


@pytest.mark.local
def test_sample_pdf_embeds_fonts_and_diagram_label(tmp_path):
    out = tmp_path / "sample.pdf"
    assert main([str(out)]) == 0
    doc = pymupdf.open(out)
    text = doc[0].get_text().lower()
    assert "page-stack probe" in text
    for label in ("ingest", "forge", "proof"):
        assert label in text, f"diagram label {label!r} missing from text layer"
    names = [info[3] for info in doc[0].get_fonts()]
    if not page_stack.HEADING_FONT_CANDIDATES[0][0].exists():
        pytest.skip("Inter not installed on this host; heading falls back to DejaVu Sans")
    assert any("Inter" in name for name in names), names
    assert any("JetBrains" in name or "DejaVu" in name for name in names), names
    doc.close()


@pytest.mark.local
def test_sample_pdf_background_reaches_every_edge(tmp_path):
    out = tmp_path / "sample.pdf"
    assert main([str(out)]) == 0
    pdf = pdfium.PdfDocument(out)
    page = pdf[0]
    width, height = page.get_size()
    assert (width, height) == pytest.approx((612, 792), abs=0.5)
    image = page.render(scale=2).to_pil().convert("RGB")
    assert image.getpixel((0, 0)) == DARK
    assert image.getpixel((image.width - 1, 0)) == DARK
    assert image.getpixel((0, image.height - 1)) == DARK
    assert image.getpixel((image.width - 1, image.height - 1)) == DARK


@pytest.mark.local
def test_diagram_region_background_is_page_colour(tmp_path):
    out = tmp_path / "sample.pdf"
    assert main([str(out)]) == 0
    pdf = pdfium.PdfDocument(out)
    image = pdf[0].render(scale=RENDER_SCALE).to_pil().convert("RGB")
    pdf.close()
    diagram = image.crop((int(60 * RENDER_SCALE), int(90 * RENDER_SCALE), int(552 * RENDER_SCALE), int(300 * RENDER_SCALE)))
    colors = diagram.getcolors(maxcolors=1 << 16)
    assert colors is not None
    dominant = max(colors, key=lambda entry: entry[0])[1]
    assert all(abs(channel - v) <= 6 for channel, v in zip(dominant, DARK))
    assert [entry for entry in colors if min(entry[1]) >= 248] == []


@pytest.mark.local
def test_heading_text_does_not_overlap_diagram(tmp_path):
    out = tmp_path / "sample.pdf"
    assert main([str(out)]) == 0
    doc = pymupdf.open(out)
    page = doc[0]
    heading = pymupdf.Rect()
    diagram = pymupdf.Rect()
    for block in page.get_text("blocks"):
        if "page-stack probe" in block[4]:
            heading |= pymupdf.Rect(block[:4])
    for drawing in page.get_drawings():
        rect = drawing["rect"]
        if rect.x0 <= 0 and rect.x1 >= page.rect.width:
            continue
        diagram |= rect
    doc.close()
    assert not heading.is_empty
    assert not diagram.is_empty
    assert not heading.intersects(diagram)


@pytest.mark.local
def test_sample_pdf_has_text_widget(tmp_path):
    out = tmp_path / "sample.pdf"
    main([str(out)])
    doc = pymupdf.open(out)
    widgets = list(doc[0].widgets())
    assert len(widgets) == 1
    assert widgets[0].field_type_string == "Text"
    assert widgets[0].field_name == "sample_field"


def restyle_widget(pdf_path, fill, text_color, border_color=None):
    doc = pymupdf.open(pdf_path)
    for widget in doc[0].widgets():
        if widget.field_name == FIELD_NAME:
            widget.fill_color = fill
            widget.text_color = text_color
            widget.border_color = border_color if border_color is not None else text_color
            widget.update()
    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()


@pytest.mark.local
def test_typed_text_needs_contrast_against_fill(tmp_path):
    # regression: crop-extrema passed on border-supplied dark pixels even when
    # the typed value itself had far too little contrast with the fill
    out = dark_fixture(tmp_path)
    add_text_widget(out)
    restyle_widget(out, FALLBACK_FILL, (0.45, 0.47, 0.52), FALLBACK_TEXT)
    fill_field(out, "A1")
    assert field_is_visible(out) is False


def force_dark_ink(pdf_path):
    doc = pymupdf.open(pdf_path)
    (widget,) = [w for w in doc[0].widgets() if w.field_name == FIELD_NAME]
    dark = "0.043 0.063 0.125"
    doc.xref_set_key(widget.xref, "MK", f"<</BC[{dark}]/BG[{dark}]>>")
    doc.xref_set_key(widget.xref, "DA", pymupdf.get_pdf_str(f"{dark} rg /Helv 10 Tf"))
    doc.xref_set_key(widget.xref, "AP", "null")
    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()


@pytest.mark.local
def test_widget_fallback_restores_visibility(tmp_path):
    out = dark_fixture(tmp_path)
    add_text_widget(out)
    fill_field(out, "A1")
    force_dark_ink(out)
    assert field_is_visible(out) is False
    assert ensure_field_visible(out) is True
    assert text_contrast_pixels(out) >= MIN_TEXT_PIXELS


@pytest.mark.local
def test_typed_value_meets_contrast_after_fill(tmp_path):
    out = dark_fixture(tmp_path)
    add_text_widget(out)
    fill_field(out, "A1")
    doc = pymupdf.open(out)
    (widget,) = doc[0].widgets()
    assert widget.field_value == "A1"
    doc.close()
    assert field_is_visible(out) is True
    assert text_contrast_pixels(out) >= MIN_TEXT_PIXELS
