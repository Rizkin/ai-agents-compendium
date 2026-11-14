"""Block templates: shape and colour accent per block type.

Every block shows its type as a visible label; the shape differs per type so
blocks stay distinguishable when the page is printed in grayscale.
"""

from __future__ import annotations

from dataclasses import dataclass

from .theme import PALETTE


@dataclass(frozen=True)
class BlockTemplate:
    shape: str
    accent: str


TEMPLATES = {
    "ORIGINAL": BlockTemplate(shape="double", accent=PALETTE.supporting),
    "ADDED": BlockTemplate(shape="solid", accent=PALETTE.violet),
    "DELTA": BlockTemplate(shape="dashed", accent=PALETTE.violet),
    "CURRENT STATE": BlockTemplate(shape="top-rule", accent=PALETTE.cyan),
    "WEB SUPPLEMENT": BlockTemplate(shape="dotted", accent=PALETTE.cyan),
    "DATED": BlockTemplate(shape="rules", accent=PALETTE.supporting),
    "PARTIAL": BlockTemplate(shape="panel", accent=PALETTE.coral),
    "UNVERIFIED": BlockTemplate(shape="side-bar", accent=PALETTE.coral),
    "UNRESOLVED": BlockTemplate(shape="dashed-side-bar", accent=PALETTE.coral),
}

BORDERS = {
    "double": "border: 3pt double {accent};",
    "solid": "border: 1pt solid {accent};",
    "dashed": "border: 1pt dashed {accent};",
    "dotted": "border: 1pt dotted {accent};",
    "top-rule": "border: none; border-top: 6pt solid {accent};",
    "rules": "border: none; border-top: 1pt solid {accent}; border-bottom: 1pt solid {accent};",
    "panel": "border: none;",
    "side-bar": "border: none; border-left: 6pt solid {accent};",
    "dashed-side-bar": "border: 1pt dashed {accent}; border-left: 6pt solid {accent};",
}


def block_css(block_type: str) -> str:
    template = TEMPLATES[block_type]
    return BORDERS[template.shape].format(accent=template.accent)
