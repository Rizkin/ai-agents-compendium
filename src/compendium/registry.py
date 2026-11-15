"""C-10 source registry: hash sources, copy read-only, redact the watermark.

Originals are only ever read; the working copy under COMPENDIUM_DATA and its
.source.sha256 sidecar are the only files this module writes. The working
copy is chmod 0444 after redaction.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import pymupdf

from compendium.config import ENV_DATA, data_root, read_gate

WATERMARK = "OceanofPDF"
WORKING_MODE = 0o444


class RegistryConflict(ValueError):
    """A source-set or working-copy conflict; the CLI refuses with exit 2."""


@dataclass
class SourceRecord:
    book_id: str
    original_path: str
    sha256_original: str
    working_path: str
    sha256_working: str
    page_count: int
    redaction_count: int


def book_id(path: Path) -> str:
    stem = re.sub(r"[^A-Za-z0-9]+", "-", path.stem).strip("-").lower()
    if not stem:
        raise ValueError(f"source stem reduces to nothing: {path.name}")
    return stem


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def watermark_hits(path: Path) -> int:
    with pymupdf.open(path) as doc:
        return sum(len(page.search_for(WATERMARK)) for page in doc)


def _redact_to(src: Path, out: Path) -> tuple[int, int]:
    """Redact the watermark from src and save the result to out. src is never modified."""
    redactions = 0
    overreach = 0
    with pymupdf.open(src) as doc:
        for page in doc:
            hits = page.search_for(WATERMARK)
            if not hits:
                continue
            words_before = len(page.get_text("words"))
            for rect in hits:
                page.add_redact_annot(rect)
            page.apply_redactions()
            words_after = len(page.get_text("words"))
            redactions += len(hits)
            if words_before - words_after > len(WATERMARK.split()):
                overreach += 1
        doc.save(out)
    return redactions, overreach


def _source_sidecar(work_dir: Path, bid: str) -> Path:
    return work_dir / f"{bid}.source.sha256"


def _write_sidecar(sidecar: Path, source_hash: str, working_hash: str) -> None:
    """Record which source bytes a working copy was redacted from.

    The reuse decision is byte-exact: text fingerprints cannot see changed
    images, drawings or layout. Written only when the working copy is created.
    """
    sidecar.write_text(
        json.dumps(
            {"source_sha256": source_hash, "working_sha256": working_hash},
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def _require_reusable(target: Path, sidecar: Path, source_hash: str) -> str:
    """Return the working copy's sha256 if it may be reused; refuse otherwise.

    Nothing under COMPENDIUM_DATA is ever overwritten or deleted, so any
    mismatch is a hard refusal.
    """
    if not sidecar.exists():
        raise RegistryConflict(
            f"working copy {target} has no sidecar {sidecar.name}; "
            f"refusing to reuse or overwrite anything under {ENV_DATA}"
        )
    try:
        expected = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        expected = None  # unreadable or corrupt sidecar: treat as a mismatch
    working_hash = sha256_file(target)
    if not isinstance(expected, dict) or expected.get("source_sha256") != source_hash:
        raise RegistryConflict(
            f"source changed since {target} was redacted (sidecar mismatch); "
            f"refusing to reuse or overwrite anything under {ENV_DATA}"
        )
    if expected.get("working_sha256") != working_hash:
        raise RegistryConflict(
            f"working copy {target} does not match its recorded sha256; "
            f"refusing to reuse or overwrite anything under {ENV_DATA}"
        )
    return working_hash


def _refuse_book_id_collisions(resolved_sources: list[Path]) -> None:
    seen: dict[str, Path] = {}
    for src in resolved_sources:
        bid = book_id(src)
        if bid in seen:
            raise RegistryConflict(
                f"two sources normalize to the same book_id {bid!r}: "
                f"{seen[bid].name} and {src.name}; rename one source"
            )
        seen[bid] = src


def register(sources: list[Path], work_dir: Path) -> list[SourceRecord]:
    if not sources:
        raise ValueError("no source PDFs given")
    resolved_sources = [p.resolve() for p in sources]
    _refuse_book_id_collisions(resolved_sources)
    source_folder = Path(os.path.commonpath([p.parent for p in resolved_sources]))
    work_dir = work_dir.resolve()
    if work_dir == source_folder or source_folder in work_dir.parents:
        raise ValueError(f"refusing to write inside the source folder: {work_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)

    records = []
    overreach_pages = 0
    with tempfile.TemporaryDirectory(prefix="registry-redact-") as staging:
        stage = Path(staging)
        for src in sorted(resolved_sources, key=lambda p: book_id(p)):
            bid = book_id(src)
            target = work_dir / f"{bid}.pdf"
            staged = stage / f"{bid}.pdf"
            redaction_count, overreach = _redact_to(src, staged)
            overreach_pages += overreach
            if watermark_hits(staged) != 0:
                raise RuntimeError(f"watermark survived redaction: {src.name}")
            fresh_hash = sha256_file(staged)
            source_hash = sha256_file(src)
            sidecar = _source_sidecar(work_dir, bid)
            record = SourceRecord(
                book_id=bid,
                original_path=str(src),
                sha256_original=source_hash,
                working_path=str(target),
                sha256_working=fresh_hash,
                page_count=0,
                redaction_count=redaction_count,
            )
            if target.exists():
                record.sha256_working = _require_reusable(target, sidecar, source_hash)
                # Byte-identical source: reuse the existing read-only copy untouched.
                record.redaction_count = watermark_hits(src)
            else:
                os.replace(staged, target)
                os.chmod(target, WORKING_MODE)
                # The record must describe the file actually at working_path,
                # not this pass's staging copy.
                record.sha256_working = sha256_file(target)
                _write_sidecar(sidecar, source_hash, record.sha256_working)
            record.page_count = _page_count(target)
            records.append(record)
    if overreach_pages:
        print(f"redaction_overreach_pages: {overreach_pages}", file=sys.stderr)
    return records


def _page_count(path: Path) -> int:
    with pymupdf.open(path) as doc:
        return doc.page_count


def _require_data_root() -> Path | None:
    raw = os.environ.get(ENV_DATA)
    if not raw or not Path(raw).exists():
        print(f"refusing to run: {ENV_DATA} is missing or not a directory", file=sys.stderr)
        return None
    return data_root()


def _load_table(path: Path) -> tuple[list[SourceRecord], list]:
    payload = json.loads(path.read_text())
    records = [SourceRecord(**r) for r in payload["records"]]
    return records, payload["regions"]


def cmd_build(args) -> int:
    root = _require_data_root()
    if root is None:
        return 2
    from compendium.regions import build_regions, check_coverage, load_plan, write_gate

    sources = sorted(Path(args.sources).glob("*.pdf"))
    if not sources:
        print(f"no PDFs under {args.sources}", file=sys.stderr)
        return 2
    try:
        records = register(sources, root / "working")
    except RegistryConflict as exc:
        print(f"registry build refused: {exc}", file=sys.stderr)
        return 2
    plan = load_plan(Path(args.plan))
    regions = build_regions(records, plan)
    counts = check_coverage(records, regions)
    write_gate(counts)

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    table = root / "registry" / f"{stamp}-table.json"
    run = 0
    while table.exists():
        run += 1
        table = root / "registry" / f"{stamp}-{run}-table.json"
    table.parent.mkdir(parents=True, exist_ok=True)
    table.write_text(
        json.dumps(
            {"records": [asdict(r) for r in records], "regions": [asdict(r) for r in regions]}
        )
        + "\n"
    )
    print(json.dumps(counts))
    return 0 if read_gate("C-10").status == "PASS" else 1


def cmd_check(args) -> int:
    root = _require_data_root()
    if root is None:
        return 2
    from compendium.regions import check_coverage

    if args.table:
        table = Path(args.table)
    else:
        tables = sorted((root / "registry").glob("*-table.json"))
        if not tables:
            print("no registry table found; run `registry build` first", file=sys.stderr)
            return 2
        table = tables[-1]
    records, raw_regions = _load_table(table)
    regions = [_region_from_raw(r) for r in raw_regions]
    counts = check_coverage(records, regions)
    gate = read_gate("C-10")
    print(json.dumps(counts))
    if gate.status != "PASS" or gate.counts != counts:
        return 1
    return 0


def _region_from_raw(raw: dict):
    from compendium.regions import Region

    return Region(**raw)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="registry")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build")
    p_build.add_argument("--sources", required=True)
    p_build.add_argument(
        "--plan", default=str(data_root() / "registry" / "plan.json")
    )

    p_check = sub.add_parser("check")
    p_check.add_argument("--table", default=None)

    args = parser.parse_args(argv)
    if args.command == "build":
        return cmd_build(args)
    return cmd_check(args)


if __name__ == "__main__":
    raise SystemExit(main())
