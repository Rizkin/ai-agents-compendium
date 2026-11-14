from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from .config import data_root
from .recon import (
    DEFAULT_MAX_PAGES,
    DEFAULT_SITEMAP_DEPTH,
    DEFAULT_USER_AGENT,
    TRIAGE_PAGES_PER_UNIT,
    crawl_seed,
)
from .recon_fetchers import PlaywrightFetcher, StaticFetcher

COUNT_KEYS = (
    "in_scope",
    "fetched",
    "disallowed",
    "login_only",
    "js_only",
    "duplicates",
    "out_of_scope",
    "redirect_chains",
    "redirect_hops",
    "sitemap_errors",
    "triage_units",
)


def _within(root: Path, path: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def load_seeds(path: Path) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            seed_id = (row.get("id") or "").strip()
            url = (row.get("url") or "").strip()
            if seed_id and url:
                rows.append((seed_id, url))
    return rows


def _fmt(id_value: str, counts: dict) -> str:
    body = " ".join(f"{key}={counts[key]}" for key in COUNT_KEYS)
    return f"{id_value} {body}"


def run(args: argparse.Namespace) -> int:
    root = data_root().expanduser().resolve()
    seeds_path = Path(args.seeds).expanduser().resolve()
    out_dir = Path(args.out).expanduser().resolve()
    if not _within(root, seeds_path):
        print(f"recon: --seeds must be under COMPENDIUM_DATA ({root})", file=sys.stderr)
        return 2
    if not _within(root, out_dir):
        print(f"recon: --out must be under COMPENDIUM_DATA ({root})", file=sys.stderr)
        return 2
    if not seeds_path.is_file():
        print(f"recon: seed table not found: {seeds_path}", file=sys.stderr)
        return 2

    fetcher = StaticFetcher(user_agent=DEFAULT_USER_AGENT)
    render_fetcher = None
    if args.render:
        render_fetcher = (
            fetcher if args.fetcher == "playwright" else PlaywrightFetcher()
        )
    if args.fetcher == "playwright":
        fetcher = render_fetcher or PlaywrightFetcher()

    reports = [
        crawl_seed(
            seed_id,
            url,
            fetcher,
            rate_s=args.rate,
            max_pages=args.max_pages,
            sitemap_depth=args.sitemap_depth,
            user_agent=DEFAULT_USER_AGENT,
            render_fetcher=render_fetcher if args.render else None,
        )
        for seed_id, url in load_seeds(seeds_path)
    ]

    totals = {key: sum(report.counts[key] for report in reports) for key in COUNT_KEYS}
    totals["seeds"] = len(reports)
    payload = {
        "task": "C-05",
        "fetcher": args.fetcher,
        "rendered": bool(args.render),
        "rate_s": args.rate,
        "triage_pages_per_unit": TRIAGE_PAGES_PER_UNIT,
        "seeds": [report.as_dict() for report in reports],
        "totals": totals,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n"
    )

    for report in reports:
        print(_fmt(report.id, report.counts))
    print(_fmt("totals", totals) + f" seeds={totals['seeds']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="recon")
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", help="crawl the seed table and write counts")
    run_parser.add_argument("--seeds", required=True, help="seed CSV under COMPENDIUM_DATA")
    run_parser.add_argument("--out", required=True, help="output dir under COMPENDIUM_DATA")
    run_parser.add_argument(
        "--fetcher",
        choices=("static", "playwright"),
        default="static",
        help="static HTTP fetch or rendered Playwright fetch",
    )
    run_parser.add_argument(
        "--render",
        action="store_true",
        help="compare static fetch against a rendered fetch (local only)",
    )
    run_parser.add_argument(
        "--rate", type=float, default=0.25, help="fixed seconds between requests"
    )
    run_parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    run_parser.add_argument("--sitemap-depth", type=int, default=DEFAULT_SITEMAP_DEPTH)
    args = parser.parse_args(argv)
    if args.command == "run":
        return run(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
