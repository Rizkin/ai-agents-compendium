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


def test_variant_a_difference_probes(tmp_path):
    from compendium.spike_dark import main

    pdf = build_book(tmp_path / "book.pdf")
    regions = write_regions(tmp_path / "regions.json")
    out = tmp_path / "metrics.json"
    rc = main(
        [
            "--pdf",
            str(pdf),
            "--regions",
            str(regions),
            "--out",
            str(out),
            "--variant",
            "a",
            "--probe",
            "20,36",
            "--probe",
            "56,20",
        ]
    )
    assert rc == 0
    metrics = json.loads(out.read_text())
    raster = metrics["regions"][2]
    assert raster["variants"]["a"]["probes"] == [
        [20.0, 36.0, [0, 0, 0]],
        [56.0, 20.0, [0, 255, 255]],
    ]


def test_variant_ab_figure_boxes_and_probes(tmp_path):
    from compendium.spike_dark import main

    pdf = build_book(tmp_path / "book.pdf")
    regions = write_regions(tmp_path / "regions.json")
    out = tmp_path / "metrics.json"
    rc = main(
        [
            "--pdf",
            str(pdf),
            "--regions",
            str(regions),
            "--out",
            str(out),
            "--variant",
            "ab",
            "--probe",
            "20,36",
            "--probe",
            "56,20",
        ]
    )
    assert rc == 0
    metrics = json.loads(out.read_text())
    raster = metrics["regions"][2]
    assert raster["figure_boxes"] == [[40.0, 4.0, 104.0, 68.0]]
    assert raster["variants"]["ab"]["probes"] == [
        [20.0, 36.0, [0, 0, 0]],
        [56.0, 20.0, [255, 0, 0]],
    ]
    for other in (metrics["regions"][0], metrics["regions"][1], metrics["regions"][3]):
        assert other["figure_boxes"] == []
