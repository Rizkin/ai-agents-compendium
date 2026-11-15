import json
from dataclasses import asdict

from compendium.config import read_gate
from compendium.regions import (
    PlanRange,
    Region,
    build_regions,
    check_coverage,
    load_plan,
    write_gate,
)
from compendium.registry import register
from synthetic_pdf import build_registry_book

FIVE = [
    PlanRange("book-a", 1, 2, "chapter", 1, "chapter one"),
    PlanRange("book-a", 4, 5, "chapter", 2, "chapter two"),
]


def make_record(tmp_path, data_root_, name="book-a", pages=5, blank_pages=()):
    sources = tmp_path / f"src-{name}"
    sources.mkdir(exist_ok=True)
    build_registry_book(
        sources / f"{name}.pdf", page_count=pages, blank_pages=blank_pages
    )
    work = data_root_ / "working"
    work.mkdir(parents=True, exist_ok=True)
    records = register([sources / f"{name}.pdf"], work)
    return records[0]


def pages_of(regions):
    return [region.page_count for region in regions]


def test_gap_is_rule_filled_and_coverage_is_exact(tmp_path, data_root):
    record = make_record(tmp_path, data_root)

    regions = build_regions([record], FIVE)

    assert sum(pages_of(regions)) == 5
    assert len(regions) == 3
    rule = [r for r in regions if "rule_filled" in r.flags]
    assert len(rule) == 1
    assert rule[0].page_count == 1
    assert rule[0].disposition == "remove"
    assert rule[0].method == "rule"
    assert rule[0].start == {"page": 2, "y": 0.0}
    assert rule[0].end == {"page": 2, "y": 0.0}

    counts = check_coverage([record], regions)
    assert counts["uncovered_pages"] == 0
    assert counts["overlap_pages"] == 0
    assert counts["kept_pages"] == 4
    assert counts["removed_pages"] == 1
    assert counts["regions"] == 3
    assert counts["pages"] == 5


def test_plan_regions_carry_chapter_title_and_spans(tmp_path, data_root):
    record = make_record(tmp_path, data_root)

    regions = build_regions([record], FIVE)

    plan_regions = [r for r in regions if r.method == "plan"]
    assert [r.disposition for r in plan_regions] == ["keep", "keep"]
    assert [r.chapter for r in plan_regions] == [1, 2]
    assert [r.title for r in plan_regions] == ["chapter one", "chapter two"]
    assert plan_regions[0].start == {"page": 0, "y": 0.0}
    assert plan_regions[0].end == {"page": 1, "y": 0.0}
    assert [r.id for r in sorted(regions, key=lambda r: r.start["page"])] == [
        "book-a-r001",
        "book-a-r002",
        "book-a-r003",
    ]


def test_overlapping_plan_ranges_fail_the_gate(tmp_path, data_root):
    record = make_record(tmp_path, data_root, name="book-b", pages=4)
    plan = [
        PlanRange("book-b", 1, 2, "chapter", 1, "one"),
        PlanRange("book-b", 2, 3, "chapter", 2, "two"),
    ]

    regions = build_regions([record], plan)
    counts = check_coverage([record], regions)
    write_gate(counts)

    assert counts["overlap_pages"] == 1
    assert counts["uncovered_pages"] == 0
    assert read_gate("C-10").status == "FAIL"


def test_unplanned_book_becomes_one_removed_region(tmp_path, data_root):
    record = make_record(tmp_path, data_root, name="book-c", pages=3)

    regions = build_regions([record], [])

    assert len(regions) == 1
    assert regions[0].page_count == 3
    assert regions[0].flags == ["unplanned"]
    assert regions[0].disposition == "remove"
    assert regions[0].method == "rule"


def test_range_past_page_count_is_clipped_and_flagged(tmp_path, data_root):
    record = make_record(tmp_path, data_root, name="book-d", pages=5)
    plan = [PlanRange("book-d", 2, 99, "chapter", 1, "rest")]

    regions = build_regions([record], plan)
    counts = check_coverage([record], regions)

    assert len(regions) == 2
    clipped = [r for r in regions if "out_of_range" in r.flags]
    assert len(clipped) == 1
    assert clipped[0].page_count == 4
    assert clipped[0].start["page"] == 1
    assert counts["uncovered_pages"] == 0


def test_blank_page_is_flagged(tmp_path, data_root):
    record = make_record(tmp_path, data_root, name="book-e", pages=3, blank_pages={1})
    plan = [PlanRange("book-e", 2, 2, "chapter", 1, "blank page")]

    regions = build_regions([record], plan)

    blanks = [r for r in regions if r.flags == ["blank"]]
    assert len(blanks) == 1
    assert blanks[0].page_count == 1
    assert blanks[0].disposition == "keep"


def test_region_starting_on_blank_page_is_flagged(tmp_path, data_root):
    record = make_record(tmp_path, data_root, name="book-f", pages=3, blank_pages={0})
    plan = [PlanRange("book-f", 1, 3, "chapter", 1, "starts blank")]

    regions = build_regions([record], plan)

    assert len(regions) == 1
    assert regions[0].flags == ["blank"]
    assert regions[0].page_count == 3
    assert regions[0].disposition == "keep"


def test_region_starting_on_text_page_is_not_blank(tmp_path, data_root):
    record = make_record(tmp_path, data_root, name="book-g", pages=3, blank_pages={2})
    plan = [PlanRange("book-g", 1, 3, "chapter", 1, "ends blank")]

    regions = build_regions([record], plan)

    assert regions[0].flags == []


def test_load_plan_reads_plan_json(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text(
        json.dumps(
            {
                "books": [
                    {
                        "book_id": "book-a",
                        "ranges": [
                            {
                                "first_page": 1,
                                "last_page": 2,
                                "kind": "chapter",
                                "chapter": 1,
                                "label": "chapter one",
                            },
                            {
                                "first_page": 3,
                                "last_page": 5,
                                "kind": "remove",
                                "chapter": None,
                                "label": "index",
                            },
                        ],
                    }
                ]
            }
        )
    )

    plan = load_plan(path)

    assert plan == [
        PlanRange("book-a", 1, 2, "chapter", 1, "chapter one"),
        PlanRange("book-a", 3, 5, "remove", None, "index"),
    ]


def test_gate_file_has_task_status_counts_timestamp(data_root):
    counts = check_coverage([], [])
    path = write_gate(counts)

    payload = json.loads(path.read_text())
    assert path == data_root / "gates" / "C-10.json"
    assert payload["task_id"] == "C-10"
    assert payload["status"] == "FAIL"
    assert payload["counts"]["books"] == 0
    assert payload["timestamp"]


def test_region_survives_json_round_trip(tmp_path, data_root):
    record = make_record(tmp_path, data_root)
    regions = build_regions([record], FIVE)

    revived = [Region(**asdict(r)) for r in regions]
    assert revived == regions
