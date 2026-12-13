"""Detection rules: which directories are safe-to-delete build/dependency artifacts.

A rule matches a directory by name. Most rules also require a *marker* file in the
parent directory (for example ``target`` only counts next to ``Cargo.toml``), so that
ordinary folders that happen to share a name are never touched.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Rule:
    name: str
    """Directory name to match (exact)."""
    ecosystem: str
    """Short ecosystem key used by ``--only`` / ``--skip`` (e.g. ``node``)."""
    markers: tuple[str, ...] = field(default_factory=tuple)
    """Glob patterns; at least one must exist in the parent dir. Empty = always match."""
    inside: tuple[str, ...] = field(default_factory=tuple)
    """Files that must exist *inside* the directory itself (any one)."""

    def matches(self, parent: str, dirname: str, parent_entries: list[str]) -> bool:
        if dirname != self.name:
            return False
        if self.markers and not any(
            fnmatch.filter(parent_entries, pattern) for pattern in self.markers
        ):
            return False
        return not (self.inside and not any(os.path.exists(os.path.join(parent, dirname, f)) for f in self.inside))


RULES: tuple[Rule, ...] = (
    # JavaScript / TypeScript
    Rule("node_modules", "node"),
    Rule(".next", "node", ("package.json",)),
    Rule(".nuxt", "node", ("package.json",)),
    Rule(".svelte-kit", "node", ("package.json",)),
    Rule(".parcel-cache", "node", ("package.json",)),
    Rule(".turbo", "node", ("package.json", "turbo.json")),
    Rule(".angular", "node", ("angular.json",)),
    # Python
    Rule("__pycache__", "python"),
    Rule(".pytest_cache", "python"),
    Rule(".mypy_cache", "python"),
    Rule(".ruff_cache", "python"),
    Rule(".tox", "python"),
    Rule(".nox", "python"),
    Rule(".venv", "python", inside=("pyvenv.cfg",)),
    Rule("venv", "python", inside=("pyvenv.cfg",)),
    Rule("env", "python", inside=("pyvenv.cfg",)),
    # Rust
    Rule("target", "rust", ("Cargo.toml",)),
    # Java / Kotlin / Scala
    Rule("target", "java", ("pom.xml", "build.sbt")),
    Rule("build", "java", ("build.gradle", "build.gradle.kts", "settings.gradle*")),
    Rule(".gradle", "java", ("build.gradle", "build.gradle.kts", "settings.gradle*")),
    # .NET
    Rule("bin", "dotnet", ("*.csproj", "*.fsproj", "*.vbproj")),
    Rule("obj", "dotnet", ("*.csproj", "*.fsproj", "*.vbproj")),
    # Dart / Flutter
    Rule(".dart_tool", "dart", ("pubspec.yaml",)),
    Rule("build", "dart", ("pubspec.yaml",)),
    # Elixir
    Rule("_build", "elixir", ("mix.exs",)),
    Rule("deps", "elixir", ("mix.exs",)),
    # Zig
    Rule("zig-cache", "zig", ("build.zig",)),
    Rule(".zig-cache", "zig", ("build.zig",)),
    Rule("zig-out", "zig", ("build.zig",)),
    # Swift
    Rule(".build", "swift", ("Package.swift",)),
    # Haskell
    Rule(".stack-work", "haskell", ("stack.yaml",)),
    Rule("dist-newstyle", "haskell", ("*.cabal", "cabal.project")),
    # Terraform
    Rule(".terraform", "terraform", ("*.tf",)),
    # C / C++ (CMake)
    Rule("cmake-build-debug", "cpp", ("CMakeLists.txt",)),
    Rule("cmake-build-release", "cpp", ("CMakeLists.txt",)),
)

ECOSYSTEMS: tuple[str, ...] = tuple(dict.fromkeys(r.ecosystem for r in RULES))


def match(
    parent: str,
    dirname: str,
    parent_entries: list[str],
    rules: tuple[Rule, ...] = RULES,
) -> Rule | None:
    """Return the first rule that matches ``parent/dirname``, or ``None``."""
    for rule in rules:
        if rule.matches(parent, dirname, parent_entries):
            return rule
    return None
