"""Spike: anchor PDF outline leaves to (page, y) positions; C-04."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

from pypdf import PdfReader
from pypdf.errors import PdfReadError

Y_TOLERANCE = 15.0
MATCH_RATIO = 0.9
HEADING_MIN_DELTA = 2.0
HEADER_BAND_PT = 60.0
FOOTER_BAND_PT = 60.0
CHROME_SHARE = 0.5
PAGE_NUMBER_RE = re.compile(r"^(?:\d+|[ivxlcdm]+)$")


@dataclass
class OutlineEntry:
    level: int
    title: str
    page: int
    dest_y: float | None


@dataclass
class Anchor:
    leaf_index: int | None
    page: int
    y: float
    method: str


@dataclass
class Miss:
    leaf_index: int
    target_page: int
    reason: str


@dataclass
class PageChrome:
    header_band: tuple[float, float]
    footer_band: tuple[float, float]
    header_keys: frozenset[str]
    footer_keys: frozenset[str]
    page_number_lines: frozenset[str]
    watermark_keys: frozenset[str]


@dataclass
class Region:
    start: Anchor
    end_page: int
    end_y: float
    sub_split: bool


def _norm(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _dest_top(node):
    arr = getattr(node, "dest_array", None)
    if arr and len(arr) >= 4 and arr[1] == "/XYZ":
        try:
            return float(arr[3])
        except (TypeError, ValueError):
            return None
    return None


def read_outline(pdf_path):
    """Read the PDF bookmark tree into flat OutlineEntry leaves; pages are 0-based."""
    reader = PdfReader(str(pdf_path))
    heights = [float(page.mediabox.height) for page in reader.pages]
    entries: list[OutlineEntry] = []
    _walk(reader.outline, 0, reader, heights, entries)
    return entries


def _walk(nodes, level, reader, heights, entries):
    for node in nodes:
        if isinstance(node, list):
            _walk(node, level + 1, reader, heights, entries)
        else:
            page = reader.get_destination_page_number(node)
            top = _dest_top(node)
            dest_y = heights[page] - top if top is not None else None
            entries.append(OutlineEntry(level, node.title or "", page, dest_y))


def anchor(pdf_path, outline):
    """Anchor each outline leaf to a (page, y); returns (anchors, misses)."""
    reader = PdfReader(str(pdf_path))
    page_height = float(reader.pages[0].mediabox.height)
    anchors: list[Anchor] = []
    misses: list[Miss] = []
    heights, pages = _lines_per_page(pdf_path)
    chrome = _detect_chrome(heights, pages)
    visible = _visible_lines(pages, heights, chrome)
    if not outline:
        return _fallback_anchors(visible), []
    for leaf_index, entry in enumerate(outline):
        placed = _place_leaf(visible, page_height, entry)
        if placed is None:
            reason = (
                "page_out_of_range" if not 0 <= entry.page < len(visible) else "no_text_match"
            )
            misses.append(Miss(leaf_index, entry.page, reason))
        else:
            page, y = placed
            anchors.append(Anchor(leaf_index, page, y, "outline"))
    return anchors, misses


def _visible_lines(pages, heights, chrome):
    blocked_global = chrome.page_number_lines | chrome.watermark_keys
    visible = []
    for lines, height in zip(pages, heights, strict=True):
        footer_top = height - FOOTER_BAND_PT
        visible.append(
            [
                line
                for line in lines
                if line["norm"] not in blocked_global
                and not (
                    line["top"] <= HEADER_BAND_PT
                    and line["norm"] in chrome.header_keys
                )
                and not (
                    line["top"] >= footer_top
                    and line["norm"] in chrome.footer_keys
                )
            ]
        )
    return visible


def _fallback_anchors(visible):
    sizes = Counter(line["size"] for lines in visible for line in lines)
    if not sizes:
        return []
    body_size = sizes.most_common(1)[0][0]
    anchors = []
    for page, lines in enumerate(visible):
        for line in lines:
            if line["size"] >= body_size + HEADING_MIN_DELTA:
                anchors.append(Anchor(None, page, line["top"], "font"))
    if anchors:
        return anchors
    return [Anchor(None, page, 0.0, "page") for page in range(len(visible))]


def _lines_per_page(pdf_path):
    import pdfplumber

    heights = []
    out = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            heights.append(float(page.height))
            lines = []
            for line in page.extract_text_lines():
                sizes = Counter(round(char["size"], 1) for char in line["chars"])
                lines.append(
                    {
                        "text": line["text"],
                        "norm": _norm(line["text"]),
                        "top": float(line["top"]),
                        "size": sizes.most_common(1)[0][0],
                    }
                )
            out.append(lines)
    return heights, out


def detect_chrome(pdf_path):
    """Find the repeated page furniture: headers, footers, page numbers, watermarks."""
    heights, pages = _lines_per_page(pdf_path)
    return _detect_chrome(heights, pages)


def _detect_chrome(heights, pages):
    page_count = len(pages)
    if page_count == 0:
        return PageChrome(
            (0.0, HEADER_BAND_PT),
            (0.0, FOOTER_BAND_PT),
            frozenset(),
            frozenset(),
            frozenset(),
            frozenset(),
        )
    header_counts: Counter[str] = Counter()
    footer_counts: Counter[str] = Counter()
    number_counts: Counter[str] = Counter()
    body_counts: Counter[str] = Counter()
    for lines, height in zip(pages, heights, strict=True):
        footer_top = height - FOOTER_BAND_PT
        for line in lines:
            if line["top"] <= HEADER_BAND_PT:
                header_counts[line["norm"]] += 1
            elif line["top"] >= footer_top:
                footer_counts[line["norm"]] += 1
                if PAGE_NUMBER_RE.match(line["norm"]):
                    number_counts[line["norm"]] += 1
            else:
                body_counts[line["norm"]] += 1
    threshold = max(2.0, CHROME_SHARE * page_count)
    header_keys = frozenset(k for k, n in header_counts.items() if n >= threshold)
    footer_keys = frozenset(k for k, n in footer_counts.items() if n >= threshold)
    number_pages = sum(number_counts.values())
    page_number_lines = (
        frozenset(number_counts) if number_pages >= threshold else frozenset()
    )
    watermark_keys = frozenset(k for k, n in body_counts.items() if n >= threshold)
    return PageChrome(
        (0.0, HEADER_BAND_PT),
        (heights[0] - FOOTER_BAND_PT, heights[0]),
        header_keys,
        footer_keys,
        page_number_lines,
        watermark_keys,
    )


def _place_leaf(with_lines, page_height, entry):
    page_count = len(with_lines)
    target = entry.page
    if not 0 <= target < page_count:
        return None
    candidates = [p for p in (target, target - 1, target + 1) if 0 <= p < page_count]
    wanted = _norm(entry.title)
    best = None
    for page in candidates:
        for line in with_lines[page]:
            ratio = SequenceMatcher(None, wanted, line["norm"]).ratio()
            if ratio < MATCH_RATIO:
                continue
            score = (wanted == line["norm"], ratio, page == target)
            if best is None or score > best[0]:
                best = (score, page, line["top"])
    if best is None:
        return None
    return best[1], best[2]


def split_regions(anchors, page_count, max_pages=8):
    """Cut the anchored span into regions of at most max_pages pages."""
    bounds = []
    for i, start in enumerate(anchors):
        if i + 1 < len(anchors):
            bounds.append((start, anchors[i + 1].page, anchors[i + 1].y))
        else:
            bounds.append((start, page_count - 1, 0.0))
    regions: list[Region] = []
    for start, end_page, end_y in bounds:
        if end_page - start.page <= max_pages:
            regions.append(Region(start, end_page, end_y, False))
            continue
        chunks = []
        page = start.page
        while page <= end_page:
            last = min(page + max_pages - 1, end_page)
            chunks.append((page, last))
            page = last + 1
        for j, (first, last) in enumerate(chunks):
            piece_start = start if j == 0 else Anchor(None, first, 0.0, "page")
            if last == end_page:
                regions.append(Region(piece_start, end_page, end_y, True))
            else:
                regions.append(Region(piece_start, last, 0.0, True))
    return regions


def main(argv=None):
    """CLI: write a counts-only anchoring report for one PDF."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--book-id", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        outline = read_outline(args.pdf)
        anchors, misses = anchor(args.pdf, outline)
    except (PdfReadError, OSError, ValueError) as exc:
        print(f"pdf error: {type(exc).__name__}", file=sys.stderr)
        return 1
    leaves = len(outline)
    method = "outline" if leaves else "page"
    report = {
        "book_id": args.book_id,
        "leaves": leaves,
        "anchored": len(anchors),
        "hit_rate": len(anchors) / leaves if leaves else 0.0,
        "method": method,
        "misses": [
            {"leaf_index": m.leaf_index, "target_page": m.target_page, "reason": m.reason}
            for m in misses
        ],
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
