"""Command-line interface for devclean."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Sequence

from . import __version__
from .rules import ECOSYSTEMS, RULES
from .scanner import Artifact, delete, scan

_SIZE_UNITS = {"": 1, "B": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
_AGE_UNITS = {"d": 1, "w": 7, "m": 30, "y": 365}


def parse_size(text: str) -> int:
    """Parse ``500M``, ``1.5G``, ``200kb`` or ``1024`` into bytes."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([KMGT]?)(?:I?B)?\s*", text, re.IGNORECASE)
    if not m:
        raise argparse.ArgumentTypeError(f"invalid size: {text!r} (try 100M or 1G)")
    return int(float(m.group(1)) * _SIZE_UNITS[m.group(2).upper()])


def parse_age(text: str) -> float:
    """Parse ``30d``, ``2w``, ``6m``, ``1y`` (or a bare number of days) into days."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([dwmy]?)\s*", text, re.IGNORECASE)
    if not m:
        raise argparse.ArgumentTypeError(f"invalid age: {text!r} (try 30d, 2w, 6m)")
    return float(m.group(1)) * _AGE_UNITS[(m.group(2) or "d").lower()]


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_age(days: float) -> str:
    if days < 1:
        return "today"
    if days < 60:
        return f"{int(days)}d ago"
    if days < 730:
        return f"{int(days // 30)}mo ago"
    return f"{int(days // 365)}y ago"


def _ecosystem_list(text: str) -> set[str]:
    values = {v.strip().lower() for v in text.split(",") if v.strip()}
    unknown = values - set(ECOSYSTEMS)
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unknown ecosystem(s): {', '.join(sorted(unknown))}. "
            f"Choose from: {', '.join(ECOSYSTEMS)}"
        )
    return values


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="devclean",
        description=(
            "Find and remove build and dependency folders (node_modules, .venv, target, "
            "__pycache__, ...) to free disk space. Lists by default; nothing is deleted "
            "unless you pass --delete."
        ),
    )
    p.add_argument("paths", nargs="*", default=["."], help="directories to scan (default: .)")
    p.add_argument("-d", "--delete", action="store_true", help="delete what was found (asks first)")
    p.add_argument("-y", "--yes", action="store_true", help="with --delete: do not ask for confirmation")
    p.add_argument("--older-than", type=parse_age, metavar="AGE",
                   help="only projects not modified for AGE (e.g. 30d, 2w, 6m, 1y)")
    p.add_argument("--min-size", type=parse_size, metavar="SIZE",
                   help="only folders at least SIZE (e.g. 50M, 1G)")
    p.add_argument("--only", type=_ecosystem_list, metavar="LIST",
                   help=f"only these ecosystems, comma separated ({','.join(ECOSYSTEMS)})")
    p.add_argument("--skip", type=_ecosystem_list, metavar="LIST", help="skip these ecosystems")
    p.add_argument("--exclude", action="append", default=[], metavar="PATH",
                   help="never scan or delete under PATH (repeatable)")
    p.add_argument("--sort", choices=("size", "age", "path"), default="size", help="sort order (default: size)")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    p.add_argument("--list-rules", action="store_true", help="show the detection rules and exit")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _print_rules() -> None:
    print(f"{'ECOSYSTEM':<10} {'FOLDER':<20} REQUIRES")
    for r in RULES:
        req = []
        if r.markers:
            req.append("sibling " + " | ".join(r.markers))
        if r.inside:
            req.append("contains " + " | ".join(r.inside))
        print(f"{r.ecosystem:<10} {r.name:<20} {'; '.join(req) or '-'}")


def _select(found: list[Artifact], args: argparse.Namespace, now: float) -> list[Artifact]:
    out = []
    for a in found:
        if args.only and a.ecosystem not in args.only:
            continue
        if args.skip and a.ecosystem in args.skip:
            continue
        if args.older_than is not None and a.age_days(now) < args.older_than:
            continue
        if args.min_size is not None and a.size < args.min_size:
            continue
        out.append(a)
    key = {
        "size": lambda a: -a.size,
        "age": lambda a: a.mtime,
        "path": lambda a: a.path,
    }[args.sort]
    return sorted(out, key=key)


def _display_path(path: str) -> str:
    try:
        rel = os.path.relpath(path)
    except ValueError:  # different drive on Windows
        return path
    return path if rel.startswith("..") else rel


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.list_rules:
        _print_rules()
        return 0

    for path in args.paths:
        if not os.path.isdir(path):
            print(f"devclean: not a directory: {path}", file=sys.stderr)
            return 2

    now = time.time()
    interactive = sys.stderr.isatty() and not args.json
    found: list[Artifact] = []
    for artifact in scan(args.paths, exclude=args.exclude):
        found.append(artifact)
        if interactive:
            print(f"\rScanning... {len(found)} found", end="", file=sys.stderr, flush=True)
    if interactive:
        print("\r\033[K", end="", file=sys.stderr, flush=True)

    selected = _select(found, args, now)
    total = sum(a.size for a in selected)

    if args.json:
        print(json.dumps({
            "total_bytes": total,
            "count": len(selected),
            "items": [
                {
                    "path": a.path,
                    "ecosystem": a.ecosystem,
                    "kind": a.rule.name,
                    "bytes": a.size,
                    "project_modified": int(a.mtime),
                }
                for a in selected
            ],
        }, indent=2))
        if not args.delete:
            return 0
    else:
        if not selected:
            print("Nothing to clean.")
            return 0
        for a in selected:
            print(f"{human_size(a.size):>10}  {human_age(a.age_days(now)):>9}  {a.ecosystem:<9} {_display_path(a.path)}")
        print(f"\n{len(selected)} folder(s), {human_size(total)} total.")

    if not args.delete:
        if not args.json:
            print("Run again with --delete to remove them.")
        return 0

    if not selected:
        return 0

    if not args.yes:
        if not sys.stdin.isatty():
            print("devclean: refusing to delete without confirmation; pass --yes", file=sys.stderr)
            return 1
        reply = input(f"Delete these {len(selected)} folder(s) and free {human_size(total)}? [y/N] ")
        if reply.strip().lower() not in ("y", "yes"):
            print("Aborted. Nothing was deleted.")
            return 1

    freed = 0
    failed = 0
    for a in selected:
        try:
            delete(a.path)
            freed += a.size
        except (OSError, ValueError) as exc:
            failed += 1
            print(f"devclean: could not delete {a.path}: {exc}", file=sys.stderr)
    print(f"Freed {human_size(freed)}." + (f" {failed} folder(s) could not be deleted." if failed else ""),
          file=sys.stderr if args.json else sys.stdout)
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
