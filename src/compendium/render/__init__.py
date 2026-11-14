"""Renderer package: theme tokens, block templates and the PDF page entry.

``blocks`` prints one letter-size PDF page of blocks through the C-02 page
stack (Chromium print via Playwright); it does not change that contract.
"""

from __future__ import annotations

import html
from collections.abc import Sequence
from pathlib import Path

from compendium import page_stack

from .block import Block
from .templates import TEMPLATES, block_css
from .theme import PALETTE

PAGE_PADDING = "40pt 48pt"


def _meta_lines(block: Block) -> list[str]:
    if block.block_type == "ORIGINAL":
        return [f"{block.book}, page {block.page}"]
    if block.block_type == "CURRENT STATE":
        return [block.url, block.date]
    if block.block_type == "WEB SUPPLEMENT":
        return list(block.urls or ())
    return []


def _class_name(block_type: str) -> str:
    return "block-" + block_type.lower().replace(" ", "-")


def _section(block: Block) -> str:
    meta = "".join(f'<div class="meta">{html.escape(line)}</div>' for line in _meta_lines(block))
    return (
        f'<section class="block {_class_name(block.block_type)}">'
        f'<span class="label">{html.escape(block.block_type)}</span>'
        f"<p>{html.escape(block.body)}</p>{meta}</section>"
    )


def build_blocks_html(blocks: Sequence[Block]) -> str:
    sections = "\n".join(_section(block) for block in blocks)
    css = f"""
@page {{ size: letter; margin: 0; }}
html, body {{ margin: 0; background: {PALETTE.background}; }}
body {{ color: {PALETTE.text}; font-family: monospace; padding: {PAGE_PADDING}; }}
.block {{ background: {PALETTE.panels}; padding: 10pt 12pt; margin: 0 0 10pt; page-break-inside: avoid; }}
{"".join(
    f".{_class_name(block_type)} {{ {block_css(block_type)} }} "
    f".{_class_name(block_type)} .label {{ color: {TEMPLATES[block_type].accent}; }}"
    for block_type in TEMPLATES
)}
.label {{ display: block; font-size: 8pt; letter-spacing: 0.06em; margin-bottom: 4pt; }}
p {{ margin: 0; font-size: 10pt; line-height: 1.45; }}
.meta {{ color: {PALETTE.supporting}; font-size: 9pt; margin-top: 4pt; }}
"""
    return f"""<!doctype html>
<html>
<head><meta charset="utf-8"><style>{css}</style></head>
<body>{sections}</body>
</html>
"""


def blocks(blocks: Sequence[Block], out_path: Path) -> None:
    page_stack.render_html_to_pdf(build_blocks_html(blocks), out_path)
