"""C-10 regions: plan ranges plus fill rules, coverage counts, and the gate.

Plan pages are 1-based PDF pages (spec section 2); regions carry 0-based page
indexes with y spans at the page top (ADR 0002: no outline anchoring). A
region is keep or remove, never both, and every page of a book lands in
exactly one region or the gate fails.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from compendium.config import gate_path
from compendium.registry import sha256_file, watermark_hits

GATE_TASK = "C-10"


@dataclass(frozen=True)
class PlanRange:
    book_id: str
    first_page: int
    last_page: int
    kind: str
    chapter: int | None
    label: str


@dataclass(frozen=True)
class Region:
    id: str
    book: str
    chapter: int | None
    title: str
    start: dict
    end: dict
    page_count: int
    flags: list
    disposition: str
    method: str


def load_plan(path: Path) -> list[PlanRange]:
    payload = json.loads(Path(path).read_text())
    return [
        PlanRange(
            book_id=entry["book_id"],
            first_page=r["first_page"],
            last_page=r["last_page"],
            kind=r["kind"],
            chapter=r.get("chapter"),
            label=r.get("label", ""),
        )
        for entry in payload.get("books", [])
        for r in entry.get("ranges", [])
    ]


def build_regions(records, plan: list[PlanRange]) -> list[Region]:
    plan_by_book: dict[str, list[PlanRange]] = {}
    for entry in plan:
        plan_by_book.setdefault(entry.book_id, []).append(entry)
    regions = []
    for record in records:
        spans = _plan_spans(record, plan_by_book.get(record.book_id, []))
        spans += _rule_fills(record.page_count, spans)
        spans.sort(key=lambda s: (s[0], s[1]))
        textless = _textless_pages(record)
        for i, (start, end, extra) in enumerate(spans, 1):
            flags = list(extra["flags"])
            if all(textless.get(p, True) for p in range(start, end + 1)):
                flags.append("blank")
            regions.append(
                Region(
                    id=f"{record.book_id}-r{i:03d}",
                    book=record.book_id,
                    chapter=extra["chapter"],
                    title=extra["title"],
                    start={"page": start, "y": 0.0},
                    end={"page": end, "y": 0.0},
                    page_count=end - start + 1,
                    flags=flags,
                    disposition=extra["disposition"],
                    method=extra["method"],
                )
            )
    return regions


def _plan_spans(record, entries: list[PlanRange]) -> list[tuple[int, int, dict]]:
    if not entries:
        return [
            (
                0,
                record.page_count - 1,
                {
                    "chapter": None,
                    "title": "",
                    "flags": ["unplanned"],
                    "disposition": "remove",
                    "method": "rule",
                },
            )
        ]
    spans = []
    for entry in entries:
        start = max(entry.first_page - 1, 0)
        end = min(entry.last_page, record.page_count) - 1
        if end < start:
            continue
        flags = ["out_of_range"] if entry.last_page > record.page_count else []
        spans.append(
            (
                start,
                end,
                {
                    "chapter": entry.chapter,
                    "title": entry.label,
                    "flags": flags,
                    "disposition": "keep" if entry.kind == "chapter" else "remove",
                    "method": "plan",
                },
            )
        )
    return spans


def _rule_fills(page_count: int, spans: list[tuple[int, int, dict]]) -> list[tuple[int, int, dict]]:
    covered: set[int] = set()
    for start, end, _ in spans:
        covered.update(range(start, end + 1))
    runs = []
    run_start = None
    for page in range(page_count):
        if page in covered:
            if run_start is not None:
                runs.append((run_start, page - 1))
                run_start = None
        elif run_start is None:
            run_start = page
    if run_start is not None:
        runs.append((run_start, page_count - 1))
    return [
        (
            a,
            b,
            {
                "chapter": None,
                "title": "",
                "flags": ["rule_filled"],
                "disposition": "remove",
                "method": "rule",
            },
        )
        for a, b in runs
    ]


def _textless_pages(record) -> dict[int, bool]:
    import pymupdf

    with pymupdf.open(record.working_path) as doc:
        return {i: not page.get_text().strip() for i, page in enumerate(doc)}


def check_coverage(records, regions) -> dict:
    by_book = {r.book_id: r for r in records}
    counts = {
        "books": len(records),
        "pages": sum(r.page_count for r in records),
        "regions": len(regions),
        "kept_pages": 0,
        "removed_pages": 0,
        "uncovered_pages": 0,
        "overlap_pages": 0,
        "redactions": sum(r.redaction_count for r in records),
        "original_hash_changes": 0,
        "watermark_hits_working": 0,
    }
    coverage: dict[str, list[int]] = {
        book_id: [0] * record.page_count for book_id, record in by_book.items()
    }
    for region in regions:
        if region.book not in coverage:
            raise ValueError(f"region names unknown book: {region.book}")
        key = "kept_pages" if region.disposition == "keep" else "removed_pages"
        counts[key] += region.page_count
        for page in range(region.start["page"], region.end["page"] + 1):
            coverage[region.book][page] += 1
    for book_id, record in by_book.items():
        cov = coverage[book_id]
        counts["uncovered_pages"] += cov.count(0)
        counts["overlap_pages"] += sum(1 for c in cov if c > 1)
        if sha256_file(Path(record.original_path)) != record.sha256_original:
            counts["original_hash_changes"] += 1
        counts["watermark_hits_working"] += watermark_hits(Path(record.working_path))
    return counts


def write_gate(counts: dict) -> Path:
    clean = (
        counts["books"] > 0
        and counts["uncovered_pages"] == 0
        and counts["overlap_pages"] == 0
        and counts["original_hash_changes"] == 0
    )
    path = gate_path(GATE_TASK)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "task_id": GATE_TASK,
                "status": "PASS" if clean else "FAIL",
                "counts": counts,
                "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            },
        )
        + "\n"
    )
    return path
