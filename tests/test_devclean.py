import json
import os
import time

import pytest

from devclean.cli import main, parse_age, parse_size
from devclean.scanner import scan


def make(root, rel, content=b"x" * 1000):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@pytest.fixture
def tree(tmp_path):
    # node project
    make(tmp_path, "web/package.json", b"{}")
    make(tmp_path, "web/node_modules/left-pad/index.js", b"a" * 5000)
    make(tmp_path, "web/node_modules/left-pad/node_modules/nested/x.js")  # nested: not listed twice
    # python project with venv and cache
    make(tmp_path, "py/app.py", b"print()")
    make(tmp_path, "py/.venv/pyvenv.cfg", b"home = /usr")
    make(tmp_path, "py/.venv/lib/site.py", b"b" * 3000)
    make(tmp_path, "py/__pycache__/app.cpython-312.pyc")
    # rust project
    make(tmp_path, "rs/Cargo.toml", b"[package]")
    make(tmp_path, "rs/target/debug/bin", b"c" * 2000)
    # false positives that must NOT match
    make(tmp_path, "notes/target/keep.txt")  # no Cargo.toml / pom.xml
    make(tmp_path, "docs/build/keep.txt")  # no build.gradle / pubspec
    make(tmp_path, "docs/venv/keep.txt")  # no pyvenv.cfg
    make(tmp_path, "proj/.git/node_modules/x.js")  # inside .git: never descended
    return tmp_path


def found_paths(root, **kw):
    return {os.path.relpath(a.path, root) for a in scan([str(root)], **kw)}


def test_scan_finds_artifacts_and_skips_false_positives(tree):
    assert found_paths(tree) == {
        os.path.join("web", "node_modules"),
        os.path.join("py", ".venv"),
        os.path.join("py", "__pycache__"),
        os.path.join("rs", "target"),
    }


def test_scan_sizes(tree):
    sizes = {os.path.relpath(a.path, tree): a.size for a in scan([str(tree)])}
    assert sizes[os.path.join("web", "node_modules")] == 6000
    assert sizes[os.path.join("rs", "target")] == 2000


def test_scan_exclude(tree):
    assert os.path.join("web", "node_modules") not in found_paths(tree, exclude=[str(tree / "web")])


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_scan_does_not_follow_symlinks(tree, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    make(outside, "other/package.json", b"{}")
    make(outside, "other/node_modules/a.js")
    try:
        os.symlink(outside, tree / "link", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not permitted")
    assert not any(p.startswith("link") for p in found_paths(tree))


def test_list_does_not_delete(tree, capsys):
    assert main([str(tree)]) == 0
    out = capsys.readouterr().out
    assert "node_modules" in out
    assert "4 folder(s)" in out
    assert (tree / "web" / "node_modules").exists()


def test_json_output(tree, capsys):
    assert main([str(tree), "--json", "--only", "node,rust"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["count"] == 2
    assert {i["ecosystem"] for i in data["items"]} == {"node", "rust"}
    assert data["total_bytes"] == 8000
    # default sort is by size, largest first
    assert data["items"][0]["kind"] == "node_modules"


def test_min_size_filter(tree, capsys):
    main([str(tree), "--json", "--min-size", "2500"])
    data = json.loads(capsys.readouterr().out)
    assert {i["kind"] for i in data["items"]} == {"node_modules", ".venv"}


def test_older_than_filter(tree, capsys):
    old = time.time() - 90 * 86400
    for f in (tree / "rs").iterdir():
        os.utime(f, (old, old))
    main([str(tree), "--json", "--older-than", "30d"])
    data = json.loads(capsys.readouterr().out)
    assert [i["kind"] for i in data["items"]] == ["target"]


def test_delete_with_yes(tree, capsys):
    assert main([str(tree), "--delete", "--yes", "--skip", "python"]) == 0
    assert not (tree / "web" / "node_modules").exists()
    assert not (tree / "rs" / "target").exists()
    assert (tree / "py" / ".venv").exists()
    assert (tree / "web" / "package.json").exists()
    assert (tree / "notes" / "target" / "keep.txt").exists()
    assert "Freed" in capsys.readouterr().out


def test_delete_without_tty_requires_yes(tree, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert main([str(tree), "--delete"]) == 1
    assert (tree / "web" / "node_modules").exists()


def test_delete_prompt_abort(tree, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert main([str(tree), "--delete"]) == 1
    assert (tree / "web" / "node_modules").exists()


def test_delete_prompt_accept(tree, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    assert main([str(tree), "--delete", "--only", "node"]) == 0
    assert not (tree / "web" / "node_modules").exists()


def test_nothing_to_clean(tmp_path, capsys):
    assert main([str(tmp_path)]) == 0
    assert "Nothing to clean" in capsys.readouterr().out


def test_bad_path(tmp_path):
    assert main([str(tmp_path / "missing")]) == 2


def test_unknown_ecosystem():
    with pytest.raises(SystemExit):
        main(["--only", "cobol"])


def test_list_rules(capsys):
    assert main(["--list-rules"]) == 0
    assert "node_modules" in capsys.readouterr().out


@pytest.mark.parametrize("text,expected", [
    ("1024", 1024), ("1K", 1024), ("1.5M", int(1.5 * 1024**2)), ("2gb", 2 * 1024**3), ("3 MiB", 3 * 1024**2),
])
def test_parse_size(text, expected):
    assert parse_size(text) == expected


@pytest.mark.parametrize("text,expected", [("30", 30), ("30d", 30), ("2w", 14), ("6m", 180), ("1y", 365)])
def test_parse_age(text, expected):
    assert parse_age(text) == expected
