import json
import os
from pathlib import Path

import pymupdf
import pytest

from compendium.config import read_gate
from compendium.regions import PlanRange, build_regions, check_coverage, write_gate
from compendium.registry import RegistryConflict, main, register, sha256_file
from synthetic_pdf import WATERMARK_TEXT, build_registry_book

PAGE_COUNTS = {"alpha-notes": 5, "beta-guide": 4, "gamma-book": 3}


def make_sources(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    build_registry_book(sources / "Alpha Notes.pdf", page_count=5)
    build_registry_book(
        sources / "Beta Guide.pdf", page_count=4, watermark_pages={0, 2}
    )
    build_registry_book(sources / "Gamma Book.pdf", page_count=3)
    return sources


def source_files(sources):
    return sorted(sources.glob("*.pdf"))


def watermark_hits(path):
    with pymupdf.open(path) as doc:
        return sum(len(page.search_for(WATERMARK_TEXT)) for page in doc)


def test_register_hashes_copies_and_redacts(tmp_path):
    sources = make_sources(tmp_path)
    work = tmp_path / "work"
    before = {p.name: sha256_file(p) for p in source_files(sources)}

    records = register(source_files(sources), work)

    assert [r.book_id for r in records] == list(PAGE_COUNTS)
    assert [r.page_count for r in records] == [5, 4, 3]
    assert [r.redaction_count for r in records] == [0, 2, 0]
    for record in records:
        assert record.sha256_original == before[Path(record.original_path).name]
        assert record.sha256_working != ""
        assert record.working_path == str(work / f"{record.book_id}.pdf")


def test_register_leaves_original_hash_unchanged(tmp_path):
    sources = make_sources(tmp_path)
    before = {p.name: sha256_file(p) for p in source_files(sources)}

    register(source_files(sources), tmp_path / "work")

    after = {p.name: sha256_file(p) for p in source_files(sources)}
    assert after == before


def test_register_working_copy_is_readonly_and_watermark_free(tmp_path):
    sources = make_sources(tmp_path)
    work = tmp_path / "work"

    register(source_files(sources), work)

    assert watermark_hits(work / "alpha-notes.pdf") == 0
    assert watermark_hits(work / "beta-guide.pdf") == 0
    assert watermark_hits(sources / "Beta Guide.pdf") == 2
    for path in work.glob("*.pdf"):
        assert os.stat(path).st_mode & 0o777 == 0o444


def test_register_refuses_work_dir_inside_source_folder(tmp_path):
    sources = make_sources(tmp_path)

    with pytest.raises(ValueError):
        register(source_files(sources), sources / "work")


def test_register_refuses_colliding_book_ids_before_copying(tmp_path):
    sources = tmp_path / "collide"
    sources.mkdir()
    build_registry_book(sources / "Book A.pdf", page_count=2)
    build_registry_book(sources / "Book-A.pdf", page_count=3)
    work = tmp_path / "work"

    with pytest.raises(RegistryConflict, match="book-a"):
        register(source_files(sources), work)

    assert not work.exists()


def test_cli_refuses_colliding_book_ids(tmp_path, data_root):
    sources = tmp_path / "collide"
    sources.mkdir()
    build_registry_book(sources / "Book A.pdf", page_count=2)
    build_registry_book(sources / "Book-A.pdf", page_count=3)
    plan = tmp_path / "plan.json"
    plan.write_text('{"books": []}')

    assert main(["build", "--sources", str(sources), "--plan", str(plan)]) == 2


def test_gate_passes_on_clean_run_and_reads_back(tmp_path, data_root):
    sources = make_sources(tmp_path)
    work = data_root / "working"

    records = register(source_files(sources), work)

    assert read_gate("C-10").status == "FAIL"
    plan = [
        PlanRange("alpha-notes", 1, 2, "chapter", 1, "one"),
        PlanRange("alpha-notes", 4, 5, "chapter", 2, "two"),
        PlanRange("beta-guide", 1, 4, "chapter", 1, "all"),
        PlanRange("gamma-book", 1, 3, "chapter", 1, "all"),
    ]
    counts = check_coverage(records, build_regions(records, plan))
    write_gate(counts)
    gate = read_gate("C-10")
    assert gate.status == "PASS"
    assert gate.counts["uncovered_pages"] == 0
    assert gate.counts["overlap_pages"] == 0
    assert gate.counts["original_hash_changes"] == 0
    assert gate.counts["pages"] == 12
    assert gate.counts["redactions"] == 2
    assert gate.timestamp is not None


def test_changed_original_fails_the_gate(tmp_path, data_root):
    sources = make_sources(tmp_path)
    records = register(source_files(sources), data_root / "working")
    with open(sources / "Gamma Book.pdf", "ab") as fh:
        fh.write(b"tampered")

    counts = check_coverage(records, build_regions(records, []))
    write_gate(counts)
    assert counts["original_hash_changes"] == 1
    assert read_gate("C-10").status == "FAIL"


def test_cli_build_then_check(tmp_path, data_root):
    sources = make_sources(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(
        '{"books": ['
        '{"book_id": "alpha-notes", "ranges": ['
        '{"first_page": 1, "last_page": 2, "kind": "chapter", "chapter": 1, "label": "one"},'
        '{"first_page": 4, "last_page": 5, "kind": "chapter", "chapter": 2, "label": "two"}]},'
        '{"book_id": "beta-guide", "ranges": ['
        '{"first_page": 1, "last_page": 4, "kind": "chapter", "chapter": 1, "label": "all"}]},'
        '{"book_id": "gamma-book", "ranges": []}'
        "]}"
    )

    assert main(["build", "--sources", str(sources), "--plan", str(plan)]) == 0
    gate = read_gate("C-10")
    assert gate.status == "PASS"
    assert gate.counts["books"] == 3
    tables = list((data_root / "registry").glob("*-table.json"))
    assert len(tables) == 1
    assert main(["check", "--table", str(tables[0])]) == 0


CLEAN_PLAN = (
    '{"books": ['
    '{"book_id": "alpha-notes", "ranges": ['
    '{"first_page": 1, "last_page": 2, "kind": "chapter", "chapter": 1, "label": "one"},'
    '{"first_page": 4, "last_page": 5, "kind": "chapter", "chapter": 2, "label": "two"}]},'
    '{"book_id": "beta-guide", "ranges": ['
    '{"first_page": 1, "last_page": 4, "kind": "chapter", "chapter": 1, "label": "all"}]},'
    '{"book_id": "gamma-book", "ranges": []}'
    "]}"
)


def test_cli_build_twice_reuses_matching_working_copies(tmp_path, data_root):
    sources = make_sources(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(CLEAN_PLAN)
    argv = ["build", "--sources", str(sources), "--plan", str(plan)]
    working = data_root / "working"

    assert main(argv) == 0
    before = {p.name: (sha256_file(p), p.stat().st_mtime_ns) for p in working.glob("*.pdf")}
    assert main(argv) == 0
    after = {p.name: (sha256_file(p), p.stat().st_mtime_ns) for p in working.glob("*.pdf")}

    assert after == before
    assert len(list((data_root / "registry").glob("*-table.json"))) == 2


def test_cli_refuses_working_copy_with_different_content(tmp_path, data_root):
    sources = make_sources(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(CLEAN_PLAN)
    argv = ["build", "--sources", str(sources), "--plan", str(plan)]
    assert main(argv) == 0

    target = data_root / "working" / "gamma-book.pdf"
    target.chmod(0o644)
    target.write_bytes(b"tampered working copy")
    target.chmod(0o444)

    assert main(argv) == 2
    assert target.read_bytes() == b"tampered working copy"


def test_cli_rerun_records_working_hash_of_reused_copy(tmp_path, data_root):
    sources = make_sources(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(CLEAN_PLAN)
    argv = ["build", "--sources", str(sources), "--plan", str(plan)]

    assert main(argv) == 0
    assert main(argv) == 0

    # newest by mtime: lexicographic order puts "-1-table" before "-table"
    tables = (data_root / "registry").glob("*-table.json")
    table = max(tables, key=lambda p: p.stat().st_mtime_ns)
    payload = json.loads(table.read_text())
    assert payload["records"]
    for record in payload["records"]:
        assert record["sha256_working"] == sha256_file(Path(record["working_path"]))


def test_rerun_unchanged_source_reuses_copy_and_sidecar(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    src = sources / "Solo Book.pdf"
    build_registry_book(src, page_count=2)
    work = tmp_path / "work"

    register([src], work)
    target = work / "solo-book.pdf"
    sidecar = work / "solo-book.source.sha256"
    assert sidecar.exists()
    before = (sha256_file(target), target.stat().st_mtime_ns, sidecar.read_text())

    records = register([src], work)

    after = (sha256_file(target), target.stat().st_mtime_ns, sidecar.read_text())
    assert after == before
    assert records[0].sha256_working == before[0]


def test_cli_refuses_when_source_changes_with_same_text(tmp_path, data_root):
    sources = make_sources(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(CLEAN_PLAN)
    argv = ["build", "--sources", str(sources), "--plan", str(plan)]
    assert main(argv) == 0
    target = data_root / "working" / "gamma-book.pdf"
    sidecar = data_root / "working" / "gamma-book.source.sha256"
    before = (target.read_bytes(), sidecar.read_text())

    src = sources / "Gamma Book.pdf"
    altered = sources / "altered.pdf"
    with pymupdf.open(src) as doc:
        doc[0].draw_rect(pymupdf.Rect(10, 10, 40, 40), color=None, fill=(1, 0, 0))
        doc.save(altered)
    os.replace(altered, src)

    assert main(argv) == 2
    assert (target.read_bytes(), sidecar.read_text()) == before


def test_cli_refuses_when_sidecar_missing(tmp_path, data_root):
    sources = make_sources(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(CLEAN_PLAN)
    argv = ["build", "--sources", str(sources), "--plan", str(plan)]
    assert main(argv) == 0
    target = data_root / "working" / "gamma-book.pdf"
    sidecar = data_root / "working" / "gamma-book.source.sha256"
    before = target.read_bytes()

    sidecar.unlink()

    assert main(argv) == 2
    assert target.read_bytes() == before
    assert not sidecar.exists()


def test_cli_build_returns_1_when_gate_fails(tmp_path, data_root):
    sources = make_sources(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(
        '{"books": ['
        '{"book_id": "alpha-notes", "ranges": ['
        '{"first_page": 1, "last_page": 3, "kind": "chapter", "chapter": 1, "label": "one"},'
        '{"first_page": 3, "last_page": 5, "kind": "chapter", "chapter": 2, "label": "two"}]},'
        '{"book_id": "beta-guide", "ranges": ['
        '{"first_page": 1, "last_page": 4, "kind": "chapter", "chapter": 1, "label": "all"}]},'
        '{"book_id": "gamma-book", "ranges": []}'
        "]}"
    )

    assert main(["build", "--sources", str(sources), "--plan", str(plan)]) == 1
    assert read_gate("C-10").status == "FAIL"
    assert len(list((data_root / "registry").glob("*-table.json"))) == 1


def test_cli_refuses_without_compendium_data(tmp_path, monkeypatch):
    monkeypatch.delenv("COMPENDIUM_DATA", raising=False)
    assert main(["build", "--sources", str(tmp_path)]) == 2


def test_cli_refuses_when_data_root_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "nope"))
    assert main(["build", "--sources", str(tmp_path)]) == 2
