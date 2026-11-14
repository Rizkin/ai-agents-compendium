import json

import pytest

from synthetic_pdf import build_book, write_regions

CONTRAST_TOL = 0.01
FIDELITY_TOL = 0.0005


def run_spike(tmp_path, regions=None, variant=None, probes=None):
    pdf = build_book(tmp_path / "book.pdf")
    regions = write_regions(tmp_path / "regions.json", regions=regions)
    out = tmp_path / "metrics.json"

    from compendium.spike_dark import main

    argv = ["--pdf", str(pdf), "--regions", str(regions), "--out", str(out)]
    if variant:
        argv += ["--variant", variant]
    for p in probes or []:
        argv += ["--probe", p]
    rc = main(argv)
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


def test_probe_outside_region_bbox_rejected(tmp_path):
    from compendium.spike_dark import main

    pdf = build_book(tmp_path / "book.pdf")
    regions = write_regions(tmp_path / "regions.json")
    out = tmp_path / "metrics.json"
    argv = ["--pdf", str(pdf), "--regions", str(regions), "--out", str(out)]
    assert main(argv + ["--probe", "200,36"]) == 2
    assert main(argv + ["--probe", "36,73"]) == 2
    assert not out.exists()


def test_raster_fidelity_masks_each_figure_box(tmp_path):
    from compendium.spike_dark import main
    from synthetic_pdf import PAGE_H, PAGE_W, build_two_image_book

    pdf = build_two_image_book(tmp_path / "two.pdf")
    regions = write_regions(
        tmp_path / "regions.json",
        regions=[{"kind": "raster_figure", "page": 0, "bbox": [0.0, 0.0, PAGE_W, PAGE_H]}],
    )
    out = tmp_path / "metrics.json"
    rc = main(["--pdf", str(pdf), "--regions", str(regions), "--out", str(out)])
    assert rc == 0
    metrics = json.loads(out.read_text())
    region = metrics["regions"][0]
    assert region["figure_boxes"] == [[16.0, 20.0, 48.0, 52.0], [96.0, 20.0, 128.0, 52.0]]
    assert region["variants"]["keep_light"]["figure_fidelity"] == pytest.approx(
        0.9268, abs=FIDELITY_TOL
    )


def test_out_refused_when_it_overwrites_an_input(tmp_path):
    from compendium.spike_dark import main

    pdf = build_book(tmp_path / "book.pdf")
    regions = write_regions(tmp_path / "regions.json")
    argv = ["--pdf", str(pdf), "--regions", str(regions)]
    assert main(argv + ["--out", str(pdf)]) == 2
    assert main(argv + ["--out", str(regions)]) == 2
    assert main(argv + ["--out", str(tmp_path / "metrics.json")]) == 0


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


def test_step_ab_second_difference_stops_at_box_edge(tmp_path):
    metrics = run_spike(tmp_path, variant="ab", probes=["20,36", "120,36"])
    raster = metrics["regions"][2]
    assert raster["variants"]["ab"]["probes"] == [
        [20.0, 36.0, [0, 0, 0]],
        [120.0, 36.0, [0, 0, 0]],
    ]


def test_keep_light_second_difference_stops_at_box_edge(tmp_path):
    metrics = run_spike(tmp_path, variant="keep_light", probes=["20,36", "120,36"])
    raster = metrics["regions"][2]
    assert raster["variants"]["keep_light"]["probes"] == [
        [20.0, 36.0, [16, 24, 48]],
        [120.0, 36.0, [16, 24, 48]],
    ]


def test_contrast_wcag_reference_pairs(tmp_path):
    from synthetic_pdf import PAGE_H, PAGE_W, build_wcag_book

    pdf = build_wcag_book(tmp_path / "wcag.pdf")
    regions = write_regions(
        tmp_path / "regions.json",
        regions=[{"kind": "text", "page": 0, "bbox": [0.0, 0.0, PAGE_W, PAGE_H]}],
    )
    out = tmp_path / "metrics.json"
    from compendium.spike_dark import main

    rc = main(["--pdf", str(pdf), "--regions", str(regions), "--out", str(out)])
    assert rc == 0
    metrics = json.loads(out.read_text())
    assert metrics["regions"][0]["baseline"]["text_contrast_ratio"] == pytest.approx(
        4.54, abs=CONTRAST_TOL
    )


def test_cli_error_paths(tmp_path, capsys):
    from compendium.spike_dark import main

    pdf = build_book(tmp_path / "book.pdf")
    write_regions(tmp_path / "regions.json")
    out = tmp_path / "out.json"
    missing = write_regions(tmp_path / "missing.json")
    bad_kind = write_regions(
        tmp_path / "bad_kind.json",
        regions=[{"kind": "photo", "page": 0, "bbox": [0.0, 0.0, 10.0, 10.0]}],
    )
    outside = write_regions(
        tmp_path / "outside.json",
        regions=[{"kind": "text", "page": 0, "bbox": [0.0, 0.0, 1000.0, 10.0]}],
    )
    assert main(["--pdf", "no-such.pdf", "--regions", str(missing), "--out", str(out)]) == 1
    assert main(["--pdf", str(pdf), "--regions", str(bad_kind), "--out", str(out)]) == 2
    assert main(["--pdf", str(pdf), "--regions", str(outside), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert "SYNTHETIC" not in err


def test_selectable_text_survives_stack(tmp_path):
    metrics = run_spike(tmp_path)
    text, code = metrics["regions"][0], metrics["regions"][1]
    for variant in ("invert", "keep_light"):
        for region, before in ((text, 19), (code, 9)):
            stacked = region["variants"][variant]
            assert stacked["text_chars_before"] == before
            assert stacked["text_chars_after"] == before
            assert stacked["selectable_text"] is True
    for region in metrics["regions"][2:]:
        for variant in ("invert", "keep_light"):
            stacked = region["variants"][variant]
            assert stacked["text_chars_before"] == 0
            assert stacked["text_chars_after"] == 0
            assert stacked["selectable_text"] is None


def test_figure_fidelity_matches_literals(tmp_path):
    metrics = run_spike(tmp_path)
    raster, vector = metrics["regions"][2], metrics["regions"][3]
    assert raster["variants"]["invert"]["figure_fidelity"] == pytest.approx(
        0.1575, abs=FIDELITY_TOL
    )
    assert raster["variants"]["keep_light"]["figure_fidelity"] == pytest.approx(
        0.9634, abs=FIDELITY_TOL
    )
    assert vector["variants"]["invert"]["figure_fidelity"] == pytest.approx(
        0.0680, abs=FIDELITY_TOL
    )
    assert vector["variants"]["keep_light"]["figure_fidelity"] == pytest.approx(
        0.0680, abs=FIDELITY_TOL
    )


def test_variant_contrast_matches_literals(tmp_path):
    metrics = run_spike(tmp_path)
    text, code = metrics["regions"][0], metrics["regions"][1]
    for variant in ("invert", "keep_light"):
        assert text["variants"][variant]["text_contrast_ratio"] == pytest.approx(
            17.57, abs=CONTRAST_TOL
        )
        assert code["variants"][variant]["text_contrast_ratio"] == pytest.approx(
            17.54, abs=CONTRAST_TOL
        )
    for region in metrics["regions"][2:]:
        assert region["variants"]["invert"]["text_contrast_ratio"] is None


def test_step_c_lighten_probes_keep_light(tmp_path):
    metrics = run_spike(
        tmp_path, variant="keep_light", probes=["20,36", "56,20", "88,20"]
    )
    raster = metrics["regions"][2]
    assert raster["variants"]["keep_light"]["probes"] == [
        [20.0, 36.0, [16, 24, 48]],
        [56.0, 20.0, [255, 24, 48]],
        [88.0, 20.0, [16, 24, 255]],
    ]


def test_step_c_lighten_probes_invert(tmp_path):
    metrics = run_spike(tmp_path, variant="invert", probes=["20,36", "56,20"])
    raster = metrics["regions"][2]
    assert raster["variants"]["invert"]["probes"] == [
        [20.0, 36.0, [16, 24, 48]],
        [56.0, 20.0, [16, 255, 255]],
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
