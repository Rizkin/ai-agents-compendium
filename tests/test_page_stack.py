import pymupdf
import pypdfium2 as pdfium
import pytest

from compendium.page_stack import main

DARK = (11, 16, 32)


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
