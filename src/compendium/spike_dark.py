"""C-01 dark-mode inversion spike harness (docs/forge/C-01.md)."""

import argparse
import ctypes
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as C

NAVY = (16, 24, 48)
WHITE = (255, 255, 255)
KINDS = ("text", "code", "raster_figure", "vector_diagram")
TEXT_KINDS = ("text", "code")
SCHEMA = "c01-spike-metrics/1"
NO_SMOOTH = C.FPDF_RENDER_NO_SMOOTHTEXT | C.FPDF_RENDER_NO_SMOOTHPATH | C.FPDF_RENDER_NO_SMOOTHIMAGE


class RegionsError(ValueError):
    pass


class PdfError(RuntimeError):
    pass


class ProbeError(ValueError):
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
    args.probe = probes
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
        width, height = page_sizes[page]
        if not (0 <= bbox[0] and 0 <= bbox[1] and bbox[2] <= width and bbox[3] <= height):
            raise RegionsError(f"bbox outside the page for kind {kind!r}")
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


def _rect(left, bottom, right, top, fill, blend=None):
    obj = C.FPDFPageObj_CreateNewRect(left, bottom, right - left, top - bottom)
    C.FPDFPageObj_SetFillColor(obj, fill[0], fill[1], fill[2], 255)
    C.FPDFPath_SetDrawMode(obj, C.FPDF_FILLMODE_WINDING, False)
    if blend is not None:
        C.FPDFPageObj_SetBlendMode(obj, blend.encode())
    return obj


def _render(path, page_index, bbox, scale, layers=(), save_to=None):
    """Render the bbox clip with a paper layer and optional overlay layers.

    Returns (pixels, width, height) where pixels is a list of (r, g, b)
    tuples in row-major order from the top-left of the clip.
    """
    try:
        doc = pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise PdfError(f"cannot open PDF: {type(exc).__name__}") from exc
    try:
        page = doc[page_index]
        x0, y0, x1, y1 = bbox
        C.FPDFPage_SetCropBox(page.raw, x0, y0, x1, y1)
        C.FPDFPage_InsertObjectAtIndex(page.raw, _rect(x0, y0, x1, y1, WHITE), 0)
        for left, bottom, right, top, fill, blend in layers:
            C.FPDFPage_InsertObject(page.raw, _rect(left, bottom, right, top, fill, blend))
        C.FPDFPage_GenerateContent(page.raw)
        if save_to is not None:
            doc.save(str(save_to))
        width = round((x1 - x0) * scale)
        height = round((y1 - y0) * scale)
        bmp = C.FPDFBitmap_Create(width, height, 0)
        try:
            C.FPDFBitmap_FillRect(
                bmp, 0, 0, width, height, (255 << 24) | (255 << 16) | (255 << 8) | 255
            )
            C.FPDF_RenderPageBitmap(bmp, page.raw, 0, 0, width, height, 0, NO_SMOOTH)
            stride = C.FPDFBitmap_GetStride(bmp)
            buf = ctypes.string_at(C.FPDFBitmap_GetBuffer(bmp), stride * height)
        finally:
            C.FPDFBitmap_Destroy(bmp)
    finally:
        doc.close()
    pixels = []
    for row in range(height):
        base = row * stride
        pixels.extend(
            (buf[base + 4 * col + 2], buf[base + 4 * col + 1], buf[base + 4 * col])
            for col in range(width)
        )
    return pixels, width, height


def _srgb_linear(v):
    s = v / 255
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def _luminance(rgb):
    r, g, b = (_srgb_linear(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(a, b):
    la, lb = _luminance(a), _luminance(b)
    lighter, darker = max(la, lb), min(la, lb)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _text_contrast(pixels, width, height):
    counts = Counter(pixels)
    background = counts.most_common(1)[0][0]
    total = width * height
    candidates = [c for c, n in counts.items() if n / total >= 0.005]
    if len(candidates) < 2:
        return None
    return _contrast_ratio(max(candidates, key=lambda c: _contrast_ratio(c, background)), background)


def _fidelity(base, stacked, width, height, boxes, clip_origin, scale):
    ox, oy = clip_origin
    seen = set()
    total = 0
    for box in boxes:
        col0 = max(0, round((box[0] - ox) * scale))
        col1 = min(width, round((box[2] - ox) * scale))
        row0 = max(0, height - round((box[3] - oy) * scale))
        row1 = min(height, height - round((box[1] - oy) * scale))
        for row in range(row0, row1):
            for col in range(col0, col1):
                i = row * width + col
                if i in seen:
                    continue
                seen.add(i)
                total += sum(abs(a - b) for a, b in zip(base[i], stacked[i]))
    n = max(1, len(seen) * 3)
    return round(1 - total / n / 255, 4)


def _bounded_chars(path, page_index, bbox):
    doc = _open_doc(path)
    try:
        page = doc[page_index]
        tp = page.get_textpage()
        return C.FPDFText_GetBoundedText(
            tp.raw, bbox[0], bbox[1], bbox[2], bbox[3], None, 0
        )
    finally:
        doc.close()


def _selectability(before, after):
    if before == 0:
        return None
    return after == before


def _open_doc(path):
    try:
        return pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise PdfError(f"cannot open PDF: {type(exc).__name__}") from exc


def _figure_boxes(page, bbox):
    x0, y0, x1, y1 = bbox
    boxes = []
    for i in range(C.FPDFPage_CountObjects(page)):
        obj = C.FPDFPage_GetObject(page, i)
        if C.FPDFPageObj_GetType(obj) != C.FPDF_PAGEOBJ_IMAGE:
            continue
        left, bottom, right, top = ctypes.c_float(), ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
        if not C.FPDFPageObj_GetBounds(
            obj, ctypes.byref(left), ctypes.byref(bottom), ctypes.byref(right), ctypes.byref(top)
        ):
            continue
        bounds = [left.value, bottom.value, right.value, top.value]
        if bounds[0] < x0 or bounds[1] < y0 or bounds[2] > x1 or bounds[3] > y1:
            continue
        boxes.append([float(v) for v in bounds])
    return boxes


def _region_metrics(path, region, scale, requested, probes):
    bbox = region["bbox"]
    x0, y0, x1, y1 = bbox
    doc = _open_doc(path)
    try:
        page = doc[region["page"]]
        boxes = _figure_boxes(page.raw, bbox)
    finally:
        doc.close()
    base, width, height = _render(path, region["page"], bbox, scale)
    baseline = {"text_contrast_ratio": None}
    if region["kind"] in TEXT_KINDS:
        baseline["text_contrast_ratio"] = _text_contrast(base, width, height)
    fid_boxes = None
    if region["kind"] == "raster_figure" and boxes:
        fid_boxes = boxes
    elif region["kind"] == "vector_diagram":
        fid_boxes = [list(bbox)]
    variants = {}
    for name, steps in requested:
        layers = []
        if "a" in steps:
            layers.append((x0, y0, x1, y1, WHITE, "Difference"))
        if "b" in steps or "ab" in steps:
            layers.extend((f[0], f[1], f[2], f[3], WHITE, "Difference") for f in boxes)
        if "c" in steps:
            layers.append((x0, y0, x1, y1, NAVY, "Lighten"))
        pixels, width, height = _render(path, region["page"], bbox, scale, layers)
        sampled = []
        for px, py in probes:
            col = round((px - x0) * scale)
            row = height - 1 - round((py - y0) * scale)
            if not (0 <= col < width and 0 <= row < height):
                raise ProbeError(
                    f"probe ({px:g},{py:g}) outside the bbox of region kind {region['kind']!r}"
                )
            sampled.append([px, py, list(pixels[row * width + col])])
        entry = {
            "text_contrast_ratio": (
                _text_contrast(pixels, width, height)
                if region["kind"] in TEXT_KINDS
                else None
            ),
            "figure_fidelity": None,
            "probes": sampled,
        }
        if fid_boxes is not None and name in VARIANT_STEPS:
            entry["figure_fidelity"] = _fidelity(
                base, pixels, width, height, fid_boxes, (x0, y0), scale
            )
        if name in VARIANT_STEPS:
            with tempfile.TemporaryDirectory() as td:
                stacked_pdf = Path(td) / "stacked.pdf"
                _render(path, region["page"], bbox, scale, layers, save_to=stacked_pdf)
                entry["text_chars_after"] = _bounded_chars(
                    stacked_pdf, region["page"], bbox
                )
            entry["text_chars_before"] = _bounded_chars(path, region["page"], bbox)
            entry["selectable_text"] = _selectability(
                entry["text_chars_before"], entry["text_chars_after"]
            )
        variants[name] = entry
    return {
        "kind": region["kind"],
        "page": region["page"],
        "bbox": bbox,
        "figure_boxes": boxes,
        "baseline": baseline,
        "variants": variants,
    }


VARIANT_STEPS = {
    "invert": ("a", "c"),
    "keep_light": ("a", "b", "c"),
}


STEP_ONLY = {"a": ("a",), "ab": ("a", "ab")}


def _variant_request(name):
    if name == "all":
        return [("invert", VARIANT_STEPS["invert"]), ("keep_light", VARIANT_STEPS["keep_light"])]
    steps = STEP_ONLY.get(name) or VARIANT_STEPS[name]
    return [(name, steps)]


def main(argv=None):
    args = _parse_args(argv)
    if args is None:
        return 2
    out = Path(args.out).resolve()
    if out in (Path(args.pdf).resolve(), Path(args.regions).resolve()):
        print("invalid arguments: --out must differ from --pdf and --regions", file=sys.stderr)
        return 2
    try:
        doc = _open_doc(args.pdf)
        try:
            page_sizes = [doc[i].get_size() for i in range(len(doc))]
        finally:
            doc.close()
        book, regions, missing = _load_regions(args.regions, page_sizes)
        requested = _variant_request(args.variant)
        metrics = {
            "schema": SCHEMA,
            "book": book,
            "navy": list(NAVY),
            "regions": [
                _region_metrics(
                    args.pdf, region, args.scale, requested, args.probe
                )
                for region in regions
            ],
            "missing_kinds": missing,
        }
    except RegionsError as exc:
        print(f"invalid regions file: {exc}", file=sys.stderr)
        return 2
    except ProbeError as exc:
        print(f"invalid arguments: {exc}", file=sys.stderr)
        return 2
    except PdfError as exc:
        print(f"render or PDF error: {exc}", file=sys.stderr)
        return 1
    out.write_text(json.dumps(metrics, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
