"""The Block content unit and the field rules for each block type."""

from __future__ import annotations

from dataclasses import dataclass

REQUIRED_FIELDS = {
    "ORIGINAL": ("book", "page"),
    "CURRENT STATE": ("url", "date"),
    "WEB SUPPLEMENT": ("urls",),
}
LABEL_ONLY_TYPES = ("ADDED", "DELTA", "DATED", "PARTIAL", "UNVERIFIED", "UNRESOLVED")
BLOCK_TYPES = ("ORIGINAL", "ADDED", "DELTA", "CURRENT STATE", "WEB SUPPLEMENT") + LABEL_ONLY_TYPES
_EXTRA_FIELDS = ("book", "page", "url", "date", "urls")


@dataclass(frozen=True)
class Block:
    block_type: str
    body: str
    book: str | None = None
    page: int | None = None
    url: str | None = None
    date: str | None = None
    urls: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if self.block_type not in BLOCK_TYPES:
            raise ValueError(f"unknown block type: {self.block_type!r}")
        for field in REQUIRED_FIELDS.get(self.block_type, ()):
            value = getattr(self, field)
            if not value:
                raise ValueError(f"{self.block_type} blocks require field {field!r}")
        if self.block_type in LABEL_ONLY_TYPES:
            carried = [field for field in _EXTRA_FIELDS if getattr(self, field) is not None]
            if carried:
                raise ValueError(
                    f"{self.block_type} blocks carry body and type label only, "
                    f"not extra fields {carried}"
                )
