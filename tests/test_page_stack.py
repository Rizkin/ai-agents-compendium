from pathlib import Path

import pymupdf
import pypdfium2 as pdfium
import pytest

from compendium.page_stack import (
    FIELD_NAME,
    FIELD_RECT,
    add_text_widget,
    ensure_field_visible,
    field_is_visible,
    fill_field,
    main,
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


def test_mono_font_falls_back_to_dejavu(monkeypatch):
    from compendium.page_stack import DEJAVU_MONO_FONT_PATH, select_mono_font_path

    monkeypatch.setattr(
        "compendium.page_stack.JETBRAINS_FONT_PATH",
        Path("/nonexistent/JetBrainsMono-Regular.ttf"),
    )
    assert select_mono_font_path() == DEJAVU_MONO_FONT_PATH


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
def test_sample_pdf_has_text_widget(tmp_path):
    out = tmp_path / "sample.pdf"
    main([str(out)])
    doc = pymupdf.open(out)
    widgets = list(doc[0].widgets())
    assert len(widgets) == 1
    assert widgets[0].field_type_string == "Text"
    assert widgets[0].field_name == "sample_field"


@pytest.mark.local
def test_typed_value_visible_after_fill(tmp_path):
    out = dark_fixture(tmp_path)
    add_text_widget(out)
    fill_field(out, "A1")
    doc = pymupdf.open(out)
    (widget,) = doc[0].widgets()
    assert widget.field_value == "A1"
    doc.close()
    pdf = pdfium.PdfDocument(out)
    pdf.init_forms()
    page = pdf[0]
    image = page.render(scale=RENDER_SCALE, may_draw_forms=True).to_pil().convert("RGB")
    crop = field_crop(image).convert("L")
    dark, light = crop.getextrema()
    assert dark < 80
    assert light > 200


def restyle_widget(pdf_path, fill, text_color):
    doc = pymupdf.open(pdf_path)
    for widget in doc[0].widgets():
        if widget.field_name == FIELD_NAME:
            widget.fill_color = fill
            widget.text_color = text_color
            widget.update()
    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()


@pytest.mark.local
def test_widget_fallback_restores_visibility(tmp_path):
    out = dark_fixture(tmp_path)
    add_text_widget(out)
    restyle_widget(out, DARK_FILL, DARK_FILL)
    assert field_is_visible(out) is False
    assert ensure_field_visible(out) is True
    pdf = pdfium.PdfDocument(out)
    pdf.init_forms()
    image = pdf[0].render(scale=RENDER_SCALE, may_draw_forms=True).to_pil().convert("L")
    dark, light = field_crop(image).getextrema()
    assert light > 200
    assert dark < 80
