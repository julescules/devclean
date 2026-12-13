"""Walk directory trees and find artifact directories."""

from __future__ import annotations

import os
import shutil
import stat
import sys
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .rules import RULES, Rule, match

# Directories we never descend into (they are never artifacts themselves either).
NEVER_DESCEND = frozenset({".git", ".hg", ".svn", "Library", "$RECYCLE.BIN", "System Volume Information"})


@dataclass
class Artifact:
    path: str
    rule: Rule
    size: int
    mtime: float
    """Newest modification time of the *project* (parent dir) top-level entries."""

    @property
    def ecosystem(self) -> str:
        return self.rule.ecosystem

    def age_days(self, now: float | None = None) -> float:
        return ((now or time.time()) - self.mtime) / 86400


def dir_size(path: str) -> int:
    """Total size in bytes of all regular files under ``path``. Symlinks are not followed."""
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def project_mtime(parent: str, entries: list[str], skip: str) -> float:
    """Last-modified time of a project, from its top-level entries (excluding the artifact)."""
    newest = 0.0
    for name in entries:
        if name == skip or name in NEVER_DESCEND:
            continue
        try:
            newest = max(newest, os.lstat(os.path.join(parent, name)).st_mtime)
        except OSError:
            continue
    if newest == 0.0:
        try:
            newest = os.lstat(parent).st_mtime
        except OSError:
            pass
    return newest


def scan(
    roots: Iterable[str],
    rules: tuple[Rule, ...] = RULES,
    exclude: Iterable[str] = (),
    compute_size: bool = True,
) -> Iterator[Artifact]:
    """Yield every artifact directory found under ``roots``.

    Found artifacts are not descended into, symlinks are never followed, and any path
    under one of ``exclude`` is skipped.
    """
    excluded = tuple(os.path.abspath(e) for e in exclude)
    seen: set[str] = set()

    for root in roots:
        root = os.path.abspath(root)
        stack = [root]
        while stack:
            current = stack.pop()
            if current in seen or _is_excluded(current, excluded):
                continue
            seen.add(current)
            try:
                with os.scandir(current) as it:
                    entries = list(it)
            except OSError:
                continue
            names = [e.name for e in entries]
            subdirs: list[str] = []
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if entry.name in NEVER_DESCEND:
                    continue
                rule = match(current, entry.name, names, rules)
                if rule is not None:
                    if _is_excluded(entry.path, excluded) or entry.path in seen:
                        continue
                    seen.add(entry.path)
                    yield Artifact(
                        path=entry.path,
                        rule=rule,
                        size=dir_size(entry.path) if compute_size else 0,
                        mtime=project_mtime(current, names, entry.name),
                    )
                else:
                    subdirs.append(entry.path)
            # Reverse so that traversal order is alphabetical-ish and stable.
            stack.extend(sorted(subdirs, reverse=True))


def _is_excluded(path: str, excluded: tuple[str, ...]) -> bool:
    return any(path == e or path.startswith(e + os.sep) for e in excluded)


def _on_rm_error(func, path, _exc):  # pragma: no cover - platform specific
    # Windows: read-only files (e.g. in .git objects inside node_modules) block deletion.
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def delete(path: str) -> None:
    """Delete an artifact directory. Refuses symlinks."""
    if os.path.islink(path):
        raise ValueError(f"refusing to delete symlink: {path}")
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_on_rm_error)
    else:  # pragma: no cover
        shutil.rmtree(path, onerror=_on_rm_error)
