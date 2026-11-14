"""Palette tokens for the compendium PDF theme.

Templates reference these tokens and never a hard-coded hex value. ``lime``
is the one dominant next action a page may carry; block templates never use
it, so a block page holds at most one lime element by construction.
"""

from __future__ import annotations

from typing import NamedTuple


class Palette(NamedTuple):
    background: str
    panels: str
    text: str
    supporting: str
    lime: str
    cyan: str
    coral: str
    violet: str


PALETTE = Palette(
    background="#0B1020",
    panels="#192339",
    text="#F4F7FF",
    supporting="#B9C5D9",
    lime="#C7FF38",
    cyan="#38DBFF",
    coral="#FF668A",
    violet="#B99AFF",
)
