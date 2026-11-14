"""Synthetic C-01 spike fixtures, generated into tmp_path at test time. Never stored in git."""

import ctypes
import json

import pypdfium2 as pdfium
import pypdfium2.raw as C

PAGE_W, PAGE_H = 144.0, 72.0
TEXT_CHARS = "SYNTHETIC TEXT 0123"
CODE_CHARS = "x = 1 + 2"
CODE_BG = (238, 238, 238)
IMAGE_RECT = (40.0, 4.0, 104.0, 68.0)
QUADRANT_COLORS = {
    "top_left": (255, 255, 255),
    "top_right": (200, 200, 200),
    "bottom_left": (255, 0, 0),
    "bottom_right": (0, 0, 255),
}


def _wchars(s):
    raw = s.encode("utf-16-le") + b"\x00\x00"
    return (ctypes.c_ushort * (len(raw) // 2)).from_buffer_copy(raw)


def _rect(left, bottom, right, top, fill):
    obj = C.FPDFPageObj_CreateNewRect(left, bottom, right, top)
    C.FPDFPageObj_SetFillColor(obj, fill[0], fill[1], fill[2], 255)
    return obj


def _text(doc, font, chars, size, x, y):
    obj = C.FPDFPageObj_CreateTextObj(doc.raw, _wchars(font), size)
    C.FPDFText_SetText(obj, _wchars(chars))
    C.FPDFPageObj_SetFillColor(obj, 0, 0, 0, 255)
    C.FPDFPageObj_SetMatrix(obj, 1.0, 0.0, 0.0, 1.0, x, y)
    return obj


def _image(page, doc):
    obj = C.FPDFPageObj_NewImageObj(doc.raw)
    pixels = [
        QUADRANT_COLORS["top_left"],
        QUADRANT_COLORS["top_right"],
        QUADRANT_COLORS["bottom_left"],
        QUADRANT_COLORS["bottom_right"],
    ]
    bgra = bytearray()
    for r, g, b in pixels:
        bgra += bytes((b, g, r, 255))
    buf = (ctypes.c_ubyte * len(bgra)).from_buffer_copy(bytes(bgra))
    pages = (ctypes.c_void_p * 1)(page.raw)
    C.FPDFImageObj_SetPixel(pages, 1, obj, 2, 2, buf, 8, C.FPDFBitmap_BGRA)
    left, bottom, right, top = IMAGE_RECT
    C.FPDFPageObj_SetMatrix(obj, right - left, 0.0, 0.0, top - bottom, left, bottom)
    return obj


def build_book(path):
    doc = pdfium.PdfDocument.new()
    p0 = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(p0.raw, _text(doc, "helv", TEXT_CHARS, 12.0, 10.0, 30.0))
    C.FPDFPage_GenerateContent(p0.raw)
    p1 = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(p1.raw, _rect(8.0, 8.0, 136.0, 64.0, CODE_BG))
    C.FPDFPage_InsertObject(p1.raw, _text(doc, "cour", CODE_CHARS, 10.0, 12.0, 24.0))
    C.FPDFPage_GenerateContent(p1.raw)
    p2 = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(p2.raw, _image(p2, doc))
    C.FPDFPage_GenerateContent(p2.raw)
    p3 = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(p3.raw, _rect(0.0, 0.0, 72.0, 72.0, (255, 0, 0)))
    C.FPDFPage_GenerateContent(p3.raw)
    doc.save(path)
    return path


def write_regions(path, book="book-1", regions=None):
    if regions is None:
        regions = [
            {"kind": "text", "page": 0, "bbox": [0.0, 0.0, PAGE_W, PAGE_H]},
            {"kind": "code", "page": 1, "bbox": [8.0, 8.0, 136.0, 64.0]},
            {"kind": "raster_figure", "page": 2, "bbox": [0.0, 0.0, PAGE_W, PAGE_H]},
            {"kind": "vector_diagram", "page": 3, "bbox": [0.0, 0.0, PAGE_W, PAGE_H]},
        ]
    path.write_text(json.dumps({"book": book, "regions": regions}))
    return path
