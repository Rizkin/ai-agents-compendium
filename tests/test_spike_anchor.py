"""Seam tests for the C-04 region-anchoring spike."""

import json

import pytest

from compendium.spike_anchor import (
    Y_TOLERANCE,
    Anchor,
    Miss,
    OutlineEntry,
    anchor,
    detect_chrome,
    read_outline,
)
from synthetic_pdf import make_book


def test_outline_leaves_anchor_to_page_and_y(tmp_path):
    pdf = tmp_path / "book.pdf"
    make_book(
        pdf,
        pages=3,
        headings=[
            (0, "Heading A", 100),
            (1, "Heading B", 300),
            (2, "Heading C", 150),
        ],
        outline=[
            ("Heading A", 0, 0, 100),
            ("Heading B", 1, 0, None),
            ("Heading C", 2, 0, None),
        ],
    )
    outline = read_outline(pdf)
    assert [e.title for e in outline] == ["Heading A", "Heading B", "Heading C"]
    assert [e.page for e in outline] == [0, 1, 2]
    assert outline[0].dest_y == 100
    assert outline[1].dest_y is None

    anchors, misses = anchor(pdf, outline)
    assert misses == []
    assert [a.page for a in anchors] == [0, 1, 2]
    for a, expected_y in zip(anchors, (100, 300, 150)):
        assert a.method == "outline"
        assert abs(a.y - expected_y) <= Y_TOLERANCE
    assert [a.leaf_index for a in anchors] == [0, 1, 2]


def test_running_header_repeating_leaf_title_is_not_the_anchor(tmp_path):
    pdf = tmp_path / "book.pdf"
    make_book(
        pdf,
        pages=3,
        header_text="Heading A",
        headings=[(0, "Heading A", 100)],
        outline=[("Heading A", 0, 0, None)],
    )
    outline = read_outline(pdf)
    anchors, misses = anchor(pdf, outline)
    assert misses == []
    assert anchors[0].page == 0
    assert abs(anchors[0].y - 100) <= Y_TOLERANCE


def test_detect_chrome_finds_page_numbers_and_watermark(tmp_path):
    pdf = tmp_path / "book.pdf"
    make_book(pdf, pages=4, watermark="Draft Copy", headings=[(0, "Heading A", 100)])
    chrome = detect_chrome(pdf)
    assert chrome.page_number_lines == frozenset({"1", "2", "3", "4"})
    assert "draft copy" in chrome.watermark_keys


def test_unmatched_leaf_is_a_miss_with_reason(tmp_path):
    pdf = tmp_path / "book.pdf"
    make_book(
        pdf,
        pages=2,
        headings=[(0, "Heading A", 100)],
        outline=[("Heading A", 0, 0, None), ("Heading Z", 0, 0, None)],
    )
    outline = read_outline(pdf)
    anchors, misses = anchor(pdf, outline)
    assert [a.leaf_index for a in anchors] == [0]
    assert misses == [Miss(1, 0, "no_text_match")]


def test_leaf_target_page_out_of_range_is_a_miss(tmp_path):
    pdf = tmp_path / "book.pdf"
    make_book(pdf, pages=2, headings=[(0, "Heading A", 100)])
    outline = [OutlineEntry(level=0, title="Heading A", page=5, dest_y=None)]
    anchors, misses = anchor(pdf, outline)
    assert anchors == []
    assert misses == [Miss(0, 5, "page_out_of_range")]


def test_twenty_page_region_splits_into_pieces_of_eight_or_fewer(tmp_path):
    from compendium.spike_anchor import Region, split_regions

    anchors = [
        Anchor(0, 0, 100.0, "outline"),
        Anchor(1, 20, 100.0, "outline"),
    ]
    regions = split_regions(anchors, page_count=21)
    pieces = [r for r in regions if r.sub_split]
    assert pieces == [
        Region(anchors[0], 7, 0.0, True),
        Region(Anchor(None, 8, 0.0, "page"), 15, 0.0, True),
        Region(Anchor(None, 16, 0.0, "page"), 20, 100.0, True),
    ]
    assert all(r.end_page - r.start.page <= 8 for r in regions)
    tail = regions[-1]
    assert (tail.start, tail.end_page, tail.end_y, tail.sub_split) == (
        anchors[1],
        20,
        0.0,
        False,
    )


def test_close_anchors_stay_one_region_each(tmp_path):
    from compendium.spike_anchor import Anchor, split_regions

    anchors = [
        Anchor(0, 0, 100.0, "outline"),
        Anchor(1, 3, 200.0, "outline"),
    ]
    regions = split_regions(anchors, page_count=5)
    assert [(r.start, r.end_page, r.end_y, r.sub_split) for r in regions] == [
        (anchors[0], 3, 200.0, False),
        (anchors[1], 4, 0.0, False),
    ]


def test_no_outline_goes_to_font_fallback(tmp_path):
    pdf = tmp_path / "book.pdf"
    make_book(pdf, pages=3, headings=[(1, "Heading B", 300)])
    anchors, misses = anchor(pdf, [])
    assert misses == []
    assert [a.page for a in anchors] == [1]
    assert [a.method for a in anchors] == ["font"]
    assert abs(anchors[0].y - 300.0) <= Y_TOLERANCE


def test_no_outline_and_no_standing_heading_gives_page_cuts(tmp_path):
    pdf = tmp_path / "book.pdf"
    make_book(pdf, pages=2)
    anchors, misses = anchor(pdf, [])
    assert misses == []
    assert anchors == [Anchor(None, 0, 0.0, "page"), Anchor(None, 1, 0.0, "page")]


def test_cli_report_is_counts_only(tmp_path):
    from compendium.spike_anchor import main

    pdf = tmp_path / "book.pdf"
    make_book(
        pdf,
        pages=2,
        headings=[(0, "Heading A", 100)],
        outline=[("Heading A", 0, 0, None)],
    )
    out = tmp_path / "report.json"
    rc = main(["--pdf", str(pdf), "--book-id", "book-1", "--out", str(out)])
    assert rc == 0
    data = json.loads(out.read_text())
    assert data == {
        "book_id": "book-1",
        "leaves": 1,
        "anchored": 1,
        "hit_rate": 1.0,
        "method": "outline",
        "misses": [],
    }
    assert "Heading" not in out.read_text()


def test_cli_bad_pdf_exits_1(tmp_path):
    from compendium.spike_anchor import main

    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    out = tmp_path / "report.json"
    rc = main(["--pdf", str(bad), "--book-id", "book-1", "--out", str(out)])
    assert rc == 1
    assert not out.exists()


def test_cli_missing_args_exit_2():
    from compendium.spike_anchor import main

    with pytest.raises(SystemExit) as exc:
        main(["--pdf", "book.pdf"])
    assert exc.value.code == 2
