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
    C.FPDFPath_SetDrawMode(obj, C.FPDF_FILLMODE_WINDING, False)
    return obj


def _text(doc, font, chars, size, x, y, fill=(0, 0, 0)):
    handle = C.FPDFText_LoadStandardFont(doc.raw, font.encode())
    obj = C.FPDFPageObj_CreateTextObj(doc.raw, handle, size)
    C.FPDFText_SetText(obj, _wchars(chars))
    C.FPDFPageObj_SetFillColor(obj, fill[0], fill[1], fill[2], 255)
    C.FPDFPageObj_SetMatrix(obj, C.FS_MATRIX(1.0, 0.0, 0.0, 1.0, x, y))
    return obj


def _argb(r, g, b, a=255):
    return (a << 24) | (r << 16) | (g << 8) | b


def _image(page, doc):
    obj = C.FPDFPageObj_NewImageObj(doc.raw)
    bmp = C.FPDFBitmap_Create(2, 2, 0)
    for name, (x, y) in (
        ("top_left", (0, 0)),
        ("top_right", (1, 0)),
        ("bottom_left", (0, 1)),
        ("bottom_right", (1, 1)),
    ):
        r, g, b = QUADRANT_COLORS[name]
        C.FPDFBitmap_FillRect(bmp, x, y, 1, 1, _argb(r, g, b))
    pages = (C.FPDF_PAGE * 1)(page.raw)
    C.FPDFImageObj_SetBitmap(pages, 1, obj, bmp)
    C.FPDFBitmap_Destroy(bmp)
    left, bottom, right, top = IMAGE_RECT
    C.FPDFPageObj_SetMatrix(obj, C.FS_MATRIX(right - left, 0.0, 0.0, top - bottom, left, bottom))
    return obj


def build_book(path):
    doc = pdfium.PdfDocument.new()
    p0 = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(p0.raw, _text(doc, "Helvetica", TEXT_CHARS, 12.0, 10.0, 30.0))
    C.FPDFPage_GenerateContent(p0.raw)
    p1 = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(p1.raw, _rect(8.0, 8.0, 136.0, 64.0, CODE_BG))
    C.FPDFPage_InsertObject(p1.raw, _text(doc, "Courier", CODE_CHARS, 10.0, 12.0, 24.0))
    C.FPDFPage_GenerateContent(p1.raw)
    p2 = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(p2.raw, _image(p2, doc))
    C.FPDFPage_GenerateContent(p2.raw)
    p3 = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(p3.raw, _rect(0.0, 0.0, 72.0, 72.0, (255, 0, 0)))
    C.FPDFPage_GenerateContent(p3.raw)
    doc.save(path)
    return path


TWO_IMAGE_RECTS = ((16.0, 20.0, 48.0, 52.0), (96.0, 20.0, 128.0, 52.0))
TWO_IMAGE_COLORS = ((255, 0, 0), (0, 0, 255))


def build_two_image_book(path):
    doc = pdfium.PdfDocument.new()
    page = doc.new_page(PAGE_W, PAGE_H)
    for rect, color in zip(TWO_IMAGE_RECTS, TWO_IMAGE_COLORS):
        obj = C.FPDFPageObj_NewImageObj(doc.raw)
        bmp = C.FPDFBitmap_Create(2, 2, 0)
        C.FPDFBitmap_FillRect(bmp, 0, 0, 2, 2, _argb(*color))
        pages = (C.FPDF_PAGE * 1)(page.raw)
        C.FPDFImageObj_SetBitmap(pages, 1, obj, bmp)
        C.FPDFBitmap_Destroy(bmp)
        left, bottom, right, top = rect
        C.FPDFPageObj_SetMatrix(obj, C.FS_MATRIX(right - left, 0.0, 0.0, top - bottom, left, bottom))
        C.FPDFPage_InsertObject(page.raw, obj)
    C.FPDFPage_GenerateContent(page.raw)
    doc.save(path)
    return path


def build_wcag_book(path):
    doc = pdfium.PdfDocument.new()
    page = doc.new_page(PAGE_W, PAGE_H)
    C.FPDFPage_InsertObject(page.raw, _rect(0.0, 0.0, PAGE_W, PAGE_H, (118, 118, 118)))
    C.FPDFPage_InsertObject(
        page.raw, _text(doc, "Helvetica", TEXT_CHARS, 12.0, 10.0, 30.0, fill=(255, 255, 255))
    )
    C.FPDFPage_GenerateContent(page.raw)
    doc.save(path)
    return path


WATERMARK_TEXT = "OceanofPDF"


def build_registry_book(path, page_count=3, watermark_pages=(), blank_pages=()):
    doc = pdfium.PdfDocument.new()
    for i in range(page_count):
        page = doc.new_page(PAGE_W, PAGE_H)
        if i in blank_pages:
            C.FPDFPage_GenerateContent(page.raw)
            continue
        C.FPDFPage_InsertObject(
            page.raw, _text(doc, "Helvetica", f"SYNTHETIC PAGE {i}", 12.0, 10.0, 40.0)
        )
        if i in watermark_pages:
            C.FPDFPage_InsertObject(
                page.raw, _text(doc, "Helvetica", WATERMARK_TEXT, 8.0, 40.0, 10.0)
            )
        C.FPDFPage_GenerateContent(page.raw)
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
