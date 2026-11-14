"""Spike: anchor PDF outline leaves to (page, y) positions; C-04."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from pypdf import PdfReader

Y_TOLERANCE = 15.0


@dataclass
class OutlineEntry:
    level: int
    title: str
    page: int
    dest_y: float | None


@dataclass
class Anchor:
    leaf_index: int
    page: int
    y: float
    method: str


@dataclass
class Miss:
    leaf_index: int
    target_page: int
    reason: str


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
    with_lines = _lines_per_page(pdf_path)
    for leaf_index, entry in enumerate(outline):
        placed = _place_leaf(with_lines, page_height, entry)
        if placed is None:
            misses.append(Miss(leaf_index, entry.page, "no_text_match"))
        else:
            page, y = placed
            anchors.append(Anchor(leaf_index, page, y, "outline"))
    return anchors, misses


def _lines_per_page(pdf_path):
    import pdfplumber

    out = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            lines = []
            for line in page.extract_text_lines():
                lines.append(
                    {
                        "text": line["text"],
                        "norm": _norm(line["text"]),
                        "top": float(line["top"]),
                    }
                )
            out.append(lines)
    return out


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
            if ratio < 0.85:
                continue
            score = (ratio, page == target)
            if best is None or score > best[0]:
                best = (score, page, line["top"])
    if best is None:
        return None
    return best[1], best[2]


def split_regions(anchors, page_count, max_pages=8):
    """Cut the anchored span into regions of at most max_pages pages."""
    raise NotImplementedError


def detect_chrome(pdf_path):
    """Find the repeated page furniture: headers, footers, page numbers, watermarks."""
    raise NotImplementedError
