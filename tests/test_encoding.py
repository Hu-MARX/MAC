"""Prevent accidental ANSI/mojibake regressions in distributed text files."""
from pathlib import Path


TEXT_SUFFIXES = {".py", ".js", ".html", ".css", ".json", ".md", ".toml"}
ROOTS = ("mac", "tests", "presets")


def test_repository_text_is_utf8():
    paths = [Path("README.md"), Path(".gitignore"), Path(".editorconfig")]
    for root in ROOTS:
        paths.extend(
            p for p in Path(root).rglob("*")
            if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES)
    for path in paths:
        path.read_text(encoding="utf-8", errors="strict")


def test_html_declares_utf8():
    html = Path("mac/ui/index.html").read_text(encoding="utf-8")
    assert '<meta charset="UTF-8">' in html or '<meta charset="utf-8">' in html
