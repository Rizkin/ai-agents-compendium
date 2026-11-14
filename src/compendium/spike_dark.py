"""C-01 dark-mode inversion spike harness (docs/forge/C-01.md)."""

import argparse
import json
import sys
from pathlib import Path

NAVY = (16, 24, 48)
KINDS = ("text", "code", "raster_figure", "vector_diagram")
SCHEMA = "c01-spike-metrics/1"
EPS = 1e-6


class RegionsError(ValueError):
    pass


class PdfError(RuntimeError):
    pass


def _parse_args(argv):
    parser = argparse.ArgumentParser(prog="compendium-spike-dark")
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--regions", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--variant", choices=["invert", "keep_light", "a", "ab", "all"], default="all"
    )
    parser.add_argument("--probe", action="append", default=[])
    parser.add_argument("--scale", type=float, default=2.0)
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return None
    if not args.scale > 0:
        return None
    probes = []
    for raw in args.probe:
        try:
            x, y = (float(v) for v in raw.split(","))
        except ValueError:
            return None
        probes.append((x, y))
    return args


def _load_regions(path, page_sizes):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RegionsError(str(exc)) from exc
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("book"), str)
        or not isinstance(data.get("regions"), list)
    ):
        raise RegionsError("expected an object with string 'book' and list 'regions'")
    seen = set()
    regions = []
    for item in data["regions"]:
        kind = _check_region(item)
        if kind in seen:
            raise RegionsError(f"duplicate kind {kind!r}")
        seen.add(kind)
        page = item["page"]
        if page >= len(page_sizes):
            raise RegionsError(f"page {page} out of range for kind {kind!r}")
        bbox = [float(v) for v in item["bbox"]]
        regions.append({"kind": kind, "page": page, "bbox": bbox})
    return data["book"], regions, [k for k in KINDS if k not in seen]


def _check_region(item):
    if not isinstance(item, dict):
        raise RegionsError("region entries must be objects")
    kind = item.get("kind")
    if kind not in KINDS:
        raise RegionsError(f"unknown kind {kind!r}")
    page = item.get("page")
    if not isinstance(page, int) or isinstance(page, bool) or page < 0:
        raise RegionsError(f"bad page for kind {kind!r}")
    bbox = item.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        raise RegionsError(f"bad bbox for kind {kind!r}")
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in bbox):
        raise RegionsError(f"bad bbox for kind {kind!r}")
    x0, y0, x1, y1 = bbox
    if x0 >= x1 or y0 >= y1:
        raise RegionsError(f"empty bbox for kind {kind!r}")
    return kind


def _open_doc(path):
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise PdfError(f"cannot open PDF: {type(exc).__name__}") from exc


def _region_metrics(args, doc, region):
    return {
        "kind": region["kind"],
        "page": region["page"],
        "bbox": region["bbox"],
        "figure_boxes": [],
        "baseline": {"text_contrast_ratio": None},
        "variants": {},
    }


def main(argv=None):
    args = _parse_args(argv)
    if args is None:
        return 2
    try:
        doc = _open_doc(args.pdf)
        page_sizes = [doc[i].get_size() for i in range(len(doc))]
        book, regions, missing = _load_regions(args.regions, page_sizes)
        metrics = {
            "schema": SCHEMA,
            "book": book,
            "navy": list(NAVY),
            "regions": [_region_metrics(args, doc, region) for region in regions],
            "missing_kinds": missing,
        }
    except RegionsError as exc:
        print(f"invalid regions file: {exc}", file=sys.stderr)
        return 2
    except PdfError as exc:
        print(f"render or PDF error: {exc}", file=sys.stderr)
        return 1
    Path(args.out).write_text(json.dumps(metrics, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
