import pypdfium2 as pdfium
import pytest

from compendium import render
from compendium.render import Block
from compendium.render.theme import PALETTE

RENDER_SCALE = 2

BACKGROUND = (11, 16, 32)
PANELS = (25, 35, 57)
LIME = (199, 255, 56)
CYAN = (56, 219, 255)
CORAL = (255, 102, 138)
VIOLET = (185, 154, 255)
SUPPORTING = (185, 197, 217)

BLOCK_LABELS = (
    "ORIGINAL",
    "ADDED",
    "DELTA",
    "CURRENT STATE",
    "WEB SUPPLEMENT",
    "DATED",
    "PARTIAL",
    "UNVERIFIED",
    "UNRESOLVED",
)


def test_block_rejects_unknown_type():
    with pytest.raises(ValueError):
        Block("IMAGINED", body="Synthetic body for testing.")


def test_block_rejects_original_without_book_and_page():
    with pytest.raises(ValueError):
        Block("ORIGINAL", body="Synthetic body for testing.", book="Example Source Alpha")
    with pytest.raises(ValueError):
        Block("ORIGINAL", body="Synthetic body for testing.", page=42)


def test_block_rejects_current_state_without_url_and_date():
    with pytest.raises(ValueError):
        Block("CURRENT STATE", body="Synthetic body for testing.", url="https://example.invalid/s")
    with pytest.raises(ValueError):
        Block("CURRENT STATE", body="Synthetic body for testing.", date="2026-01-31")


def test_block_rejects_web_supplement_without_urls():
    with pytest.raises(ValueError):
        Block("WEB SUPPLEMENT", body="Synthetic body for testing.", urls=())


def test_label_only_block_rejects_extra_fields():
    with pytest.raises(ValueError):
        Block("DELTA", body="Synthetic body for testing.", book="Example Source Alpha")
    with pytest.raises(ValueError):
        Block("PARTIAL", body="Synthetic body for testing.", date="2026-01-31")
    with pytest.raises(ValueError):
        Block("UNVERIFIED", body="Synthetic body for testing.", urls=("https://example.invalid/c",))


def test_palette_holds_exactly_the_eight_brief_tokens():
    assert PALETTE.background == "#0B1020"
    assert PALETTE.panels == "#192339"
    assert PALETTE.text == "#F4F7FF"
    assert PALETTE.supporting == "#B9C5D9"
    assert PALETTE.lime == "#C7FF38"
    assert PALETTE.cyan == "#38DBFF"
    assert PALETTE.coral == "#FF668A"
    assert PALETTE.violet == "#B99AFF"
    assert len(PALETTE) == 8


@pytest.mark.local
def test_single_block_renders_its_type_label_and_body(tmp_path):
    out = tmp_path / "one.pdf"
    render.blocks([Block("ADDED", body="Synthetic added note for testing.")], out)
    pdf = pdfium.PdfDocument(out)
    text = pdf[0].get_textpage().get_text_range()
    pdf.close()
    assert "ADDED" in text
    assert "Synthetic added note for testing." in text


@pytest.mark.local
def test_original_block_renders_book_and_page(tmp_path):
    out = tmp_path / "original.pdf"
    render.blocks(
        [
            Block(
                "ORIGINAL",
                body="Synthetic claim quoted for testing.",
                book="Example Source Alpha",
                page=42,
            )
        ],
        out,
    )
    pdf = pdfium.PdfDocument(out)
    text = pdf[0].get_textpage().get_text_range()
    pdf.close()
    assert "Example Source Alpha" in text
    assert "42" in text


@pytest.mark.local
def test_current_state_block_renders_url_and_date(tmp_path):
    out = tmp_path / "current-state.pdf"
    render.blocks(
        [
            Block(
                "CURRENT STATE",
                body="Synthetic current-state note for testing.",
                url="https://example.invalid/state",
                date="2026-01-31",
            )
        ],
        out,
    )
    pdf = pdfium.PdfDocument(out)
    text = pdf[0].get_textpage().get_text_range()
    pdf.close()
    assert "https://example.invalid/state" in text
    assert "2026-01-31" in text


@pytest.mark.local
def test_web_supplement_block_renders_all_urls(tmp_path):
    out = tmp_path / "web.pdf"
    render.blocks(
        [
            Block(
                "WEB SUPPLEMENT",
                body="Synthetic web note for testing.",
                urls=("https://example.invalid/a", "https://example.invalid/b"),
            )
        ],
        out,
    )
    pdf = pdfium.PdfDocument(out)
    text = pdf[0].get_textpage().get_text_range()
    pdf.close()
    assert "https://example.invalid/a" in text
    assert "https://example.invalid/b" in text


@pytest.mark.local
def test_label_only_block_page_carries_label_and_body_and_nothing_else(tmp_path):
    out = tmp_path / "delta.pdf"
    body = "Synthetic mechanism change for testing."
    render.blocks([Block("DELTA", body=body)], out)
    pdf = pdfium.PdfDocument(out)
    text = " ".join(pdf[0].get_textpage().get_text_range().split())
    pdf.close()
    assert text == "DELTA " + body


def fixture_blocks():
    return [
        Block(
            "ORIGINAL",
            body="Synthetic claim quoted for testing.",
            book="Example Source Alpha",
            page=42,
        ),
        Block("ADDED", body="Synthetic added note for testing."),
        Block("DELTA", body="Synthetic mechanism change for testing."),
        Block(
            "CURRENT STATE",
            body="Synthetic current-state note for testing.",
            url="https://example.invalid/state",
            date="2026-01-31",
        ),
        Block(
            "WEB SUPPLEMENT",
            body="Synthetic web note for testing.",
            urls=("https://example.invalid/a", "https://example.invalid/b"),
        ),
        Block("DATED", body="Synthetic dated note for testing."),
        Block("PARTIAL", body="Synthetic partial note for testing."),
        Block("UNVERIFIED", body="Synthetic unverified note for testing."),
        Block("UNRESOLVED", body="Synthetic unresolved note for testing."),
    ]


def colour_present(image, rgb, tol=3):
    counts = image.getcolors(maxcolors=1 << 24)
    return any(all(abs(c - v) <= tol for c, v in zip(colour, rgb)) for _, colour in counts)


BLOCK_ACCENTS = {
    "ORIGINAL": SUPPORTING,
    "ADDED": VIOLET,
    "DELTA": VIOLET,
    "CURRENT STATE": CYAN,
    "WEB SUPPLEMENT": CYAN,
    "DATED": SUPPORTING,
    "PARTIAL": CORAL,
    "UNVERIFIED": CORAL,
    "UNRESOLVED": CORAL,
}


@pytest.mark.local
@pytest.mark.parametrize("block_type", sorted(BLOCK_ACCENTS))
def test_each_block_type_prints_its_own_accent(tmp_path, block_type):
    block = next(b for b in fixture_blocks() if b.block_type == block_type)
    out = tmp_path / "accent.pdf"
    render.blocks([block], out)
    pdf = pdfium.PdfDocument(out)
    image = pdf[0].render(scale=RENDER_SCALE).to_pil().convert("RGB")
    pdf.close()
    assert colour_present(image, BLOCK_ACCENTS[block_type]), (
        f"{block_type} accent missing from its own rendered block"
    )


@pytest.mark.local
def test_blocks_renders_all_nine_types_with_labels_fields_and_palette(tmp_path):
    out = tmp_path / "blocks.pdf"
    render.blocks(fixture_blocks(), out)
    pdf = pdfium.PdfDocument(out)
    page = pdf[0]
    width, height = page.get_size()
    assert (width, height) == pytest.approx((612, 792), abs=0.5)
    text = page.get_textpage().get_text_range()
    for label in BLOCK_LABELS:
        assert label in text, f"block label {label!r} missing from text layer"
    for field_value in (
        "Example Source Alpha",
        "42",
        "https://example.invalid/state",
        "2026-01-31",
        "https://example.invalid/a",
        "https://example.invalid/b",
    ):
        assert field_value in text, f"required field {field_value!r} missing from text layer"
    image = page.render(scale=RENDER_SCALE).to_pil().convert("RGB")
    corners = (
        image.getpixel((0, 0)),
        image.getpixel((image.width - 1, 0)),
        image.getpixel((0, image.height - 1)),
        image.getpixel((image.width - 1, image.height - 1)),
    )
    assert corners == (BACKGROUND, BACKGROUND, BACKGROUND, BACKGROUND)
    assert colour_present(image, PANELS), "panel fill missing from rendered page"
    assert colour_present(image, SUPPORTING), "supporting accent missing from rendered page"
    assert colour_present(image, CYAN), "cyan accent missing from rendered page"
    assert colour_present(image, VIOLET), "violet accent missing from rendered page"
    assert colour_present(image, CORAL), "coral accent missing from rendered page"
    assert not colour_present(image, LIME), "lime must stay reserved for one next action per page"
    pdf.close()
