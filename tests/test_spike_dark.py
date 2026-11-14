import json

from synthetic_pdf import build_book, write_regions


def test_spike_harness_runs_on_synthetic_book(tmp_path):
    pdf = build_book(tmp_path / "book.pdf")
    regions = write_regions(tmp_path / "regions.json")
    out = tmp_path / "metrics.json"

    from compendium.spike_dark import main

    rc = main(["--pdf", str(pdf), "--regions", str(regions), "--out", str(out)])

    assert rc == 0
    metrics = json.loads(out.read_text())
    assert metrics["schema"] == "c01-spike-metrics/1"
    assert metrics["book"] == "book-1"
    assert [r["kind"] for r in metrics["regions"]] == [
        "text",
        "code",
        "raster_figure",
        "vector_diagram",
    ]
    assert metrics["missing_kinds"] == []
