import json

import pytest

from synthetic_pdf import build_book, write_regions

CONTRAST_TOL = 0.01


def run_spike(tmp_path, regions=None):
    pdf = build_book(tmp_path / "book.pdf")
    regions = write_regions(tmp_path / "regions.json", regions=regions)
    out = tmp_path / "metrics.json"

    from compendium.spike_dark import main

    rc = main(["--pdf", str(pdf), "--regions", str(regions), "--out", str(out)])
    assert rc == 0
    return json.loads(out.read_text())


def test_spike_harness_runs_on_synthetic_book(tmp_path):
    metrics = run_spike(tmp_path)
    assert metrics["schema"] == "c01-spike-metrics/1"
    assert metrics["book"] == "book-1"
    assert [r["kind"] for r in metrics["regions"]] == [
        "text",
        "code",
        "raster_figure",
        "vector_diagram",
    ]
    assert metrics["missing_kinds"] == []


def test_baseline_contrast_matches_literals(tmp_path):
    metrics = run_spike(tmp_path)
    text, code = metrics["regions"][0], metrics["regions"][1]
    assert text["baseline"]["text_contrast_ratio"] == pytest.approx(21.0, abs=CONTRAST_TOL)
    assert code["baseline"]["text_contrast_ratio"] == pytest.approx(18.10, abs=CONTRAST_TOL)
    assert metrics["regions"][2]["baseline"]["text_contrast_ratio"] is None
    assert metrics["regions"][3]["baseline"]["text_contrast_ratio"] is None
